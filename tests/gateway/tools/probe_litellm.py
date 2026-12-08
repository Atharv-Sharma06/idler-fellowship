"""Capture what Harbor's LiteLLM wrapper sends to an Anthropic-compatible base URL.

Zero cost: a loopback capture server answers with a fixed Messages API response.
Run with:  python .scratch/gw/probe_litellm.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CAPTURED: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        CAPTURED.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": json.loads(body),
                "raw_len": len(body),
            }
        )
        response = json.dumps(
            {
                "id": "msg_probe",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [
                    {"type": "text", "text": '{"analysis": "a", "plan": "p", "commands": []}'}
                ],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 12,
                    "output_tokens": 7,
                    "cache_creation_input_tokens": 3,
                    "cache_read_input_tokens": 5,
                    "cache_creation": {
                        "ephemeral_5m_input_tokens": 3,
                        "ephemeral_1h_input_tokens": 0,
                    },
                    "service_tier": "standard",
                },
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format: str, *args: object) -> None:
        return


async def main() -> None:
    from harbor.llms.lite_llm import LiteLLM

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    scenarios = {
        "default": dict(kwargs={}, call={}),
        "effort_high": dict(kwargs={"reasoning_effort": "high"}, call={}),
        "thinking_budget": dict(kwargs={"max_thinking_tokens": 2048}, call={"max_tokens": 8192}),
        "max_tokens_call": dict(kwargs={}, call={"max_tokens": 4096}),
        "session_id": dict(kwargs={"session_id": "trial-123"}, call={}),
        "temperature": dict(kwargs={"temperature": 0.0}, call={}),
    }
    for name, scenario in scenarios.items():
        CAPTURED.clear()
        llm = LiteLLM(
            model_name="anthropic/claude-opus-5-5",
            api_base=base,
            api_key="CB-DUMMY-TOKEN-1234",
            **scenario["kwargs"],
        )
        try:
            response = await llm.call("hello", message_history=[], **scenario["call"])
            outcome = f"ok content={response.content[:30]!r} usage={response.usage}"
        except Exception as exc:
            outcome = f"EXC {type(exc).__name__}: {str(exc)[:200]}"
        print(f"=== {name}: {outcome}")
        for item in CAPTURED:
            body = dict(item["body"])
            # shorten big fields
            msgs = body.pop("messages", None)
            print("  path:", item["path"])
            print(
                "  headers:",
                {
                    k: v
                    for k, v in item["headers"].items()
                    if k not in ("host", "content-length", "accept-encoding", "connection")
                },
            )
            print("  body keys:", sorted(item["body"]))
            print("  body (without messages):", json.dumps(body)[:600])
            print("  messages:", json.dumps(msgs)[:400])
    server.shutdown()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
