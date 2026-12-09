"""Resumable departmental approvals and deterministic Brasaland arbitration."""

from hashlib import sha256
import json
from pathlib import Path
import os
from typing import Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, model_validator

from .analysis import DEPARTMENTS
from .proposal import evaluate_compliance, evaluate_readability, evaluate_relevance
from .storage import ApprovalRun, IntakeTicket, RFPMetadata, audit, now
from .terms import Terms
from sqlmodel import select

OWNERS = {key: owner for key, (owner, _) in DEPARTMENTS.items()} | {"ceo": "Mariana Restrepo"}
MAX_REVISIONS = 3


class Decision(BaseModel):
    action: Literal["approve", "reject", "request_changes"]
    version: int = Field(ge=1)
    comment: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def reason_required(self):
        if self.action != "approve" and not self.comment.strip():
            raise ValueError("Explain why the section needs changes or was rejected.")
        return self


class Revision(BaseModel):
    version: int = Field(ge=1)
    content: str = Field(min_length=30, max_length=6000)
    terms: Terms = Field(default_factory=Terms)


class ReviewState(TypedDict, total=False):
    section: dict
    decision: dict
    trace: list[dict]


def event(node, actor, inputs, output):
    return {"node": node, "actor": actor, "input": inputs, "output": output, "at": now().isoformat()}


def build_graph(saver):
    def prepare(state):
        section = state["section"]
        return {"trace": [event("prepare_review", "approval workflow", section, "awaiting decision")]}

    def review(state):
        section = state["section"]
        response = interrupt(section)
        decision = Decision.model_validate(response)
        if decision.version != section["version"]:
            raise ValueError("The decision targets an older draft.")
        recorded = {**decision.model_dump(), "actor_id": response["actor_id"],
                    "approver": OWNERS[section["department_id"]], "at": now().isoformat()}
        return {"decision": recorded, "trace": state["trace"] + [
            event("human_review", recorded["approver"], section, recorded)
        ]}

    graph = StateGraph(ReviewState)
    graph.add_node("prepare_review", prepare)
    graph.add_node("human_review", review)
    graph.add_edge(START, "prepare_review")
    graph.add_edge("prepare_review", "human_review")
    graph.add_edge("human_review", END)
    return graph.compile(checkpointer=saver)


def review_branch(ticket_id, section, response=None):
    path = Path(os.getenv("RFP_APPROVAL_CHECKPOINT", ".local/rfp-approvals.sqlite3")).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fingerprint = sha256(json.dumps(section, sort_keys=True).encode()).hexdigest()[:16]
    config = {"configurable": {"thread_id": f"rfp-{ticket_id}:{section['department_id']}:{section['version']}:{fingerprint}"}}
    with SqliteSaver.from_conn_string(str(path)) as saver:
        graph = build_graph(saver)
        previous = graph.get_state(config)
        if not previous.values:
            graph.invoke({"section": section}, config)
            previous = graph.get_state(config)
        if response is None:
            return previous.values
        if previous.values.get("decision"):
            recorded = previous.values["decision"]
            if any(recorded[key] != value for key, value in response.items()):
                raise ValueError("A different decision was already recorded for this draft.")
            return previous.values
        return graph.invoke(Command(resume=response), config)


def arbitrate(sections, intake_ceo_required):
    conflicts = []
    terms = {key: Terms.model_validate(section.get("terms", {})) for key, section in sections.items()}
    for key, term in terms.items():
        violations = sections[key]["evaluation_results"]["compliance"].get("rule_ids", [])
        if (term.setup_business_days is not None and term.setup_business_days < 10) or "setup_sla" in violations:
            conflicts.append({"id": "setup-sla-breach", "arbiter": OWNERS["operaciones"],
                              "escalates_to": OWNERS["marketing"] if key != "operaciones" else None,
                              "sections": [key], "action": "Allow at least 10 business days."})
    price = terms.get("operaciones", Terms()).unit_price
    cost = terms.get("procurement", Terms()).unit_price
    if price and cost and price.basis == cost.basis and (cost.usd > price.usd or cost.cop > price.cop):
        conflicts.append({"id": "cost-vs-feasibility", "arbiter": OWNERS["marketing"],
                          "sections": ["operaciones", "procurement"], "action": "Raise the price or reduce scope."})
    annual = terms.get("marketing", Terms()).annual_usd
    required = intake_ceo_required or any(term.annual_usd and term.annual_usd > 50_000 for term in terms.values())
    if required:
        conflicts.append({"id": "ceo-threshold", "arbiter": OWNERS["ceo"], "sections": [],
                          "action": "CEO approval is required before synthesis."})
    return conflicts, required, annual


