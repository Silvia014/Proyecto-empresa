from pathlib import Path
from uuid import uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine

from data.pipelines.rfp_intake import approval, proposal, storage
from data.pipelines.rfp_intake.terms import Terms

SAMPLE = (
    "Request for proposal: recurring catering for 220 employees. "
    "Please send a proposal with pricing for weekly service in Medellin."
)
DRAFT = (
    "The proposal reflects consistent quality, warm experience, and speed of service. "
    "The offer is valid for 30 days from issuance. The setup window is 10 business days. "
    "Capacity, staffing and supplier costs must be confirmed before commercial commitments."
)


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setenv("RFP_APPROVAL_CHECKPOINT", str(tmp_path / "approval.sqlite"))
    return engine


def seed(engine, *, annual="USD 60,000 per year", pdf=None):
    from data.pipelines.rfp_intake import graph

    ticket_id, job_id = str(uuid4()), str(uuid4())
    with Session(engine) as db:
        db.add(storage.IntakeTicket(id=ticket_id, created_by="marketing", filename="request.pdf",
            raw_pdf_path=str(pdf or "fixture.pdf"), job_id=job_id))
        db.commit()
    assert storage.claim(engine, ticket_id, job_id) == ("run", 1)
    if pdf is not None:
        result = graph.run_intake(ticket_id, pdf)
    else:
        original = graph.pdf_to_markdown
        graph.pdf_to_markdown = lambda _: f"## Page 1\n\n{SAMPLE}"
        try:
            result = graph.run_intake(ticket_id, Path("fixture.pdf"))
        finally:
            graph.pdf_to_markdown = original
        result["metadata"]["budget_range"] = annual
    storage.finish(engine, ticket_id, job_id, 1, result=result)
    return ticket_id


def draft(engine, ticket_id, monkeypatch):
    monkeypatch.setattr(proposal, "ask_model", lambda schema, instruction, facts: {
        proposal.Draft: proposal.Draft(content=DRAFT + (" Mariana Restrepo must approve the proposal." if facts.get("ceo_approval") == "required" and facts.get("department_id") == "marketing" else ""), terms=Terms(setup_business_days=10)),
        proposal.Relevance: proposal.Relevance(missing_aspects=[]),
        proposal.Compliance: proposal.Compliance(violations=[]),
    }[schema])
    with Session(engine) as db:
        job_id = storage.queue_proposal(db, ticket_id).job_id
    _, attempt = storage.claim(engine, ticket_id, job_id, proposal=True)
    metadata, handoff, saved = storage.proposal_inputs(engine, ticket_id)
    result = proposal.run_proposal(ticket_id, metadata, handoff, lambda status, updates:
        storage.save_proposal(engine, ticket_id, job_id, attempt, status, updates), saved)
    storage.save_proposal(engine, ticket_id, job_id, attempt, "under_evaluation", {}, handoff=result)


def decide(db, ticket, department, action="approve", version=1):
    return approval.resume_approval(db, ticket, department,
        approval.Decision(action=action, version=version, comment="Checked the source requirements."), department)


def test_all_parts_with_independent_resume_and_ceo(workflow, monkeypatch):
    import os

    folder = os.getenv("BRASALAND_RFP_SAMPLES")
    pdf = Path(folder) / "brasaland-request-1.pdf" if folder else None
    ticket = seed(workflow, pdf=pdf)
    draft(workflow, ticket, monkeypatch)
    with Session(workflow) as db:
        run = approval.start_approval(db, ticket)
        assert db.get(storage.IntakeTicket, ticket).status == "waiting_for_approval"
        departments = list(run.state["sections"])
        assert "marketing" in departments and "operaciones" in departments
        assert run.state["sections"]["marketing"]["approval_status"] == "pending"
    with Session(workflow) as db:
        run = decide(db, ticket, "operaciones")
        assert run.state["sections"]["operaciones"]["approval_status"] == "approved"
        assert run.state["sections"]["marketing"]["approval_status"] == "pending"
        assert run.final_document is None
        for department in departments:
            if department != "operaciones":
                run = decide(db, ticket, department)
        assert run.state["ceo"]["approval_status"] == "pending"
        assert run.final_document is None
        run = decide(db, ticket, "ceo")
        assert db.get(storage.IntakeTicket, ticket).status == "done"
        assert run.final_document["ticket_id"] == ticket
        assert len(run.final_document["sections"]) == len(departments)
        assert run.state["trace"][-1]["node"] == "final_synthesis"


