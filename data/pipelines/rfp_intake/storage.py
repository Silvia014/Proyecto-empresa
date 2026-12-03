"""RFP ticket persistence, file storage and race-safe job state transitions."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import JSON, Column, DateTime, delete, update
from sqlmodel import Field, Session, SQLModel, select

RAW_DIRECTORY = Path(__file__).resolve().parents[2] / "raw" / "rfp-intake"
LEASE = timedelta(minutes=12)
QUEUE_WAIT = timedelta(minutes=20)
MAX_ATTEMPTS = 3
MAX_PDF_BYTES = 10 * 1024 * 1024


def now():
    return datetime.now(timezone.utc)


def utc(value: datetime):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class IntakeTicket(SQLModel, table=True):
    __tablename__ = "rfp_intake_tickets"
    id: str = Field(primary_key=True)
    created_by: str = Field(index=True)
    raw_pdf_path: str
    filename: str
    status: str = "analyzing"
    job_state: str = "queued"
    job_id: str
    attempt: int = 0
    released: bool = False
    reason: str | None = None
    created_at: datetime = Field(default_factory=now, sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=now, sa_column=Column(DateTime(timezone=True), nullable=False))


class RFPMetadata(SQLModel, table=True):
    __tablename__ = "rfp_intake_metadata"
    ticket_id: str = Field(primary_key=True, foreign_key="rfp_intake_tickets.id")
    details: dict = Field(sa_column=Column(JSON, nullable=False))
    handoff: dict = Field(sa_column=Column(JSON, nullable=False))
    proposal_handoff: dict | None = Field(default=None, sa_column=Column(JSON))


class DepartmentSection(SQLModel, table=True):
    __tablename__ = "rfp_intake_department_sections"
    ticket_id: str = Field(primary_key=True, foreign_key="rfp_intake_tickets.id")
    department_id: str = Field(primary_key=True)
    owner: str
    key_aspects: dict = Field(sa_column=Column(JSON, nullable=False))
    draft_result: dict | None = Field(default=None, sa_column=Column(JSON))


class IntakeAudit(SQLModel, table=True):
    __tablename__ = "rfp_intake_audit"
    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_intake_tickets.id", index=True)
    job_id: str
    event: str
    detail: str | None = None
    created_at: datetime = Field(default_factory=now, sa_column=Column(DateTime(timezone=True), nullable=False))


def stored_path(ticket_id: str) -> Path:
    return RAW_DIRECTORY / f"{ticket_id}.pdf"


def audit(db, ticket, event, detail=None):
    db.add(IntakeAudit(ticket_id=ticket.id, job_id=ticket.job_id, event=event, detail=detail))


def display_job(ticket):
    age = now() - utc(ticket.updated_at)
    if ticket.job_state == "running" and age > LEASE:
        return "stalled"
    if ticket.job_state == "queued" and age > QUEUE_WAIT:
        return "stalled"
    return ticket.job_state


def fail_dispatch(db, ticket_id, job_id):
    # A publish acknowledgement may be lost after the worker already claimed the job.
    claim = db.exec(update(IntakeTicket).where(
        IntakeTicket.id == ticket_id, IntakeTicket.job_id == job_id, IntakeTicket.job_state == "queued",
    ).values(job_state="failed", reason="The queue did not acknowledge the job. Retry from this ticket.", updated_at=now()))
    if claim.rowcount:
        audit(db, db.get(IntakeTicket, ticket_id), "dispatch_failed")
    db.commit()


def requeue(db, ticket_id):
    ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
    if ticket is None:
        raise LookupError(ticket_id)
    if ticket.status != "discarded" and not (ticket.status == "analyzing" and display_job(ticket) in {"failed", "stalled"}):
        raise ValueError("Only discarded, failed or stalled tickets can be reprocessed.")
    audit(db, ticket, "reprocess_requested", ticket.reason)
    ticket.status = "analyzing"
    ticket.job_state = "queued"
    ticket.job_id = str(uuid4())
    ticket.attempt = 0
    ticket.reason = None
    ticket.released = False
    ticket.updated_at = now()
    db.commit()
    db.refresh(ticket)
    return ticket


def claim(engine, ticket_id, job_id, *, proposal=False):
    statuses = {"drafting", "under_evaluation"} if proposal else {"analyzing"}
    with Session(engine) as db:
        ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
        if not ticket or ticket.job_id != job_id or ticket.status not in statuses or ticket.job_state in {"complete", "failed"}:
            return ("ignore", None)
        if ticket.job_state == "running" and display_job(ticket) != "stalled":
            return ("leased", None)
        if ticket.attempt >= MAX_ATTEMPTS:
            ticket.job_state = "failed"
            ticket.reason = "Worker stopped during processing. Retry this job."
            ticket.updated_at = now()
            audit(db, ticket, "attempts_exhausted", ticket.reason)
            db.commit()
            return ("ignore", None)
        ticket.job_state = "running"
        ticket.attempt += 1
        ticket.updated_at = now()
        audit(db, ticket, "started")
        attempt = ticket.attempt
        db.commit()
        return ("run", attempt)


def finish(engine, ticket_id, job_id, attempt, *, result=None, error=None, retry=False):
    with Session(engine) as db:
        ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
        if not ticket or ticket.job_id != job_id or ticket.attempt != attempt or ticket.job_state != "running":
            return False
        ticket.updated_at = now()
        if error is not None:
            ticket.job_state = "queued" if retry and attempt < MAX_ATTEMPTS else "failed"
            ticket.reason = error
            audit(db, ticket, "retry_scheduled" if ticket.job_state == "queued" else "failed", error)
            db.commit()
            return ticket.job_state == "queued"
        decision = result["classification"]
        ticket.reason = decision["reason"]
        ticket.job_state = "complete"
        ticket.status = "intake_complete" if decision["valid"] else "discarded"
        if decision["valid"]:
            db.exec(delete(DepartmentSection).where(DepartmentSection.ticket_id == ticket.id))
            db.merge(RFPMetadata(ticket_id=ticket.id, details=result["metadata"], handoff=result["handoff"]))
            for section in result["sections"]:
                db.add(DepartmentSection(ticket_id=ticket.id, **section))
            ticket.released = True
        audit(db, ticket, ticket.status, ticket.reason)
        db.commit()
        return False


def queue_proposal(db, ticket_id):
    ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
    if ticket is None:
        raise LookupError(ticket_id)
    ready = ticket.status == "intake_complete" and ticket.job_state == "complete"
    retryable = ticket.status in {"drafting", "under_evaluation"} and display_job(ticket) in {"failed", "stalled"}
    metadata = db.get(RFPMetadata, ticket_id)
    if not (ticket.released and metadata and (ready or retryable)):
        raise ValueError("This ticket does not have an available intake handoff.")
    ticket.status = "drafting"
    ticket.job_state = "queued"
    ticket.job_id = str(uuid4())
    ticket.attempt = 0
    ticket.reason = None
    ticket.updated_at = now()
    audit(db, ticket, "proposal_queued")
    db.commit()
    db.refresh(ticket)
    return ticket


def proposal_inputs(engine, ticket_id):
    with Session(engine) as db:
        metadata = db.get(RFPMetadata, ticket_id)
        sections = db.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket_id)).all()
        return metadata.details, metadata.handoff, {
            row.department_id: row.draft_result for row in sections if row.draft_result
        }


def save_proposal(engine, ticket_id, job_id, attempt, status, updates, handoff=None):
    with Session(engine) as db:
        ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
        if not ticket or ticket.job_id != job_id or ticket.attempt != attempt or ticket.job_state != "running":
            raise RuntimeError("The proposal job no longer owns this ticket.")
        ticket.status = status
        ticket.updated_at = now()
        for department, result in updates.items():
            db.get(DepartmentSection, (ticket_id, department)).draft_result = result
        if handoff is not None:
            db.get(RFPMetadata, ticket_id).proposal_handoff = handoff
            ticket.job_state = "complete"
            ticket.reason = None
        audit(db, ticket, "proposal_handoff_ready" if handoff is not None else f"proposal_{status}")
        db.commit()


class ApprovalRun(SQLModel, table=True):
    __tablename__ = "rfp_intake_approval_runs"
    ticket_id: str = Field(primary_key=True, foreign_key="rfp_intake_tickets.id")
    state: dict = Field(sa_column=Column(JSON, nullable=False))
    final_document: dict | None = Field(default=None, sa_column=Column(JSON))
