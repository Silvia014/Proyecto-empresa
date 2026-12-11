import asyncio
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from services.api.app.rag import chat_routes, chat_stream


def test_manager_socket_interrupt_fanout_and_reconnect(monkeypatch, tmp_path):
    monkeypatch.setenv("CHAT_SESSION_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.delenv("CHAT_ALLOWED_ORIGINS", raising=False)
    closed = []
    histories = []

    class Response:
        def __init__(self, text, delay):
            self.text = text
            self.delay = delay

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            closed.append(self.text)

        async def __aiter__(self):
            def chunk(value):
                return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=value))])
            yield chunk('{"answer":"' + self.text)
            await asyncio.sleep(self.delay)
            yield chunk(' finished","language":"en","memory_proposal":null}')

    class Client:
        def __init__(self, **options):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **options):
            assert options["stream"]
            return Response(options["model"], 30 if options["model"] == "First answer" else 0)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

    def authenticate(credentials):
        if credentials.credentials != "test":
            raise HTTPException(401)
        return {"id": "manager", "role": "admin"}

    def ask(request, current_user):
        import json

        channel = chat_stream.transport.get()
        histories.append(channel.history)
        answer = channel.complete(SimpleNamespace(api_key="test", base_url="https://unused.invalid"),
                                  {"model": "First answer" if request.question == "First" else "Miami answer"})
        return SimpleNamespace(status="success", answer=json.loads(answer)["answer"], memory_proposal=None, memory_decision=None)

    monkeypatch.setattr(chat_stream, "AsyncOpenAI", Client)
    monkeypatch.setattr(chat_routes, "authenticate", authenticate)
    monkeypatch.setattr(chat_routes, "ask_agent", ask)
    app = FastAPI()
    app.include_router(chat_routes.router)
    session_id = str(uuid4())
    path = f"/agent/chat/{session_id}"

    def open_session(ws):
        ws.send_json({"event": "authenticate", "token": "test"})
        return ws.receive_json()

    def send(ws, event, **data):
        ws.send_json({"event": event, "data": {"session_id": session_id, **data}})

    with TestClient(app) as client:
        with client.websocket_connect(path) as bad:
            bad.send_json({"event": "authenticate", "token": "invalid"})
            try:
                bad.receive_json()
                raise AssertionError("Invalid token received a chat event.")
            except WebSocketDisconnect as exc:
                assert exc.code == 1008
        with client.websocket_connect(path) as ws, client.websocket_connect(path) as observer:
            assert open_session(ws)["event"] == "session_snapshot"
            assert open_session(observer)["event"] == "session_snapshot"
            send(ws, "user_message", text="First")
            for event in ("user_message", "generation_started", "token_chunk"):
                packet = ws.receive_json()
                assert packet["event"] == event and observer.receive_json() == packet
            original = packet["data"]["message_id"]
            send(ws, "interrupt_requested", new_input="Miami, please")
            interrupted = ws.receive_json()
            assert interrupted["event"] == "generation_interrupted"
            assert interrupted["data"]["message_id"] == original
            assert interrupted["data"]["text"] == "First answer"
            assert interrupted["data"]["status"] == "interrupted"
            assert ws.receive_json()["event"] == "user_message"
            redirected = ws.receive_json()
            assert redirected["event"] == "generation_started"
            replacement = redirected["data"]["message_id"]
            assert replacement != original
            while (packet := ws.receive_json())["event"] == "token_chunk":
                assert packet["data"]["message_id"] == replacement
            assert packet["event"] == "generation_completed"
            assert packet["data"]["text"] == "Miami answer finished"
        with client.websocket_connect(path) as ws:
            snapshot = open_session(ws)
            assert snapshot["data"]["agent_id"] == "manager_support"
            assert [row["status"] for row in snapshot["data"]["messages"]] == ["completed", "interrupted", "completed", "completed"]
    assert "First answer" in closed
    assert histories[1][-1] == {"role": "assistant", "text": "First answer"}
