# Manager Support WebSocket

The ERP Knowledge Assistant opens `/agent/chat/{session_id}` on the existing FastAPI service when the streaming URL is configured. The first frame supplies the same Supabase access token already used by the backoffice. The server verifies the token and Knowledge permission before it returns any chat data. Session access is bound to the verified user ID and any assigned location. A connection can optionally supply an authorized `location_id` in the authentication frame. A manager with one assigned location uses that location automatically.

Set `NEXT_PUBLIC_MANAGER_CHAT_WS_URL` to the browser-reachable WebSocket URL ending in `/agent/chat`. Use `wss://` when the ERP is served over HTTPS. Configure the reverse proxy to forward WebSocket upgrades and set `CHAT_ALLOWED_ORIGINS` to the exact ERP origin. Run one API process with a persistent writable `CHAT_SESSION_DB` path. The current HTTP assistant remains available when the production WebSocket URL is unset.

## Design decisions

- **Bidirectional connection.** The server must push model deltas while listening for a user message or interruption on the same connection. The RFP notification stream serves a different purpose and has its own payloads.
- **One producer per session.** A session owns one generation task. Subscribers each have a bounded queue and receive the same published events. Slow subscribers can reconnect and receive a fresh snapshot. An observer must authenticate as the same session owner. Cross-user supervisor access would require a separate authorization rule.
- **Abort.** `interrupt_requested` cancels the async upstream SDK stream and closes its response. The partial answer becomes `interrupted` under its original message ID. A supplied `new_input` starts a new turn. This uses task cancellation independently of LangGraph's human approval pauses. The graph's synchronous retrieval and tool calls keep their existing timeouts, so a call already in progress may finish in the background. Once interrupted, its turn cannot open another answer stream.
- **Reconnect.** SQLite stores messages and terminal events. An authenticated reconnect receives `session_snapshot` before deltas, with the current sequence and message history. The generator receives a bounded transcript in addition to the agent's existing approved memories. Each graph execution retains its own run ID for tracing, while the chat uses its session ID as the existing conversation ID for memory decisions.
- **Output checks.** The transport extracts only the answer string from structured model deltas and checks each accumulated prefix. The existing final response and memory validation still run. A later violation can invalidate an already displayed prefix, so streaming provides weaker confidentiality guarantees than validating an entire response before display.

## Verification

Run `uv run pytest -q tests/pipelines/test_manager_chat.py`. The test exercises the FastAPI WebSocket endpoint with a simulated model stream, including rejected authentication, two subscribers, cancellation that closes the source stream, redirect, and reconnect with the saved transcript.

To test with the real provider, configure the existing agent credentials, start FastAPI and the ERP, and sign in to Knowledge. Ask the agent a question with a longer response. While its answer is arriving, send a clarification. Confirm the original response is marked Interrupted, the second response appears separately, and a reload restores both.
