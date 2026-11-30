import re
from dataclasses import dataclass
from typing import Literal
from collections.abc import Callable
from pathlib import Path

from .memory_store import get_pending_proposal, resolve_proposal

Decision = Literal["approved", "rejected", "edited", "discarded"]


@dataclass(frozen=True)
class MemoryDecision:
    decision: Decision
    edited_text: str | None = None
    follow_up: str | None = None


def classify_memory_reply(message: str) -> MemoryDecision:
    """Classify a reply to a pending proposal without saving anything."""
    text = message.strip()

    # The first line is the decision. Extra lines continue the conversation.
    first_line, _, rest = text.partition("\n")
    command = first_line.strip().rstrip(".!").strip().casefold()
    follow_up = rest.strip() or None

    if command in {"sí", "si", "yes", "aprobar", "approve", "guárdalo", "save it"}:
        return MemoryDecision("approved", follow_up=follow_up)

    if command in {"no", "rechazar", "reject", "no lo guardes", "don't save it"}:
        return MemoryDecision("rejected", follow_up=follow_up)

    edit = re.fullmatch(r"(?:editar|edit):\s*(.+)", first_line.strip(), re.IGNORECASE)
    if edit:
        return MemoryDecision(
            "edited",
            edited_text=edit.group(1).strip(),
            follow_up=follow_up,
        )

    return MemoryDecision("discarded", follow_up=text or None)


def handle_pending_memory(
    *,
    message: str,
    conversation_id: str,
    actor_id: str,
    validate_edit: Callable[[dict[str, str], str], str | None],
    db_path: Path | None = None,
    expected_proposal_id: str | None = None,
    allowed_scopes: set[str] | None = None,
) -> tuple[str | None, str | None]:
    """Return (decision, remaining question) after handling pending memory."""
    pending = get_pending_proposal(
        conversation_id=conversation_id,
        actor_id=actor_id,
        db_path=db_path,
    )
    if expected_proposal_id and (pending is None or pending["id"] != expected_proposal_id):
        raise LookupError("This memory proposal has already been closed. Ask your question again.")
    if pending is None:
        return None, message

    reply = classify_memory_reply(message)
    decision = reply.decision
    validated_edit = None

    if decision == "edited":
        validated_edit = validate_edit(pending, reply.edited_text or "")
        if not validated_edit:
            decision = "discarded"

    if allowed_scopes is not None and pending["scope_key"] not in allowed_scopes:
        decision, validated_edit = "discarded", None

    resolve_proposal(
        proposal_id=pending["id"],
        conversation_id=conversation_id,
        actor_id=actor_id,
        decision=decision,
        validated_edit=validated_edit,
        db_path=db_path,
    )
    return decision, reply.follow_up