class ArbitrationState(TypedDict):
    sections: dict
    intake_ceo_required: bool
    conflicts: list[dict]
    ceo_required: bool


def arbitration_node(state):
    conflicts, required, _ = arbitrate(state["sections"], state["intake_ceo_required"])
    return {"conflicts": conflicts, "ceo_required": required}


arbitration_builder = StateGraph(ArbitrationState)
arbitration_builder.add_node("arbitrate", arbitration_node)
arbitration_builder.add_edge(START, "arbitrate")
arbitration_builder.add_edge("arbitrate", END)
arbitration_graph = arbitration_builder.compile()


def evaluate_revision(section, revision, facts):
    content = revision.content
    readable = evaluate_readability(content)
    relevant = evaluate_relevance(content, facts)
    compliant = evaluate_compliance(content, facts)
    return {
        "section_id": section["evaluation_results"]["section_id"],
        "department_id": section["department_id"],
        "readability": readable, "relevance": relevant, "compliance": compliant,
        "overall_pass": all(row["pass"] for row in (readable, relevant, compliant)),
        "feedback_for_generator": " ".join(
            ([] if readable["pass"] else [readable["details"]]) + relevant["missing_aspects"] + compliant["violations"]
        ),
    }


def lock_ticket(db, ticket_id):
    ticket = db.exec(select(IntakeTicket).where(IntakeTicket.id == ticket_id).with_for_update()).first()
    if ticket is None:
        raise LookupError(ticket_id)
    return ticket


def _snapshot(section):
    return {key: value for key, value in section.items() if key != "approval_status"}


def _record(run, node, actor, inputs, output):
    run.state["trace"].append(event(node, actor, inputs, output))


def _sync(run, ticket):
    sections = run.state["sections"]
    checked = arbitration_graph.invoke({"sections": sections, "intake_ceo_required": run.state["intake_ceo_required"]})
    conflicts = checked["conflicts"]
    required = checked["ceo_required"]
    departmental_complete = all(row["approval_status"] == "approved" for row in sections.values())
    ceo = run.state.get("ceo")
    run.state["conflicts"] = [
        conflict for conflict in conflicts
        if conflict["id"] != "ceo-threshold" or not ceo or ceo["approval_status"] != "approved"
    ]
    _record(run, "arbitrate", "Brasaland briefing rules",
            {key: {"terms": row["terms"], "compliance": row["evaluation_results"]["compliance"]} for key, row in sections.items()},
            run.state["conflicts"])
    blocked = {key for conflict in conflicts for key in conflict["sections"]}
    for key, row in sections.items():
        if key in blocked or not row["evaluation_results"]["compliance"]["pass"]:
            row["approval_status"] = "request_changes"
    if not departmental_complete or any(row["approval_status"] != "approved" for row in sections.values()):
        return
    if required:
        if not ceo:
            ceo = {"department_id": "ceo", "owner": OWNERS["ceo"], "version": 1,
                   "approval_status": "pending", "content": "Review the consolidated annual contract estimate.",
                   "approved_sections": [dict(row) for row in sections.values()],
                   "intake_budget": run.state["intake_budget"]}
            run.state["ceo"] = ceo
            branch = review_branch(ticket.id, _snapshot(ceo))
            run.state["trace"].extend(branch["trace"])
        if ceo["approval_status"] != "approved":
            return
    annual = Terms.model_validate(sections["marketing"]["terms"])
    final_sections = [
        {"department_id": key, "content": row["content"], "approver": row["owner"],
         "approved_at": row["decision"]["at"], "terms": row["terms"]}
        for key, row in sections.items()
    ]
    run.final_document = {
        "ticket_id": ticket.id, "sections": final_sections,
        "total_estimated_value": {"usd": str(annual.annual_usd), "cop": str(annual.annual_cop)}
        if annual.annual_usd is not None else None,
        "generated_at": now().isoformat(),
    }
    _record(run, "final_synthesis", "document synthesizer", list(sections), run.final_document)
    ticket.status = "done"


def _commit(db, ticket, run):
    # JSON columns require replacement so nested state changes are tracked.
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(run, "state")
    ticket.updated_at = now()
    db.commit()
    db.refresh(run)
    return run


