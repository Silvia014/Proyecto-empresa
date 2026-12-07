"""Staff RFP intake routes for the existing API."""

import logging
import os
from time import time
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from jose import jwt
from sqlmodel import Session, select

from data.pipelines.rfp_intake.approval import (
    OWNERS, Decision, Revision, resume_approval, revise_section, start_approval,
)
from data.pipelines.rfp_intake.storage import (
    ApprovalRun,
    DepartmentSection, IntakeAudit, IntakeTicket, MAX_PDF_BYTES, RFPMetadata,
    audit, display_job, fail_dispatch, queue_proposal, requeue, stored_path,
)
from services.rfp_tasks import draft_rfp_proposal, process_rfp

from .auth.supabase_dependencies import ROLE_PERMISSIONS, bearer_scheme, get_current_inventory_user, require_permission
from .database import engine, get_db
from .rfp_events import latest_registration, record_registration, registration_stream

router = APIRouter(prefix="/api/rfp-intake", tags=["RFP intake"])
staff = require_permission("rfp_intake")
logger = logging.getLogger(__name__)


def assigned_departments(actor):
    return [department for department in OWNERS
            if actor["id"] == os.getenv(f"RFP_APPROVER_{department.upper()}_ID")]


def marketing_access(actor):
    return "rfp_intake" in ROLE_PERMISSIONS.get(actor.get("role"), set())


def review_access(actor=Depends(get_current_inventory_user)):
    if not marketing_access(actor) and not assigned_departments(actor):
        raise HTTPException(403, "This account does not have RFP access.")
    return actor


def require_approver(actor, department):
    if department not in assigned_departments(actor):
        raise HTTPException(403, "Only the named approver can decide for this department.")


def reviewer_sections(run, actor):
    assigned = assigned_departments(actor)
    return {key: row for key, row in run.state["sections"].items() if key in assigned}


def approval_view(run, actor):
    if not run:
        return None
    if marketing_access(actor):
        return run.state
    sections = reviewer_sections(run, actor)
    ceo = run.state.get("ceo") if "ceo" in assigned_departments(actor) else None
    return {"sections": sections, "ceo": ceo, "conflicts": [
        row for row in run.state["conflicts"] if any(key in sections for key in row["sections"])
        or (ceo and row["id"] == "ceo-threshold")
    ]}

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
        record_registration(db, ticket)
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    db.refresh(ticket)
    publish(db, ticket)
    return summary(ticket)


@router.get("/tickets")
def list_tickets(actor=Depends(review_access), db: Session = Depends(get_db)):
    query = select(IntakeTicket).order_by(IntakeTicket.created_at.desc())
    if not marketing_access(actor):
        runs = db.exec(select(ApprovalRun)).all()
        allowed = [run.ticket_id for run in runs if reviewer_sections(run, actor)
                   or (run.state.get("ceo") and "ceo" in assigned_departments(actor))]
        query = query.where(IntakeTicket.id.in_(allowed))
    tickets = db.exec(query.limit(50)).all()
    return {"tickets": [summary(ticket) for ticket in tickets], "can_upload": marketing_access(actor)}


@router.get("/events")
def ticket_events(
    actor=Depends(staff),
    credentials=Depends(bearer_scheme),
    last_event_id: int | None = Header(default=None, ge=0, le=2147483647),
):
    # The staff dependency has already verified the signature and claims.
    auth_seconds = jwt.get_unverified_claims(credentials.credentials).get("exp", 0) - time()
    if auth_seconds <= 0:
        raise HTTPException(401, "The session expired.")
    latest = latest_registration(engine)
    cursor = latest if last_event_id is None else min(last_event_id, latest)
    return StreamingResponse(
        registration_stream(engine, cursor, auth_seconds),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, actor=Depends(review_access), db: Session = Depends(get_db)):
    ticket = db.get(IntakeTicket, str(ticket_id))
    if ticket is None:
        raise HTTPException(404, "Ticket not found.")
    run = db.get(ApprovalRun, ticket.id)
    approval = approval_view(run, actor)
    if not marketing_access(actor):
        if not approval or not (approval["sections"] or approval["ceo"]):
            raise HTTPException(404, "Ticket not found.")
        return {**summary(ticket), "approval": approval, "assigned_departments": assigned_departments(actor)}
    metadata = db.get(RFPMetadata, ticket.id)
    sections = db.exec(select(DepartmentSection).where(DepartmentSection.ticket_id == ticket.id)).all()
    events = db.exec(select(IntakeAudit).where(IntakeAudit.ticket_id == ticket.id).order_by(IntakeAudit.created_at.desc()).limit(50)).all()
    return {
        **summary(ticket), "approval": approval, "assigned_departments": assigned_departments(actor),
        "final_document": run.final_document if run else None, "metadata": metadata.details if metadata else None,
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



@router.post("/tickets/{ticket_id}/approvals")
def begin_review(ticket_id: UUID, actor=Depends(staff), db: Session = Depends(get_db)):
    try:
        run = start_approval(db, str(ticket_id))
    except LookupError as exc:
        raise HTTPException(404, "Ticket not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return approval_view(run, actor)


@router.post("/tickets/{ticket_id}/approvals/{department}/resume")
def submit_decision(ticket_id: UUID, department: str, decision: Decision,
                    actor=Depends(review_access), db: Session = Depends(get_db)):
    require_approver(actor, department)
    try:
        run = resume_approval(db, str(ticket_id), department, decision, actor["id"])
    except LookupError as exc:
        raise HTTPException(404, "Ticket not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return approval_view(run, actor)


@router.post("/tickets/{ticket_id}/approvals/{department}/revision")
def submit_revision(ticket_id: UUID, department: str, revision: Revision,
                    actor=Depends(review_access), db: Session = Depends(get_db)):
    require_approver(actor, department)
    if department == "ceo":
        raise HTTPException(403, "The CEO reviews the completed proposal.")
    try:
        run = revise_section(db, str(ticket_id), department, revision, actor["id"])
    except LookupError as exc:
        raise HTTPException(404, "Ticket not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not evaluate RFP revision ticket_id=%s", ticket_id)
        raise HTTPException(502, "The revised draft could not be evaluated. Try again.") from exc
    return approval_view(run, actor)


@router.get("/tickets/{ticket_id}/final-document")
def final_document(ticket_id: UUID, actor=Depends(staff), db: Session = Depends(get_db)):
    run = db.get(ApprovalRun, str(ticket_id))
    if not run or not run.final_document:
        raise HTTPException(404, "No final document is available.")
    document = run.final_document
    value = document["total_estimated_value"]
    total = f"USD {value['usd']} / COP {value['cop']}" if value else "Unconfirmed"
    lines = ["# Brasaland pricing proposal", "", f"Ticket: {ticket_id}",
             f"Generated: {document['generated_at']}", f"Estimated annual value: {total}"]
    for row in document["sections"]:
        lines += ["", f"## {row['department_id']}", row["content"]]
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="brasaland-proposal-{ticket_id}.md"',
                 "Cache-Control": "no-store"})
