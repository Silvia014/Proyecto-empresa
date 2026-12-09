import asyncio
import json
from datetime import datetime
from time import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from sqlmodel import Session, SQLModel, create_engine

from data.pipelines.rfp_intake.storage import utc


def test_registration_stream_auth_wire_format_and_replay(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'unused.db'}")
    from services.api.app import rfp_routes as routes

    engine = create_engine(f"sqlite:///{tmp_path / 'rfp.db'}")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(routes, "engine", engine)
    monkeypatch.setattr(routes, "stored_path", lambda ticket_id: tmp_path / f"{ticket_id}.pdf")

    def get_db():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = get_db
    client = TestClient(app)
    assert client.get("/api/rfp-intake/events").status_code == 401

    app.dependency_overrides[routes.get_current_inventory_user] = lambda: {
        "id": "test", "role": "unprivileged",
    }
    token = jwt.encode({"exp": int(time()) + 600}, "test-key", algorithm="HS256")
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/rfp-intake/events", headers=headers).status_code == 403
    app.dependency_overrides[routes.get_current_inventory_user] = lambda: {
        "id": "test", "role": "superadmin",
    }
    monkeypatch.setattr(routes, "publish", lambda *_: None)

    async def read_frames(cursor, count):
        messages = []
        disconnected = asyncio.Event()
        request_headers = [(b"authorization", headers["Authorization"].encode())]
        if cursor is not None:
            request_headers.append((b"last-event-id", cursor.encode()))

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)
            if sum(item["type"] == "http.response.body" for item in messages) == count:
                disconnected.set()
                await asyncio.sleep(0)

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "GET", "scheme": "http",
            "path": "/api/rfp-intake/events", "query_string": b"", "headers": request_headers,
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=3)
        response_headers = dict(messages[0]["headers"])
        assert messages[0]["status"] == 200
        assert response_headers[b"content-type"].startswith(b"text/event-stream")
        assert response_headers[b"x-accel-buffering"] == b"no"
        return [message["body"].decode() for message in messages[1:]]

    (ready,) = asyncio.run(read_frames(None, 1))
    first_cursor = ready.splitlines()[0].removeprefix("id: ")
    assert "event: rfp_stream_ready\n" in ready

    def upload():
        response = client.post(
            "/api/rfp-intake/tickets",
            files={"file": ("request.pdf", b"%PDF-1.7\n", "application/pdf")},
            headers=headers,
        )
        assert response.status_code == 202
        return response.json()

    first_ticket = upload()
    _, first_event = asyncio.run(read_frames(first_cursor, 2))
    event_id, name, data = first_event.splitlines()[:3]
    assert name == "event: rfp_ticket_created"
    assert first_event.endswith("\n\n")
    payload = json.loads(data.removeprefix("data: "))
    assert payload["ticket_id"] == first_ticket["ticket_id"]
    assert payload["status"] == "analyzing"
    assert utc(datetime.fromisoformat(payload["created_at"])) == utc(datetime.fromisoformat(first_ticket["created_at"]))

    missed_ticket = upload()
    _, replay = asyncio.run(read_frames(event_id.removeprefix("id: "), 2))
    assert missed_ticket["ticket_id"] in replay
    assert first_ticket["ticket_id"] not in replay
