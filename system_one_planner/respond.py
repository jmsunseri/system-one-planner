"""One response shape Hermes accepts from a plugin, built without the OpenAI SDK.

Hermes reads responses with ``getattr`` (``agent/transports/chat_completions.py:633`` and
``agent/api_request_hooks.py:39``), so a ``SimpleNamespace`` mirroring the SDK object is enough. The
usage counters are deliberately zero: the plugin bills Cloudflare itself and must never fabricate
token counts into Hermes' totals.
"""

from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from typing import Any


def tool_call(name: str, args: dict[str, Any], *, call_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=call_id or f"call_{uuid.uuid4().hex[:12]}",
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


def assistant_response(
    *, model: str, content: str | None = None, tool_calls: list[SimpleNamespace] | None = None
) -> SimpleNamespace:
    message = SimpleNamespace(role="assistant", content=content or "", tool_calls=tool_calls or None)
    choice = SimpleNamespace(
        index=0, message=message, finish_reason="tool_calls" if tool_calls else "stop"
    )
    usage = SimpleNamespace(prompt_tokens=0, completion_tokens=0, total_tokens=0)
    return SimpleNamespace(
        id=f"chatcmpl-s1p-{uuid.uuid4().hex[:12]}",
        object="chat.completion",
        created=int(time.time()),
        model=model,
        choices=[choice],
        usage=usage,
    )
