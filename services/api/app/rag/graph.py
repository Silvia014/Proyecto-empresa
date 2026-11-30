"""LangGraph flow for the Brasaland knowledge and live incident assistant."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any, TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from data.pipelines.rag import (
    classify_agent_question,
    generate_answer,
    generate_answer_with_live_sources,
    retrieve,
)
from .guardrails import isolate_documents, isolate_tools, record
from .memory_generation import response_with_memory, validate_candidate
from .tools import (
    IncidentLookupInput,
    IncidentLookupResult,
    InventoryLookupInput,
    InventoryLookupResult,
    INCIDENTS_RESULT_LIMIT,
    InventoryStockRecord,
    IncidentRecord,
)

logger = logging.getLogger(__name__)


class AgentState(TypedDict, total=False):
    question: str
    route: str
    incident_query: dict[str, Any]
    inventory_query: dict[str, Any]
    actor_role: str
    memory: dict
    memory_candidate: dict | None
    memory_language: str
    context: list[dict[str, Any]]
    incident_result: dict[str, Any]
    inventory_result: dict[str, Any]
    answer: str
    error: str
    trace: list[dict[str, Any]]


def _append_trace(state: AgentState, entry: dict[str, Any]) -> list[dict[str, Any]]:
    return [*state.get("trace", []), entry]


def validate_question(state: AgentState) -> AgentState:
    question = state.get("question", "").strip()
    if not question:
        return {
            "error": "Escribe una pregunta para consultar la base de conocimiento.",
            "trace": [{"node": "validate_question", "status": "invalid"}],
        }
    return {
        "question": question,
        "trace": [{"node": "validate_question", "status": "valid"}],
    }


def classify_request(state: AgentState) -> AgentState:
    """Ask the configured model which existing source(s) can answer the question."""
    try:
        raw_decision = classify_agent_question(state["question"])
        route = raw_decision["route"]
        if route == "both":
            tool = raw_decision.get("tool")
            if tool not in {"incident", "inventory"}:
                raise ValueError("The router did not select a live tool for a combined query.")
            route = f"both_{tool}"
        incident_query = IncidentLookupInput(
            ticket_id=raw_decision.get("ticket_id"),
            status=raw_decision.get("status"),
            origin=raw_decision.get("origin"),
            category=raw_decision.get("category"),
            branch=raw_decision.get("branch"),
        ).model_dump(exclude_none=True)
        product_name = raw_decision.get("product_name")
        location_id = raw_decision.get("location_id")
        inventory_query = InventoryLookupInput(
            product_name=product_name.strip() if isinstance(product_name, str) and product_name.strip() else None,
            location_id=location_id.strip() if isinstance(location_id, str) and location_id.strip() else None,
        ).model_dump(exclude_none=True)
        trace_entry = {
            "node": "classify_request",
            "status": "completed",
            "route": route,
            "sources": ["knowledge_base", "incident_service"]
            if route == "both_incident"
            else ["knowledge_base", "inventory_service"]
            if route == "both_inventory"
            else ["incident_service"]
            if route == "incident"
            else ["inventory_service"]
            if route == "inventory"
            else ["knowledge_base"],
        }
        return {
            "route": route,
            "incident_query": incident_query,
            "inventory_query": inventory_query,
            "trace": _append_trace(state, trace_entry),
        }
    except Exception:
        # Retrieval is the safe fallback: its answer generator refuses to invent
        # facts when no policy/document context supports an answer.
        logger.exception("Agent source classification failed")
        return {
            "route": "rag",
            "incident_query": {},
            "inventory_query": {},
            "trace": _append_trace(
                state,
                {
                    "node": "classify_request",
                    "status": "fallback",
                    "route": "rag",
                    "reason": "classification_unavailable",
                },
            ),
        }


def retrieve_context(state: AgentState) -> AgentState:
    context = retrieve(state["question"])
    if state.get("memory", {}).get("guarded"):
        context = isolate_documents(context)
    trace_entry = {
        "node": "retrieve_context",
        "status": "completed",
        "chunks_found": len(context),
        "sources": sorted(
            {str(chunk.get("source_document", "unknown")) for chunk in context}
        ),
    }
    return {
        "context": context,
        "trace": _append_trace(state, trace_entry),
    }


def _invoke_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
    """Call the remote MCP server through langchain-mcp-adapters (never the API directly)."""
    async def invoke() -> Any:
        from langchain_mcp_adapters.client import MultiServerMCPClient

        url = os.getenv("MCP_SERVER_URL", "http://localhost:8300/mcp").strip()
        token = os.getenv("MCP_AGENT_ACCESS_TOKEN", "").strip()
        if not token:
            raise RuntimeError("MCP_AGENT_ACCESS_TOKEN is not configured for the agent MCP client.")
        client = MultiServerMCPClient({
            "brasaland": {
                "transport": "streamable_http",
                "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
                "timeout": 7.0,
            }
        }, handle_tool_errors=False)
        available = await client.get_tools(server_name="brasaland")
        selected = next((tool for tool in available if tool.name == tool_name), None)
        if selected is None:
            raise RuntimeError(f"MCP server did not advertise required tool {tool_name}.")
        message = await selected.ainvoke({
            "type": "tool_call", "name": tool_name, "id": str(uuid4()), "args": arguments,
        })
        structured = (message.artifact or {}).get("structured_content")
        if structured is not None:
            return structured.get("result", structured)
        blocks = message.content
        if isinstance(blocks, str):
            return json.loads(blocks)
        records = [json.loads(block["text"]) for block in blocks if block.get("type") == "text"]
        if tool_name == "get_incident":
            return records[0]
        return records[0] if len(records) == 1 and isinstance(records[0], list) else records

    return asyncio.run(asyncio.wait_for(invoke(), timeout=8))


def lookup_incidents(request: IncidentLookupInput) -> IncidentLookupResult:
    filters = request.model_dump(mode="json", exclude_none=True, exclude={"ticket_id"})
    if request.ticket_id is not None:
        rows = [_invoke_mcp_tool("get_incident", {"incident_id": request.ticket_id})]
    elif filters:
        rows = _invoke_mcp_tool("list_incidents", filters)
    else:
        return IncidentLookupResult(status="needs_filter")
    incidents = [IncidentRecord.model_validate(row) for row in rows[:INCIDENTS_RESULT_LIMIT]]
    return IncidentLookupResult(
        status="success" if incidents else "not_found",
        incidents=incidents,
        truncated=len(rows) > INCIDENTS_RESULT_LIMIT,
    )


def lookup_inventory(request: InventoryLookupInput, *, actor_role: str | None) -> InventoryLookupResult:
    from ..auth.supabase_dependencies import ROLE_PERMISSIONS

    if "inventory" not in ROLE_PERMISSIONS.get(actor_role or "", set()):
        return InventoryLookupResult(status="forbidden")
    if not request.product_name and not request.location_id:
        return InventoryLookupResult(status="needs_filter")
    rows = _invoke_mcp_tool("list_inventory_products", {
        "query": request.product_name, "location_id": request.location_id,
    })
    products = [InventoryStockRecord.model_validate(row) for row in rows[:20]]
    return InventoryLookupResult(
        status="success" if products else "not_found",
        products=products,
        truncated=len(rows) > 20,
    )


def lookup_incident(state: AgentState) -> AgentState:
    """Call the existing read-only incidents API through the OAuth-protected MCP server."""
    try:
        request = IncidentLookupInput.model_validate(state.get("incident_query", {}))
        memory = state.get("memory", {})
        if memory.get("guarded"):
            access = memory["access"]
            branch = memory.get("location") or request.branch
            if (request.branch and request.branch not in access) or (branch and branch not in access) or (not branch and not request.ticket_id):
                record("incident_scope", "security", "block")
                result = IncidentLookupResult(status="unavailable")
            elif not access:
                record("incident_scope", "security", "block")
                result = IncidentLookupResult(status="unavailable")
            else:
                result = lookup_incidents(request.model_copy(update={"branch": branch}))
                visible = [row for row in result.incidents if row.branch in access and (not branch or row.branch == branch)]
                if len(visible) != len(result.incidents):
                    record("incident_scope", "security", "drop")
                if result.status == "success":
                    result = result.model_copy(update={"incidents": visible, "status": "success" if visible else "not_found"})
        else:
            result = lookup_incidents(request)
    except Exception:
        logger.exception("Incident tool failed")
        result = IncidentLookupResult(status="unavailable")

    result_data = result.model_dump(mode="json")
    trace_entry = {
        "node": "lookup_incident",
        "status": result.status,
        "ticket_id": state.get("incident_query", {}).get("ticket_id"),
        "records_found": len(result.incidents),
    }
    return {
        "incident_result": result_data,
        "trace": _append_trace(state, trace_entry),
    }


def lookup_inventory_tool(state: AgentState) -> AgentState:
    """Read stock through MCP after checking the staff role."""
    try:
        request = InventoryLookupInput.model_validate(state.get("inventory_query", {}))
        memory = state.get("memory", {})
        if memory.get("guarded"):
            # Inventory may use different IDs from the incident catalogue.
            mapping = json.loads(os.getenv("AGENT_INVENTORY_LOCATION_MAP_JSON", "{}"))
            mapped = {mapping.get(branch, branch) for branch in memory["access"]}
            branch = memory.get("location")
            location = mapping.get(branch, branch) if branch else request.location_id
            if not location and len(mapped) == 1:
                location = next(iter(mapped))
            if not location or location not in mapped or (request.location_id and request.location_id not in {branch, location}):
                record("inventory_scope", "security", "block")
                result = InventoryLookupResult(status="forbidden")
            else:
                result = lookup_inventory(request.model_copy(update={"location_id": location}), actor_role=state.get("actor_role"))
                visible = [row for row in result.products if row.location_id == location]
                if len(visible) != len(result.products):
                    record("inventory_scope", "security", "drop")
                    result = result.model_copy(update={"products": visible, "status": "success" if visible else "not_found"})
        else:
            result = lookup_inventory(request, actor_role=state.get("actor_role"))
    except Exception:
        logger.exception("Inventory tool failed")
        result = InventoryLookupResult(status="unavailable")

    trace_entry = {
        "node": "lookup_inventory",
        "status": result.status,
        "records_found": len(result.products),
        "truncated": result.truncated,
    }
    return {
        "inventory_result": result.model_dump(mode="json"),
        "trace": _append_trace(state, trace_entry),
    }


def _generate_manager(state: AgentState, live: dict, node: str) -> AgentState:
    memory = state["memory"]
    safe_live = isolate_tools(live) if memory.get("guarded") else live
    response = response_with_memory(state["question"], state.get("context", []), safe_live, memory)
    candidate = (
        validate_candidate(response.memory_proposal, state["question"], memory, live)
        if response.memory_proposal and memory.get("proposals_enabled", True) else None
    )
    return {
        "answer": response.answer,
        "memory_candidate": ({
            "category": candidate.category, "scope_key": candidate.scope_key,
            "topic": candidate.topic, "fact": candidate.fact,
        } if candidate else None),
        "memory_language": response.language,
        "trace": _append_trace(state, {"node": node, "status": "completed", "memory_proposed": candidate is not None}),
    }


def generate_with_context(state: AgentState) -> AgentState:
    if "memory" in state:
        return _generate_manager(state, {}, "generate_with_context")
    answer = generate_answer(state["question"], state.get("context", []))
    return {
        "answer": answer,
        "trace": _append_trace(
            state,
            {"node": "generate_with_context", "status": "completed"},
        ),
    }


def answer_without_context(state: AgentState) -> AgentState:
    if "memory" in state:
        return _generate_manager(state, {}, "answer_without_context")
    answer = generate_answer(state["question"], [])
    return {
        "answer": answer,
        "trace": _append_trace(
            state,
            {"node": "answer_without_context", "status": "completed"},
        ),
    }


def generate_from_sources(state: AgentState) -> AgentState:
    live_results = {}
    if "incident_result" in state:
        live_results["incident_service"] = state["incident_result"]
    if "inventory_result" in state:
        live_results["inventory_service"] = state["inventory_result"]
    if "memory" in state:
        return _generate_manager(state, live_results, "generate_from_sources")
    answer = generate_answer_with_live_sources(
        state["question"],
        state.get("context", []),
        live_results,
    )
    return {
        "answer": answer,
        "trace": _append_trace(
            state,
            {"node": "generate_from_sources", "status": "completed"},
        ),
    }


def after_validation(state: AgentState) -> str:
    return "invalid" if state.get("error") else "valid"


def after_classification(state: AgentState) -> str:
    return state.get("route", "rag")


def after_retrieval(state: AgentState) -> str:
    if state.get("route") == "both_incident":
        return "incident"
    if state.get("route") == "both_inventory":
        return "inventory"
    return "has_context" if state.get("context") else "no_context"


def build_graph(checkpointer: SqliteSaver):
    builder = StateGraph(AgentState)
    builder.add_node("validate_question", validate_question)
    builder.add_node("classify_request", classify_request)
    builder.add_node("retrieve_context", retrieve_context)
    builder.add_node("lookup_incident", lookup_incident)
    builder.add_node("lookup_inventory", lookup_inventory_tool)
    builder.add_node("generate_with_context", generate_with_context)
    builder.add_node("answer_without_context", answer_without_context)
    builder.add_node("generate_from_sources", generate_from_sources)

    builder.add_edge(START, "validate_question")
    builder.add_conditional_edges(
        "validate_question",
        after_validation,
        {"valid": "classify_request", "invalid": END},
    )
    builder.add_conditional_edges(
        "classify_request",
        after_classification,
        {
            "rag": "retrieve_context",
            "incident": "lookup_incident",
            "inventory": "lookup_inventory",
            "both_incident": "retrieve_context",
            "both_inventory": "retrieve_context",
        },
    )
    builder.add_conditional_edges(
        "retrieve_context",
        after_retrieval,
        {
            "has_context": "generate_with_context",
            "no_context": "answer_without_context",
            "incident": "lookup_incident",
            "inventory": "lookup_inventory",
        },
    )
    builder.add_edge("lookup_incident", "generate_from_sources")
    builder.add_edge("lookup_inventory", "generate_from_sources")
    builder.add_edge("generate_with_context", END)
    builder.add_edge("answer_without_context", END)
    builder.add_edge("generate_from_sources", END)

    # Compilation validates graph structure before any request is executed.
    return builder.compile(checkpointer=checkpointer)


PROJECT_ROOT = Path(__file__).resolve().parents[4]
checkpoint_path = Path(
    os.getenv(
        "RAG_CHECKPOINT_DB",
        str(PROJECT_ROOT / "data/eval/rag-checkpoints.sqlite"),
    )
)
if not checkpoint_path.is_absolute():
    checkpoint_path = PROJECT_ROOT / checkpoint_path
checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
_checkpoint_connection = sqlite3.connect(str(checkpoint_path), check_same_thread=False)
checkpointer = SqliteSaver(_checkpoint_connection)

# Compile at import time so structural errors surface before serving requests.
graph = build_graph(checkpointer)


def get_run_trace(run_id: str) -> list[dict[str, Any]]:
    config = {"configurable": {"thread_id": run_id}}
    snapshots = list(graph.get_state_history(config))
    events = []
    for snapshot in reversed(snapshots):
        state_trace = snapshot.values.get("trace", [])
        if not state_trace:
            continue
        event = state_trace[-1]
        events.append(
            {
                "step": snapshot.metadata.get("step"),
                "node": event.get("node"),
                "status": event.get("status"),
                "details": event,
                "next": list(snapshot.next),
            }
        )
    return events


def run_agent(question: str, *, actor: dict[str, Any] | None = None, memory: dict | None = None) -> dict[str, Any]:
    run_id = str(uuid4())
    config = {"configurable": {"thread_id": run_id}}
    initial_state: AgentState = {"question": question, "trace": []}
    if actor and isinstance(actor.get("role"), str):
        initial_state["actor_role"] = actor["role"]
    if memory is not None:
        initial_state["memory"] = memory
    try:
        result = graph.invoke(initial_state, config=config)
        trace = get_run_trace(run_id)
    except Exception:
        logger.exception("Agent graph execution failed run_id=%s", run_id)
        return {
            "run_id": run_id,
            "status": "failure",
            "answer": None,
            "error": "The knowledge agent could not complete the request.",
            "trace": get_run_trace(run_id),
        }

    if result.get("error"):
        return {
            "run_id": run_id,
            "status": "invalid",
            "answer": None,
            "error": result["error"],
            "trace": trace,
        }
    return {
        "run_id": run_id,
        "status": "success",
        "answer": result.get("answer"),
        "memory_candidate": result.get("memory_candidate"),
        "memory_language": result.get("memory_language"),
        "error": None,
        "trace": trace,
    }
