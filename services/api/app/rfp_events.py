"""Durable SSE feed for new Brasaland RFP tickets."""

import asyncio
import json
from time import monotonic

from fastapi.encoders import jsonable_encoder
from sqlalchemy import JSON, Column, text
from sqlmodel import Field, Session, SQLModel, select
from starlette.concurrency import run_in_threadpool

from data.pipelines.rfp_intake.storage import IntakeTicket


class RFPRegistration(SQLModel, table=True):
    __tablename__ = "rfp_intake_registrations"
    id: int | None = Field(default=None, primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_intake_tickets.id", unique=True)
    payload: dict = Field(sa_column=Column(JSON, nullable=False))


def record_registration(db: Session, ticket: IntakeTicket):
    # Sequence values must become visible in order, even across API workers.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(726370011)"))
    db.add(RFPRegistration(ticket_id=ticket.id, payload=jsonable_encoder({
        "ticket_id": ticket.id,
        "filename": ticket.filename,
        "status": ticket.status,
        "job_state": ticket.job_state,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
    })))


def latest_registration(engine):
    with Session(engine) as db:
        return db.exec(select(RFPRegistration.id).order_by(RFPRegistration.id.desc()).limit(1)).first() or 0


def registrations_after(engine, cursor):
    with Session(engine) as db:
        return db.exec(select(RFPRegistration).where(RFPRegistration.id > cursor)
                       .order_by(RFPRegistration.id).limit(100)).all()


async def registration_stream(engine, cursor, auth_seconds):
    expires = monotonic() + min(auth_seconds, 300)
    keepalive = monotonic() + 15
    yield f"id: {cursor}\nevent: rfp_stream_ready\ndata: {{}}\n\n"
    while monotonic() < expires:
        rows = await run_in_threadpool(registrations_after, engine, cursor)
        for row in rows:
            if monotonic() >= expires:
                return
            cursor = row.id
            yield f"id: {cursor}\nevent: rfp_ticket_created\ndata: {json.dumps(row.payload)}\n\n"
        if rows:
            keepalive = monotonic() + 15
            continue
        if monotonic() >= keepalive:
            yield ": keep-alive\n\n"
            keepalive = monotonic() + 15
        await asyncio.sleep(min(1, max(0, expires - monotonic())))
