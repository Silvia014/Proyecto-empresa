"""Single-process chat pub/sub with durable session snapshots."""

import asyncio
import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

from ..auth.supabase_dependencies import get_current_inventory_user, require_permission
from .agent_routes import AgentQuestion, ask_agent
from .chat_stream import StreamTransport, transport
from .memory_generation import memory_access

router = APIRouter(prefix="/agent")
logger = logging.getLogger(__name__)
staff = require_permission("knowledge")
channels = {}
MAX_MESSAGES = 100


def authenticate(credentials):
    return staff(get_current_inventory_user(credentials))


def storage(session_id, snapshot=None):
    path = Path(os.getenv("CHAT_SESSION_DB", ".local/manager-chat.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS chat_sessions (id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)")
        if snapshot is not None:
            db.execute("INSERT INTO chat_sessions VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET snapshot=excluded.snapshot",
                       (session_id, json.dumps(snapshot, ensure_ascii=False)))
            return snapshot
        row = db.execute("SELECT snapshot FROM chat_sessions WHERE id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None


class ChatChannel:
    def __init__(self, state):
        self.state = state
        self.subscribers = set()
        self.generation = None

    def publish(self, event, **data):
        packet = {"event": event, "data": {"session_id": self.state["session_id"], **data}}
        for queue in tuple(self.subscribers):
            if queue.full():
                self.subscribers.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait(packet)

    def save(self):
        storage(self.state["session_id"], self.state)

    def submit(self, text, actor, proposal_id=None):
        if len(self.state["messages"]) >= MAX_MESSAGES:
            raise ValueError("This conversation is full. Start a new chat.")
        history = [{"role": row["role"], "text": row["text"][:1500]} for row in self.state["messages"][-10:]]
        user = {"message_id": str(uuid4()), "role": "user", "text": text, "status": "completed"}
        message = {"message_id": str(uuid4()), "role": "assistant", "text": "", "status": "streaming"}
        self.state["messages"].extend([user, message])
        self.state["status"] = "active"
        self.save()
        self.publish("user_message", **user)
        self.publish("generation_started", **message)

        def emit(token):
            if message["status"] != "streaming":
                return
            message["text"] += token
            self.state["sequence"] += 1
            self.publish("token_chunk", message_id=message["message_id"], token=token, sequence=self.state["sequence"])

        channel = StreamTransport(emit, history)
        request = AgentQuestion(question=text, conversation_id=self.state["session_id"],
                                location_id=self.state["location_id"], memory_proposal_id=proposal_id)

        def run():
            marker = transport.set(channel)
            try:
                return ask_agent(request, current_user=actor)
            finally:
                transport.reset(marker)

        async def generate():
            try:
                result = await asyncio.wait_for(asyncio.to_thread(run), timeout=90)
                if isinstance(result, JSONResponse) or result.status != "success":
                    raise RuntimeError("Manager agent could not complete its response.")
                message.update(text=result.answer or "", status="completed", memory_proposal=result.memory_proposal,
                               memory_decision=result.memory_decision)
                self.save()
                self.publish("generation_completed", **message)
            except asyncio.CancelledError:
                raise
            except Exception:
                channel.cancel()
                logger.exception("Manager chat generation failed")
                message.update(text="", status="failed")
                self.save()
                self.publish("generation_failed", **message)
            finally:
                if self.generation and self.generation[0] is message:
                    self.generation = None
                    if not self.subscribers:
                        channels.pop(self.state["session_id"], None)

        self.generation = (message, channel, asyncio.create_task(generate()))

    def interrupt(self):
        if not self.generation:
            return False
        message, channel, task = self.generation
        channel.cancel()
        task.cancel()
        self.generation = None
        message["status"] = "interrupted"
        self.state["status"] = "interrupted"
        self.save()
        self.publish("generation_interrupted", **message)
        return True


@router.websocket("/chat/{session_id}")
async def manager_chat(socket: WebSocket, session_id: UUID):
    origin = socket.headers.get("origin")
    allowed = {value.strip() for value in os.getenv("CHAT_ALLOWED_ORIGINS", "").split(",") if value.strip()}
    if origin and allowed and origin not in allowed:
        await socket.close(code=1008)
        return
    await socket.accept()
    queue = asyncio.Queue(maxsize=256)
    channel = None
    sender = None
    try:
        auth = await asyncio.wait_for(socket.receive_json(), timeout=8)
        token = auth.get("token") if isinstance(auth, dict) and auth.get("event") == "authenticate" else None
        if not isinstance(token, str) or not token or len(token) > 8192:
            await socket.close(code=1008)
            return
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        actor = await asyncio.to_thread(authenticate, credentials)
        key = str(session_id)
        location = auth.get("location_id")
        access = memory_access(actor)
        if location is not None and (not isinstance(location, str) or location not in access):
            await socket.close(code=1008)
            return
        channel = channels.get(key)
        state = channel.state if channel else storage(key)
        if state and (state["user_id"] != str(actor["id"]) or (state["location_id"] and state["location_id"] not in access)):
            channel = None
            await socket.close(code=1008)
            return
        if not channel:
            state = state or {"session_id": key, "agent_id": "manager_support", "user_id": str(actor["id"]),
                              "location_id": location or (next(iter(access)) if len(access) == 1 else None),
                              "status": "active", "created_at": datetime.now(timezone.utc).isoformat(),
                              "sequence": 0, "messages": []}
            for row in state["messages"]:
                if row["status"] == "streaming":
                    row["status"] = state["status"] = "interrupted"
            channel = channels[key] = ChatChannel(state)
            channel.save()
        channel.subscribers.add(queue)
        queue.put_nowait({"event": "session_snapshot", "data": json.loads(json.dumps(channel.state))})

        async def send():
            while (packet := await queue.get()) is not None:
                await socket.send_json(packet)
            await socket.close(code=1013)

        sender = asyncio.create_task(send())
        while True:
            frame = await socket.receive_json()
            event = frame.get("event") if isinstance(frame, dict) else None
            data = frame.get("data") if isinstance(frame, dict) else None
            try:
                if not isinstance(data, dict) or data.get("session_id") != key:
                    raise ValueError("The message does not match this chat session.")
                if event == "interrupt_requested":
                    value = data.get("new_input", "")
                elif event == "user_message":
                    value = data.get("text")
                    if channel.generation:
                        raise ValueError("Interrupt the current response before sending another question.")
                else:
                    raise ValueError("Unknown chat event.")
                if not isinstance(value, str) or len(value) > 2000 or (event == "user_message" and not value.strip()):
                    raise ValueError("Enter a question of 1–2,000 characters.")
                proposal = UUID(data["memory_proposal_id"]) if isinstance(data.get("memory_proposal_id"), str) else None
                if event == "interrupt_requested":
                    if not channel.interrupt() and not value.strip():
                        raise ValueError("There is no response to interrupt.")
                if value.strip():
                    channel.submit(value.strip(), actor, proposal)
            except ValueError as exc:
                if not queue.full():
                    queue.put_nowait({"event": "chat_error", "data": {"session_id": key, "message": str(exc)}})
    except (HTTPException, ValueError, asyncio.TimeoutError):
        await socket.close(code=1008)
    except WebSocketDisconnect:
        pass
    finally:
        if channel:
            channel.subscribers.discard(queue)
            if not channel.subscribers:
                channel.save()
                if not channel.generation:
                    channels.pop(str(session_id), None)
        if sender:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
