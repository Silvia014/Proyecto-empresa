import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

DEFAULT_DB = Path(__file__).resolve().parents[4] / ".local" / "agent-memory.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_proposals (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    proposed_to TEXT NOT NULL,
    source_turn_id TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN (
        'operational_correction', 'resolved_escalation', 'communication_preference'
    )),
    scope_key TEXT NOT NULL,
    topic TEXT NOT NULL,
    proposed_fact TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'pending' CHECK (decision IN (
        'pending', 'approved', 'rejected', 'edited', 'discarded'
    )),
    decided_by TEXT,
    decided_at TEXT,
    approved_fact TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS one_pending_proposal_per_conversation
ON memory_proposals (conversation_id, proposed_to)
WHERE decision = 'pending';

CREATE TABLE IF NOT EXISTS agent_memories (
    scope_key TEXT NOT NULL,
    category TEXT NOT NULL,
    topic TEXT NOT NULL,
    fact TEXT NOT NULL,
    proposal_id TEXT NOT NULL REFERENCES memory_proposals(id),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (scope_key, category, topic)
);
"""


def init_memory_store(db_path: Path | None = None) -> None:
    path = db_path or Path(os.environ.get("AGENT_MEMORY_DB", str(DEFAULT_DB)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA)
        connection.commit()


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or Path(os.environ.get("AGENT_MEMORY_DB", str(DEFAULT_DB)))
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def create_proposal(
    *,
    conversation_id: str,
    proposed_to: str,
    source_turn_id: str,
    category: str,
    scope_key: str,
    topic: str,
    validated_fact: str,
    db_path: Path | None = None,
) -> str:
    """Register a proposal that has passed the Brasaland memory policy."""
    fact = validated_fact.strip()
    if not fact:
        raise ValueError("La propuesta no puede estar vacía.")

    proposal_id = str(uuid4())
    with closing(_connect(db_path)) as db, db:
        db.execute(
            """
            INSERT INTO memory_proposals (
                id, conversation_id, proposed_to, source_turn_id,
                category, scope_key, topic, proposed_fact
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                proposal_id, conversation_id, proposed_to, source_turn_id,
                category, scope_key, topic, fact,
            ),
        )
    return proposal_id


def resolve_proposal(
    *,
    proposal_id: str,
    conversation_id: str,
    actor_id: str,
    decision: str,
    validated_edit: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Record the decision and consolidate approved memory atomically."""
    if decision not in {"approved", "rejected", "edited", "discarded"}:
        raise ValueError("Decisión de memoria inválida.")
    if decision == "edited" and not (validated_edit or "").strip():
        raise ValueError("La edición necesita un texto validado.")

    with closing(_connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        proposal = db.execute(
            """
            SELECT category, scope_key, topic, proposed_fact
            FROM memory_proposals
            WHERE id = ? AND conversation_id = ?
              AND proposed_to = ? AND decision = 'pending'
            """,
            (proposal_id, conversation_id, actor_id),
        ).fetchone()
        if proposal is None:
            raise LookupError("No hay una propuesta pendiente para este usuario.")

        approved_fact = None
        if decision == "approved":
            approved_fact = proposal["proposed_fact"]
        elif decision == "edited" and validated_edit is not None:
            approved_fact = validated_edit.strip()

        db.execute(
            """
            UPDATE memory_proposals
            SET decision = ?, decided_by = ?, decided_at = CURRENT_TIMESTAMP,
                approved_fact = ?
            WHERE id = ?
            """,
            (decision, actor_id, approved_fact, proposal_id),
        )

        if approved_fact is not None:
            db.execute(
                """
                INSERT INTO agent_memories (
                    scope_key, category, topic, fact, proposal_id
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(scope_key, category, topic) DO UPDATE SET
                    fact = excluded.fact,
                    proposal_id = excluded.proposal_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    proposal["scope_key"], proposal["category"],
                    proposal["topic"], approved_fact, proposal_id,
                ),
            )

            db.execute(
                """
                DELETE FROM agent_memories
                WHERE scope_key = ? AND rowid NOT IN (
                    SELECT rowid FROM agent_memories WHERE scope_key = ?
                    ORDER BY updated_at DESC, rowid DESC LIMIT 100
                )
                """,
                (proposal["scope_key"], proposal["scope_key"]),
            )


def maintain_memory_store(db_path: Path | None = None) -> None:
    """Expire reusable memories and close stale unanswered proposals."""
    with closing(_connect(db_path)) as db, db:
        db.execute("DELETE FROM agent_memories WHERE updated_at < datetime('now', '-90 days')")
        db.execute(
            """
            UPDATE memory_proposals SET decision = 'discarded', decided_at = CURRENT_TIMESTAMP
            WHERE decision = 'pending' AND created_at < datetime('now', '-1 day')
            """
        )
        db.execute(
            """
            DELETE FROM memory_proposals
            WHERE decided_at < datetime('now', '-365 days')
              AND NOT EXISTS (SELECT 1 FROM agent_memories WHERE proposal_id = memory_proposals.id)
            """
        )


def get_pending_proposal(
    *,
    conversation_id: str,
    actor_id: str,
    db_path: Path | None = None,
) -> dict[str, str] | None:
    """Find the pending proposal for this user in this conversation."""
    with closing(_connect(db_path)) as db:
        row = db.execute(
            """
            SELECT id, category, scope_key, topic, proposed_fact
            FROM memory_proposals
            WHERE conversation_id = ?
              AND proposed_to = ?
              AND decision = 'pending'
            """,
            (conversation_id, actor_id),
        ).fetchone()

    return dict(row) if row is not None else None


def read_memories(
    *,
    actor_id: str,
    location_id: str | None = None,
    authorized_location_ids: frozenset[str] = frozenset(),
    db_path: Path | None = None,
) -> list[dict[str, str]]:
    """Read recent approved memories for this manager and restaurant."""
    if location_id is not None and location_id not in authorized_location_ids:
        raise PermissionError("El usuario no tiene acceso a este restaurante.")

    scopes = [f"manager:{actor_id}"]
    if location_id is not None:
        scopes.append(f"location:{location_id}")

    placeholders = ", ".join("?" for _ in scopes)
    with closing(_connect(db_path)) as db:
        rows = db.execute(
            f"""
            SELECT scope_key, category, topic, fact, updated_at
            FROM agent_memories
            WHERE scope_key IN ({placeholders})
              AND updated_at >= datetime('now', '-90 days')
            ORDER BY updated_at DESC, topic
            LIMIT 12
            """,
            scopes,
        ).fetchall()

    return [dict(row) for row in rows]
