from datetime import timedelta
import os
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from sqlmodel import Session, SQLModel, create_engine

from data.pipelines.rfp_intake import analysis, storage
from data.pipelines.rfp_intake.graph import run_intake


@pytest.mark.parametrize(("text", "valid"), [
    ("Request for proposal: co-branded concession at 3 resorts in Florida.", True),
    ("Quisiéramos una propuesta de catering semanal para 220 personas en Medellín.", True),
    ("Asunto: Pregunta sobre franquicias. Quiero saber cómo funciona.", False),
    ("Catering for 500 people: our completed contract for filing only.", False),
])
def test_classifier(text, valid):
    assert analysis.classify(text)["valid"] is valid


def test_procurement_requires_missing_budget_and_does_not_invent_numbers():
    section = analysis.analyse_department(
        "procurement", {"scope": "220 people", "budget_range": None},
        [{"page": 2, "quote": "Catering for 220 people each week."}],
    )
    aspects = section["key_aspects"]
    assert section["owner"] == "Lucía Fernández"
    assert aspects["open_questions"] == ["Is there a budget or target spend?"]
    assert aspects["figures"] == [{"field": "headcount", "value": "220", "cadence": "each week",
                                  "page": 2, "quote": "Catering for 220 people each week."}]


def test_department_allowlist_and_conflicts():
    rows = analysis.extracts("## Page 1\n\nDepartment of Shipping must confirm travel.\nCatering for 220 people per week.")
    metadata, tasks, unresolved = analysis.orchestrate(rows, {"scope": "catering"})
    assert set(tasks) == {"marketing", "operaciones", "procurement"}
    assert unresolved[0]["mentioned_department"].startswith("Shipping")
    one = analysis.analyse_department("operaciones", metadata, [{"page": 1, "quote": "220 people per event"}])
    two = analysis.analyse_department("procurement", metadata, [{"page": 2, "quote": "220 people per week"}])
    handoff = analysis.synthesize("ticket-1", metadata, [one, two], unresolved)
    assert handoff["ticket_id"] == "ticket-1"
    assert handoff["conflicts"][0]["owner"] == "Camila Ospina"
    assert len(handoff["conflicts"][0]["claims"]) == 2


def test_empty_pdf_is_a_processing_failure(tmp_path):
    path = tmp_path / "empty.pdf"
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(path)
    with pytest.raises(ValueError, match="no extractable text"):
        run_intake("ticket", path)


@pytest.fixture
def engine(tmp_path):
    connection = create_engine(f"sqlite:///{tmp_path / 'rfp.db'}")
    SQLModel.metadata.create_all(connection)
    return connection


def create_ticket(engine):
    ticket_id, job_id = str(uuid4()), str(uuid4())
    with Session(engine) as db:
        db.add(storage.IntakeTicket(id=ticket_id, job_id=job_id, created_by="marketing", filename="request.pdf", raw_pdf_path="data/raw/request.pdf"))
        db.commit()
    return ticket_id, job_id


def test_crash_reprocess_and_stale_worker_cannot_publish(engine):
    ticket, job = create_ticket(engine)
    assert storage.claim(engine, ticket, job) == ("run", 1)
    assert storage.claim(engine, ticket, job) == ("leased", None)
    with Session(engine) as db:
        row = db.get(storage.IntakeTicket, ticket)
        row.updated_at = storage.now() - timedelta(minutes=13)
        db.commit()
        assert storage.display_job(row) == "stalled"
        assert row.status == "analyzing"
        new_job = storage.requeue(db, ticket).job_id
    assert storage.claim(engine, ticket, job) == ("ignore", None)
    assert storage.claim(engine, ticket, new_job) == ("run", 1)
    storage.finish(engine, ticket, job, 1, result={"classification": {"valid": False, "reason": "stale"}})
    with Session(engine) as db:
        assert db.get(storage.IntakeTicket, ticket).job_state == "running"


def test_release_handoff_atomically(engine):
    ticket, job = create_ticket(engine)
    storage.claim(engine, ticket, job)
    workstream = {"department_id": "marketing", "owner": "Camila", "key_aspects": {"open_questions": []}}
    storage.finish(engine, ticket, job, 1, result={
        "classification": {"valid": True, "reason": "accepted"},
        "metadata": {"scope": "catering"}, "sections": [workstream],
        "handoff": {"ticket_id": ticket, "workstreams": [workstream]},
    })
    with Session(engine) as db:
        assert db.get(storage.IntakeTicket, ticket).status == "intake_complete"
        assert db.get(storage.RFPMetadata, ticket).handoff["ticket_id"] == ticket
        assert db.get(storage.DepartmentSection, (ticket, "marketing")).owner == "Camila"


@pytest.mark.parametrize(("n", "expected"), [
    (1, ["marketing", "operaciones", "procurement", "training"]),
    (2, ["marketing", "operaciones", "procurement"]),
    (3, None),
])
def test_official_sample_pdf(n, expected):
    folder = os.getenv("BRASALAND_RFP_SAMPLES")
    if not folder:
        pytest.skip("Set BRASALAND_RFP_SAMPLES to the downloaded official PDF folder.")
    outcome = run_intake(f"sample-{n}", Path(folder) / f"brasaland-request-{n}.pdf")
    assert outcome["classification"]["valid"] is (expected is not None)
    if expected:
        assert outcome["metadata"]["departments_needed"] == expected
        assert outcome["metadata"]["location"] == ("Florida" if n == 1 else "Medellín")
        assert outcome["metadata"]["deadline"]
        assert bool(outcome["metadata"]["budget_range"]) is (n == 1)
