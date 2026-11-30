"""Exercise the real endpoint, compiled graph and SQLite with a deterministic generation gateway."""

import sqlite3
from uuid import uuid4

import pytest

from services.api.app.rag import agent_routes as routes
from services.api.app.rag import graph
from services.api.app.rag.memory_generation import ManagerAnswer, MemoryCandidate, validate_candidate
from services.api.app.rag.memory_store import (
    create_proposal, get_pending_proposal, init_memory_store, maintain_memory_store, read_memories,
)

ALEX = {"id": "manager-alex", "role": "admin"}
BLAIR = {"id": "manager-blair", "role": "admin"}


@pytest.fixture
def db(monkeypatch, tmp_path):
    path = tmp_path / "memory.sqlite3"
    monkeypatch.setenv("AGENT_MEMORY_DB", str(path))
    monkeypatch.delenv("AGENT_MEMORY_ACCESS_JSON", raising=False)
    init_memory_store()
    monkeypatch.setattr(graph, "classify_agent_question", lambda _: {"route": "rag"})
    monkeypatch.setattr(graph, "retrieve", lambda _: [])
    return path


def ask(question, conversation, proposal=None, actor=ALEX):
    return routes.ask_agent(routes.AgentQuestion(
        question=question, conversation_id=conversation, memory_proposal_id=proposal,
    ), current_user=actor)


def format_generator(question, documents, live, memory):
    if "from now on" in question.lower():
        value = "table" if "table" in question else "summary"
        return ManagerAnswer(answer=f"I can use the {value} format.", language="en", memory_proposal=MemoryCandidate(
            kind="report_format", recurring=True, evidence=question, value=value,
        ))
    value = next((row["fact"] for row in memory["facts"] if row["topic"] == "report_format"), "default")
    return ManagerAnswer(answer=f"Report format: {value}", language="en", memory_proposal=None)


def audit(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT decision, decided_by, decided_at, source_turn_id FROM memory_proposals ORDER BY rowid").fetchall()


def test_approved_preference_is_recalled_in_a_new_conversation(db, monkeypatch):
    monkeypatch.setattr(graph, "response_with_memory", format_generator)
    conversation = uuid4()
    first = ask("From now on, use a table for my reports.", conversation)
    assert first.memory_proposal and "table" in first.memory_proposal["prompt"]
    assert not read_memories(actor_id=ALEX["id"])
    accepted = ask("Yes", conversation, first.memory_proposal["id"])
    assert accepted.memory_decision == "approved"
    assert ask("Prepare the weekly report.", uuid4()).answer == "Report format: table"
    assert ask("Prepare the weekly report.", uuid4(), actor=BLAIR).answer == "Report format: default"
    [(decision, actor, timestamp, source)] = audit(db)
    assert (decision, actor, source) == ("approved", ALEX["id"], first.run_id)
    assert timestamp


def test_rejection_leaves_memory_unchanged_and_continues_same_turn(db, monkeypatch):
    monkeypatch.setattr(graph, "response_with_memory", format_generator)
    conversation = uuid4()
    first = ask("From now on, use a summary for my reports.", conversation)
    rejected = ask("No\nPrepare the weekly report.", conversation, first.memory_proposal["id"])
    assert rejected.memory_decision == "rejected"
    assert rejected.answer == "Report format: default"
    assert audit(db)[0][0] == "rejected"
    assert not read_memories(actor_id=ALEX["id"])


def test_spanish_edit_and_ambiguous_reply(db, monkeypatch):
    monkeypatch.setattr(graph, "response_with_memory", format_generator)
    conversation = uuid4()
    first = ask("From now on, use a summary for my reports.", conversation)
    edited = ask("Editar: tabla", conversation, first.memory_proposal["id"])
    assert edited.memory_decision == "edited"
    first = ask("From now on, use a summary for my reports.", conversation)
    fallback = ask("Yes, maybe. What were yesterday’s sales?", conversation, first.memory_proposal["id"])
    assert fallback.memory_decision == "discarded"
    assert fallback.answer == "Report format: table"
    assert [row[0] for row in audit(db)] == ["edited", "discarded"]


@pytest.mark.parametrize("question", [
    "What was the average ticket yesterday?",
    "Thanks, that answers my question.",
    "Can you translate this into English for the report?",
    "Always use a table for payroll and individual salary reports.",
    "Always use a table for customer alice@example.com.",
    "Please use a table for this report.",
])
def test_no_proposal_even_if_model_proposes_an_ineligible_fact(question):
    candidate = MemoryCandidate(kind="report_format", recurring=True, evidence=question, value="table")
    assert validate_candidate(candidate, question, {"actor_id": ALEX["id"], "access": {}}, {}) is None


def test_single_pending_expiry_and_audit(db):
    args = dict(conversation_id="same", proposed_to=ALEX["id"], source_turn_id="turn-1",
                category="communication_preference", scope_key="manager:manager-alex",
                topic="report_format", validated_fact="table")
    create_proposal(**args)
    with pytest.raises(sqlite3.IntegrityError):
        create_proposal(**args)
    assert get_pending_proposal(conversation_id="same", actor_id=BLAIR["id"]) is None
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE memory_proposals SET created_at = datetime('now','-2 days')")
    maintain_memory_store()
    assert get_pending_proposal(conversation_id="same", actor_id=ALEX["id"]) is None
    assert audit(db)[0][0] == "discarded"
    assert not read_memories(actor_id=ALEX["id"])


def test_location_scope_and_verified_repeated_escalation():
    location = "medellin_centro"
    memory = {"actor_id": ALEX["id"], "access": {location: ["10"]}, "location": location}
    message = "That zero sales alert was a scheduled power outage, it happened twice."
    candidate = MemoryCandidate(kind="resolved_escalation", recurring=True, evidence=message,
                                location=location, value="scheduled_power_outage")
    record = {"id": 1, "branch": location, "status": "resolved", "description": "zero sales after scheduled power outage"}
    service = {"incident_service": {"incidents": [record]}}
    assert validate_candidate(candidate, message, memory, service) is None
    service["incident_service"]["incidents"].append({**record, "id": 2})
    assert validate_candidate(candidate, message, memory, service).fact == "scheduled_power_outage"
    assert validate_candidate(candidate, message, {**memory, "access": {}}, service) is None