def start_approval(db, ticket_id):
    ticket = lock_ticket(db, ticket_id)
    existing = db.get(ApprovalRun, ticket_id)
    if existing is not None:
        return existing
    metadata = db.get(RFPMetadata, ticket_id)
    handoff = metadata.proposal_handoff if metadata else None
    if ticket.status not in {"under_evaluation", "needs_human_review"} or ticket.job_state != "complete" or not handoff:
        raise ValueError("Finish proposal evaluation before requesting approvals.")
    sections = {
        row["department_id"]: {
            "department_id": row["department_id"], "owner": OWNERS[row["department_id"]],
            "content": row["draft_content"], "evaluation_results": row["evaluation_results"],
            "terms": row.get("terms", {}), "version": 1, "approval_status": "pending",
        }
        for row in handoff["sections"]
    }
    if "marketing" not in sections or handoff["ticket_id"] != ticket_id:
        raise ValueError("The proposal handoff is incomplete.")
    run = ApprovalRun(ticket_id=ticket_id, state={
        "sections": sections, "trace": [], "intake_ceo_required": handoff["ceo_approval"] == "required",
        "intake_budget": metadata.details.get("budget_range"), "conflicts": [],
    })
    for scope in metadata.handoff["workstreams"]:
        sections[scope["department_id"]]["key_aspects"] = scope["key_aspects"]
    for row in sections.values():
        run.state["trace"].extend(review_branch(ticket.id, _snapshot(row))["trace"])
    ticket.status = "waiting_for_approval"
    _sync(run, ticket)
    audit(db, ticket, "approval_started")
    db.add(run)
    return _commit(db, ticket, run)


def resume_approval(db, ticket_id, department, decision, actor_id):
    ticket = lock_ticket(db, ticket_id)
    run = db.get(ApprovalRun, ticket_id)
    if not run:
        raise ValueError("Start departmental approval first.")
    row = run.state.get("ceo") if department == "ceo" else run.state["sections"].get(department)
    if not row or decision.version != row["version"]:
        raise ValueError("This draft version is no longer available for approval.")
    if row["approval_status"] != "pending":
        raise ValueError("This draft is not awaiting a decision.")
    if department == "ceo" and decision.action == "request_changes":
        raise ValueError("The CEO may approve or reject the completed proposal.")
    response = {**decision.model_dump(), "actor_id": actor_id}
    branch = review_branch(ticket_id, _snapshot(row), response)
    row["decision"] = branch["decision"]
    row["approval_status"] = {"approve": "approved", "reject": "rejected",
                              "request_changes": "request_changes"}[decision.action]
    run.state["trace"].append(branch["trace"][-1])
    _sync(run, ticket)
    audit(db, ticket, "approval_decided", f"{department}: {decision.action}")
    return _commit(db, ticket, run)


def _revision_target(db, ticket_id, department, version):
    ticket = lock_ticket(db, ticket_id)
    run = db.get(ApprovalRun, ticket_id)
    row = run.state["sections"].get(department) if run else None
    if not row or row["version"] != version or row["approval_status"] not in {"request_changes", "rejected"}:
        raise ValueError("Only the current rejected draft or a draft needing changes can be revised.")
    if row["version"] > MAX_REVISIONS:
        raise ValueError("Revision limit reached. The ticket stays open for manual handling.")
    return ticket, run, row


def revise_section(db, ticket_id, department, revision, actor_id):
    from .proposal import FORMATS

    _, run, row = _revision_target(db, ticket_id, department, revision.version)
    metadata = db.get(RFPMetadata, ticket_id)
    terms = revision.terms.model_dump(mode="json")
    facts = {
        "department_id": department, "owner": row["owner"], "format": FORMATS[department],
        "metadata": {key: metadata.details.get(key) for key in ("client_name", "location", "service_type", "scope", "deadline")},
        "key_aspects": row["key_aspects"], "proposed_terms": terms,
        "ceo_approval": "required" if run.state["intake_ceo_required"] else "unconfirmed",
    }
    # Avoid holding a ticket lock during model calls. Another branch may approve in the meantime.
    original = dict(row)
    db.rollback()
    result = evaluate_revision(original, revision, facts)
    ticket, run, row = _revision_target(db, ticket_id, department, revision.version)
    previous = row["version"]
    row.pop("decision", None)
    row.update(content=revision.content, version=previous + 1, approval_status="pending",
               terms=terms, evaluation_results=result)
    _record(run, "revise_section", actor_id, {"department_id": department, "version": previous}, dict(row))
    run.state["trace"].extend(review_branch(ticket.id, _snapshot(row))["trace"])
    _sync(run, ticket)
    return _commit(db, ticket, run)
