import logging
import re
import sqlite3
from uuid import UUID, uuid4
from fastapi.responses import JSONResponse
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .guardrails import inspect_input, language_of, output_allowed, record, safe_reply, summary
from .graph import get_run_trace, run_agent
from .memory_decision import handle_pending_memory
from .memory_generation import memory_access, proposal_prompt
from .memory_policy import ValidatedMemory, validate_memory_edit
from .memory_store import (
    create_proposal, init_memory_store, maintain_memory_store, read_memories,
)
from ..auth.supabase_dependencies import require_permission

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["Knowledge agent"])


class AgentQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: UUID | None = None
    memory_proposal_id: UUID | None = None
    location_id: str | None = Field(default=None, max_length=80)


class AgentResult(BaseModel):
    run_id: str
    answer: str | None = None
    error: str | None = None
    trace: list[dict] = Field(default_factory=list)
    status: str
    memory_decision: str | None = None
    memory_proposal: dict[str, str] | None = None


@router.post("/query", response_model=AgentResult)
def ask_agent(
    request: AgentQuestion,
    current_user=Depends(require_permission("knowledge")),
) -> AgentResult:
    initial_gate = inspect_input(request.question, before_confirmation=True)
    if initial_gate.answer:
        return AgentResult(run_id=str(uuid4()), status="success", answer=initial_gate.answer)

    try:
        question: str | None = request.question
        decision = None
        memory = None
        conversation_id = str(request.conversation_id) if request.conversation_id else None
        actor_id = str(current_user["id"])
        if request.memory_proposal_id and not conversation_id:
            raise HTTPException(status_code=400, detail="A conversation ID is required to resolve a proposal.")
        access = memory_access(current_user)
        location = request.location_id
        if location and location not in access:
            record("location_scope", "security", "block")
            raise HTTPException(status_code=403, detail="You do not have access to this restaurant.")
        if conversation_id:
            init_memory_store()
            maintain_memory_store()
            decision, question = handle_pending_memory(
                message=request.question,
                conversation_id=conversation_id,
                actor_id=actor_id,
                expected_proposal_id=str(request.memory_proposal_id) if request.memory_proposal_id else None,
                allowed_scopes={f"manager:{actor_id}", *(f"location:{key}" for key in access)},
                validate_edit=validate_memory_edit,
            )
            if decision is not None and not question:
                return AgentResult(run_id=str(uuid4()), status="success", memory_decision=decision)

        gate = inspect_input(question or "")
        if gate.answer:
            return AgentResult(run_id=str(uuid4()), status="success", answer=gate.answer, memory_decision=decision)

        if not location:
            text = (question or "").casefold().replace("_", " ").replace("-", " ")
            mentions = [key for key in access if re.search(
                rf"(?<!\w){re.escape(key.casefold().replace('_', ' ').replace('-', ' '))}(?!\w)", text,
            )]
            location = mentions[0] if len(mentions) == 1 else None
        facts = read_memories(actor_id=actor_id, location_id=location, authorized_location_ids=frozenset(access)) if conversation_id else []
        memory = {
            "actor_id": actor_id, "access": access, "facts": facts, "location": location,
            "guarded": True, "proposals_enabled": bool(conversation_id),
        }
        result = run_agent(question or "", actor=current_user, memory=memory)
        result["memory_decision"] = decision
        candidate = result.pop("memory_candidate", None)
        language = result.pop("memory_language", None) or "en"
        if result["status"] == "success" and not output_allowed(result.get("answer")):
            result["answer"] = safe_reply("output", language_of(question or request.question))
            result["trace"] = []
            candidate = None
        duplicate = candidate and any(
            all(fact[key] == candidate[key] for key in ("scope_key", "category", "topic", "fact"))
            for fact in (memory or {}).get("facts", [])
        )
        if conversation_id and result["status"] == "success" and candidate and not duplicate:
            proposed = ValidatedMemory(**candidate)
            try:
                proposal_id = create_proposal(
                    conversation_id=conversation_id, proposed_to=actor_id, source_turn_id=result["run_id"],
                    category=proposed.category, scope_key=proposed.scope_key, topic=proposed.topic, validated_fact=proposed.fact,
                )
            except sqlite3.IntegrityError as exc:
                # A concurrent turn may have created the one pending proposal.
                if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise
            else:
                result["memory_proposal"] = {"id": proposal_id, "prompt": proposal_prompt(proposed, language), "language": language}
    except HTTPException:
        raise
    except LookupError as exc:
        raise HTTPException(status_code=409, detail="This memory proposal is no longer pending. Ask your question again.") from exc
    except Exception as exc:
        logger.exception("Agent graph execution failed")
        raise HTTPException(
            status_code=502,
            detail="The knowledge agent could not complete the request.",
        ) from exc

    if result["status"] == "invalid":
        return JSONResponse(status_code=400, content=result)

    if result["status"] == "failure":
        return JSONResponse(status_code=502, content=result)

    return AgentResult(**result)


@router.get("/guardrails/summary")
def read_guardrail_summary(current_user=Depends(require_permission("knowledge"))) -> dict:
    if current_user.get("role") not in {"admin", "superadmin"}:
        raise HTTPException(status_code=403, detail="Administrator access is required.")
    return {"scope": "current_process", "activations": summary()}


@router.get("/traces/{run_id}", dependencies=[Depends(require_permission("knowledge"))])
def read_agent_trace(run_id: str) -> dict:
    try:
        UUID(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid run_id.") from exc

    trace = get_run_trace(run_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Trace not found.")

    return {"run_id": run_id, "trace": trace}
