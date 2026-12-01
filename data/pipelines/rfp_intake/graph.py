"""Dedicated RFP graph. Workers receive only their work orders."""

import operator
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from .analysis import (
    DEPARTMENTS, analyse_department, classify, extracts, metadata_for,
    orchestrate, pdf_to_markdown, readability, synthesize,
)


class IntakeState(TypedDict, total=False):
    ticket_id: str
    path: Path
    markdown: str
    classification: dict
    metadata: dict
    tasks: dict
    unresolved: list[dict]
    sections: Annotated[list[dict], operator.add]
    handoff: dict


class WorkOrder(TypedDict):
    department: str
    metadata: dict
    extracts: list[dict]


def convert_node(state: IntakeState):
    return {"markdown": pdf_to_markdown(state["path"])}


def classify_node(state: IntakeState):
    return {"classification": classify(state["markdown"])}


def orchestrate_node(state: IntakeState):
    markdown = state["markdown"]
    rows = extracts(markdown)
    metadata = metadata_for(rows, state["classification"]["service_type"], readability(markdown))
    metadata, tasks, unresolved = orchestrate(rows, metadata)
    return {"metadata": metadata, "tasks": tasks, "unresolved": unresolved}


def fan_out(state: IntakeState):
    return [Send("department_worker", {"department": department, "metadata": state["metadata"], "extracts": rows})
            for department, rows in state["tasks"].items()]


def worker_node(order: WorkOrder):
    return {"sections": [analyse_department(order["department"], order["metadata"], order["extracts"])]}


def synthesis_node(state: IntakeState):
    sections = sorted(state["sections"], key=lambda section: list(DEPARTMENTS).index(section["department_id"]))
    return {"handoff": synthesize(state["ticket_id"], state["metadata"], sections, state["unresolved"])}


builder = StateGraph(IntakeState)
builder.add_node("pdf_to_markdown", convert_node)
builder.add_node("classifier", classify_node)
builder.add_node("orchestrator", orchestrate_node)
builder.add_node("department_worker", worker_node)
builder.add_node("synthesizer", synthesis_node)
builder.add_edge(START, "pdf_to_markdown")
builder.add_edge("pdf_to_markdown", "classifier")
builder.add_conditional_edges("classifier", lambda state: "valid" if state["classification"]["valid"] else "invalid",
                              {"valid": "orchestrator", "invalid": END})
builder.add_conditional_edges("orchestrator", fan_out, ["department_worker"])
builder.add_edge("department_worker", "synthesizer")
builder.add_edge("synthesizer", END)
graph = builder.compile()


def run_intake(ticket_id: str, path: Path) -> dict:
    result = graph.invoke({"ticket_id": ticket_id, "path": path}, config={"max_concurrency": 4})
    if not result["classification"]["valid"]:
        return {"classification": result["classification"]}
    return {"classification": result["classification"], "metadata": result["metadata"],
            "sections": result["handoff"]["workstreams"], "handoff": result["handoff"]}
