"""Staff RFP intake routes for the existing API."""

import logging
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlmodel import Session, select

from data.pipelines.rfp_intake.storage import (
    DepartmentSection, IntakeAudit, IntakeTicket, MAX_PDF_BYTES, RFPMetadata,
    audit, display_job, fail_dispatch, queue_proposal, requeue, stored_path,
)
from services.rfp_tasks import draft_rfp_proposal, process_rfp

from .auth.supabase_dependencies import require_permission
from .database import get_db

router = APIRouter(prefix="/api/rfp-intake", tags=["RFP intake"])
staff = require_permission("rfp_intake")
logger = logging.getLogger(__name__)


def summary(ticket):
    return {
        "ticket_id": ticket.id, "filename": ticket.filename, "status": ticket.status,
        "job_state": display_job(ticket), "attempt": ticket.attempt, "reason": ticket.reason,
        "created_at": ticket.created_at, "updated_at": ticket.updated_at,
    }


def publish(db, ticket, task=process_rfp):
    try:
        task.apply_async(
            args=(ticket.id, ticket.job_id), task_id=ticket.job_id, retry=False,
        )
    except Exception:
        logger.warning("RFP queue did not acknowledge ticket_id=%s", ticket.id)
        fail_dispatch(db, ticket.id, ticket.job_id)
        db.refresh(ticket)


@router.post("/tickets", status_code=202)
def upload(file: UploadFile = File(...), actor=Depends(staff), db: Session = Depends(get_db)):
    name = Path((file.filename or "").replace("\\", "/")).name[:200]
    if not name.lower().endswith(".pdf") or file.file.read(5) != b"%PDF-":
        raise HTTPException(400, "Upload a PDF document.")
    file.file.seek(0)
    ticket_id = str(uuid4())
    path = stored_path(ticket_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with path.open("xb") as target:
            for chunk in iter(lambda: file.file.read(1024 * 1024), b""):
                total += len(chunk)
                if total > MAX_PDF_BYTES:
                    raise HTTPException(413, "The PDF exceeds 10 MiB.")
                target.write(chunk)
        ticket = IntakeTicket(id=ticket_id, created_by=actor["id"], raw_pdf_path=f"data/raw/rfp-intake/{path.name}",
                              filename=name, job_id=str(uuid4()))
        db.add(ticket)
        db.flush()
        audit(db, ticket, "accepted")
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    db.refresh(ticket)
    publish(db, ticket)
    return summary(ticket)


@router.get("/tickets")
def list_tickets(actor=Depends(staff), db: Session = Depends(get_db)):
    tickets = db.exec(select(IntakeTicket).order_by(IntakeTicket.created_at.desc()).limit(50)).all()
    return {"tickets": [summary(ticket) for ticket in tickets]}


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, actor=Depends(staff), db: Session = Depends(get_db)):
    ticket = db.get(IntakeTicket, str(ticket_id))
    if ticket is None:
        raise HTTPException(404, "Ticket not found.")
    metadata = db.get(RFPMetadata, ticket.id)
    sections = db.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket.id)).all()
    events = db.exec(select(IntakeAudit).where(IntakeAudit.ticket_id == ticket.id).order_by(IntakeAudit.created_at.desc()).limit(50)).all()
    return {
        **summary(ticket), "metadata": metadata.details if metadata else None,
        "department_sections": [section.model_dump(exclude={"ticket_id"}) for section in sections],
        "handoff": metadata.handoff if metadata and ticket.released else None,
        "proposal_handoff": metadata.proposal_handoff if metadata else None,
        "audit": [{"event": event.event, "detail": event.detail, "at": event.created_at} for event in events],
    }


@router.post("/tickets/{ticket_id}/reprocess", status_code=202)
def reprocess(ticket_id: UUID, actor=Depends(staff), db: Session = Depends(get_db)):
    try:
        ticket = requeue(db, str(ticket_id))
    except LookupError as exc:
        raise HTTPException(404, "Ticket not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    publish(db, ticket)
    return summary(ticket)



@router.post("/tickets/{ticket_id}/proposal", status_code=202)
def start_proposal(ticket_id: UUID, actor=Depends(staff), db: Session = Depends(get_db)):
    try:
        ticket = queue_proposal(db, str(ticket_id))
    except LookupError as exc:
        raise HTTPException(404, "Ticket not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    publish(db, ticket, draft_rfp_proposal)
    return summary(ticket)