def test_rejection_and_revision_limit(workflow, monkeypatch):
    ticket = seed(workflow, annual=None)
    draft(workflow, ticket, monkeypatch)
    monkeypatch.setattr(approval, "evaluate_revision", lambda row, *_: row["evaluation_results"])
    with Session(workflow) as db:
        approval.start_approval(db, ticket)
        for version in range(1, approval.MAX_REVISIONS + 1):
            decide(db, ticket, "marketing", action="reject", version=version)
            approval.revise_section(db, ticket, "marketing",
                approval.Revision(version=version, content=DRAFT), "marketing")
        decide(db, ticket, "marketing", action="reject", version=approval.MAX_REVISIONS + 1)
        with pytest.raises(ValueError, match="Revision limit"):
            approval.revise_section(db, ticket, "marketing",
                approval.Revision(version=approval.MAX_REVISIONS + 1, content=DRAFT), "marketing")
        assert db.get(storage.IntakeTicket, ticket).status == "waiting_for_approval"


def test_structured_arbitration():
    sections = {
        "operaciones": {"terms": {"setup_business_days": 5, "unit_price": {"basis": "cover", "usd": 10, "cop": 40000}},
                        "evaluation_results": {"compliance": {"rule_ids": []}}},
        "procurement": {"terms": {"unit_price": {"basis": "cover", "usd": 12, "cop": 48000}},
                        "evaluation_results": {"compliance": {"rule_ids": []}}},
        "marketing": {"terms": {"annual_usd": 51000, "annual_cop": 204000000},
                      "evaluation_results": {"compliance": {"rule_ids": []}}},
    }
    result = approval.arbitration_graph.invoke({"sections": sections, "intake_ceo_required": False})
    assert {row["id"]: row["arbiter"] for row in result["conflicts"]} == {
        "cost-vs-feasibility": "Camila Ospina", "setup-sla-breach": "Felipe Guerrero",
        "ceo-threshold": "Mariana Restrepo",
    }


def test_upload_to_download_http(workflow, monkeypatch, tmp_path):
    import os

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    folder = os.getenv("BRASALAND_RFP_SAMPLES")
    if not folder:
        pytest.skip("Set BRASALAND_RFP_SAMPLES to exercise real multipart upload.")
    monkeypatch.setenv("DATABASE_URL", str(workflow.url))
    from services.api.app import database, rfp_routes

    monkeypatch.setattr(database, "engine", workflow)
    monkeypatch.setattr(storage, "RAW_DIRECTORY", tmp_path / "uploads")
    monkeypatch.setattr(rfp_routes.process_rfp, "apply_async", lambda **job: rfp_routes.process_rfp.run(*job["args"]))
    monkeypatch.setattr(rfp_routes.draft_rfp_proposal, "apply_async",
                        lambda **job: rfp_routes.draft_rfp_proposal.run(*job["args"]))
    def model(schema, instruction, facts):
        if schema is proposal.Draft:
            return schema(content=DRAFT + " Mariana Restrepo must approve the proposal.")
        if schema is proposal.Relevance:
            return schema(missing_aspects=[])
        return schema(violations=[])

    monkeypatch.setattr(proposal, "ask_model", model)
    app = FastAPI()
    app.include_router(rfp_routes.router)
    actor = {"id": "marketing", "role": "marketing"}
    app.dependency_overrides[rfp_routes.staff] = lambda: actor
    app.dependency_overrides[rfp_routes.get_current_inventory_user] = lambda: actor
    for department in approval.OWNERS:
        monkeypatch.setenv(f"RFP_APPROVER_{department.upper()}_ID", department)
    browser = TestClient(app)
    root = "/api/rfp-intake/tickets"
    pdf = Path(folder) / "brasaland-request-1.pdf"
    with pdf.open("rb") as file:
        response = browser.post(root, files={"file": (pdf.name, file, "application/pdf")})
    assert response.status_code == 202
    path = f"{root}/{response.json()['ticket_id']}"
    assert browser.get(path).json()["status"] == "intake_complete"
    assert browser.post(f"{path}/proposal").status_code == 202
    assert browser.get(path).json()["status"] == "under_evaluation"
    assert browser.post(f"{path}/approvals").status_code == 200
    assert browser.get(f"{path}/final-document").status_code == 404

    payload = {"action": "approve", "version": 1}
    def resume(department):
        return browser.post(f"{path}/approvals/{department}/resume", json=payload)

    assert resume("operaciones").status_code == 403
    for department in ("operaciones", "procurement", "training", "marketing", "ceo"):
        actor.update(id=department, role="marketing" if department == "marketing" else "viewer")
        assert resume(department).status_code == 200
    actor.update(id="marketing", role="marketing")
    assert browser.get(path).json()["status"] == "done"
    exported = browser.get(f"{path}/final-document")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["Content-Disposition"]
    assert "## procurement" in exported.text
