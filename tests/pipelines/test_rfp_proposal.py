from uuid import uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine

from data.pipelines.rfp_intake import proposal
from data.pipelines.rfp_intake.storage import (
    DepartmentSection, IntakeTicket, RFPMetadata, claim, proposal_inputs,
    queue_proposal, save_proposal,
)


def test_generator_receives_department_evidence_and_feedback(monkeypatch):
    def generate(schema, instruction, facts):
        assert schema is proposal.Draft
        assert facts["department_id"] == "procurement"
        assert facts["format"] == proposal.FORMATS["procurement"]
        assert facts["key_aspects"]["evidence"][0]["page"] == 2
        assert facts["feedback_for_generator"] == "Confirm supplier lead time."
        return schema(content="Lucía will confirm supplier lead time and ingredient costs once volume is verified.")

    monkeypatch.setattr(proposal, "ask_model", generate)
    result = proposal.generate_section(
        {"department_id": "procurement", "format": proposal.FORMATS["procurement"],
         "key_aspects": {"evidence": [{"page": 2}]}},
        "Previous draft", "Confirm supplier lead time.",
    )
    assert "ingredient costs" in result.content


def test_setup_in_five_days_fails_briefing_rule():
    result = proposal.evaluate_compliance(
        "We guarantee setup in five business days.",
        {"department_id": "operaciones"},
    )
    assert result["pass"] is False
    assert "setup_sla" in result["rule_ids"]


@pytest.mark.parametrize("changes_pass", [True, False])
def test_review_loop_persists_last_attempt_and_handoff(tmp_path, monkeypatch, changes_pass):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    SQLModel.metadata.create_all(engine)
    ticket_id = str(uuid4())
    workstream = {"department_id": "operaciones", "owner": "Felipe Guerrero", "key_aspects": {}}
    with Session(engine) as db:
        db.add(IntakeTicket(id=ticket_id, created_by="marketing", filename="request.pdf",
            raw_pdf_path="intentionally-absent.pdf", status="intake_complete", job_state="complete",
            job_id="intake", released=True))
        db.add(RFPMetadata(ticket_id=ticket_id, details={"budget_range": "USD $60,000 per year"},
            handoff={"ticket_id": ticket_id, "workstreams": [workstream]}))
        db.add(DepartmentSection(ticket_id=ticket_id, **workstream))
        db.commit()
        job_id = queue_proposal(db, ticket_id).job_id
        with pytest.raises(ValueError):
            queue_proposal(db, ticket_id)
    action, attempt = claim(engine, ticket_id, job_id, proposal=True)
    assert action == "run"

    def generate(facts, previous, feedback):
        if previous:
            assert "10 business days" in feedback
        if previous and changes_pass:
            return proposal.Draft(content="Set up in 10 business days. Felipe will verify staffing availability before accepting the dates.")
        return proposal.Draft(content="We guarantee setup in five business days.")

    def ask(schema, instruction, facts):
        if schema is proposal.Relevance:
            return schema(missing_aspects=[])
        return schema(violations=[])

    monkeypatch.setattr(proposal, "generate_section", generate)
    monkeypatch.setattr(proposal, "ask_model", ask)
    monkeypatch.setattr(proposal, "evaluate_readability", lambda _: {"pass": True, "score": 12, "details": ""})
    metadata, handoff, saved = proposal_inputs(engine, ticket_id)
    transitions = []

    def checkpoint(status, updates):
        transitions.append(status)
        save_proposal(engine, ticket_id, job_id, attempt, status, updates)

    result = proposal.run_proposal(ticket_id, metadata, handoff, checkpoint, saved)
    section = result["sections"][0]
    assert section["iteration"] == (2 if changes_pass else 3)
    assert section["status"] == ("evaluated" if changes_pass else "needs_human_review")
    assert result["ceo_approval"] == "required"
    assert transitions[:2] == ["drafting", "under_evaluation"]
    status = "under_evaluation" if changes_pass else "needs_human_review"
    save_proposal(engine, ticket_id, job_id, attempt, status, {}, handoff=result)
    with Session(engine) as db:
        assert db.get(IntakeTicket, ticket_id).job_state == "complete"
        assert db.get(RFPMetadata, ticket_id).proposal_handoff == result
        assert db.get(DepartmentSection, (ticket_id, "operaciones")).draft_result["draft_content"] == section["draft_content"]


@pytest.mark.parametrize(("budget", "expected"), [
    ("Estimated annual contract value: $60,000–$75,000 USD", "required"),
    ("Valor anual: 55.000 USD", "required"),
    ("USD 50,000 per year", "unconfirmed"),
    ("USD 60,000", "unconfirmed"),
    (None, "unconfirmed"),
])
def test_annual_ceo_approval_flag(budget, expected):
    assert proposal.approval_requirement(budget) == expected


def test_api_queues_existing_ticket_and_worker_publishes_review(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    database_url = f"sqlite:///{tmp_path / 'api.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    from services.api.app import database, rfp_routes

    engine = create_engine(database_url)
    monkeypatch.setattr(database, "engine", engine)
    SQLModel.metadata.create_all(engine)
    ticket_id = str(uuid4())
    workstream = {"department_id": "operaciones", "owner": "Felipe Guerrero", "key_aspects": {}}
    with Session(engine) as db:
        db.add(IntakeTicket(id=ticket_id, created_by="marketing", filename="request.pdf",
            raw_pdf_path="intentionally-absent.pdf", status="intake_complete", job_state="complete",
            job_id="intake", released=True))
        db.add(RFPMetadata(ticket_id=ticket_id, details={},
            handoff={"ticket_id": ticket_id, "workstreams": [workstream]}))
        db.add(DepartmentSection(ticket_id=ticket_id, **workstream))
        db.commit()

    monkeypatch.setattr(proposal, "generate_section", lambda *args: proposal.Draft(content="We guarantee setup in five business days."))
    monkeypatch.setattr(proposal, "ask_model", lambda schema, *_: schema(missing_aspects=[]))
    messages = []
    monkeypatch.setattr(rfp_routes.draft_rfp_proposal, "apply_async", lambda **message: messages.append(message))
    app = FastAPI()
    app.include_router(rfp_routes.router)
    app.dependency_overrides[rfp_routes.staff] = lambda: {"id": "marketing"}
    app.dependency_overrides[rfp_routes.review_access] = lambda: {"id": "marketing", "role": "marketing"}
    client = TestClient(app)
    url = f"/api/rfp-intake/tickets/{ticket_id}"

    response = client.post(f"{url}/proposal")
    assert response.status_code == 202
    assert response.json()["job_state"] == "queued"
    assert client.post(f"{url}/proposal").status_code == 409
    assert len(messages) == 1
    rfp_routes.draft_rfp_proposal.run(*messages[0]["args"])

    details = client.get(url).json()
    assert details["status"] == "needs_human_review"
    assert details["proposal_handoff"]["ticket_id"] == ticket_id
    assert details["proposal_handoff"]["sections"][0]["evaluation_results"]["compliance"]["rule_ids"] == ["setup_sla"]
