"""Bridge the existing synchronous graph to a cancellable async model stream."""

import asyncio
from concurrent.futures import CancelledError
from contextvars import ContextVar
from threading import Event

from openai import AsyncOpenAI
from pydantic_core import from_json

from .guardrails import output_allowed

transport = ContextVar("manager_chat_transport", default=None)


class StreamTransport:
    def __init__(self, emit, history):
        self.loop = asyncio.get_running_loop()
        self.emit = emit
        self.history = history
        self.stopped = Event()
        self.task = None

    async def stream(self, client, options):
        self.task = asyncio.current_task()
        if self.stopped.is_set():
            raise asyncio.CancelledError
        async with AsyncOpenAI(api_key=client.api_key, base_url=client.base_url, timeout=30, max_retries=0) as remote:
            response = await remote.chat.completions.create(**options, stream=True)
            async with response:
                raw, published = "", ""
                async for chunk in response:
                    if not chunk.choices:
                        continue
                    raw += chunk.choices[0].delta.content or ""
                    if len(raw) > 40000:
                        raise ValueError("Manager chat output is too large.")
                    try:
                        partial = from_json(raw, allow_partial="trailing-strings")
                    except ValueError:
                        continue
                    answer = partial.get("answer") if isinstance(partial, dict) else None
                    if not isinstance(answer, str) or not answer.strip():
                        continue
                    if not output_allowed(answer):
                        break
                    if answer.startswith(published) and answer != published:
                        self.emit(answer[len(published):])
                        published = answer
                return raw

    def complete(self, client, options):
        if self.stopped.is_set():
            raise CancelledError
        return asyncio.run_coroutine_threadsafe(self.stream(client, options), self.loop).result()

    def cancel(self):
        self.stopped.set()
        if self.task and not self.task.done():
            self.task.cancel()
