from __future__ import annotations

import json
import unittest
from pathlib import Path

from starlette.testclient import TestClient
from telethon.errors import FloodWaitError

from instnict_gateway.assembler import Reply
from instnict_gateway.config import Config
from instnict_gateway.server import create_app


def make_cfg(**overrides) -> Config:
    base = dict(
        api_id=1,
        api_hash="x",
        phone="+10000000000",
        bot="@bot",
        session=Path("/tmp/test.session"),
        port=0,
        idle_ms=200,
        max_wait_s=1,
        reset_command="/new",
        preamble=False,
        token="",
        min_send_gap_ms=0,
        dedupe_s=60,
        max_flood_wait_s=90,
        tools_mode="auto",
        tools_allowlist=("bash", "read"),
    )
    base.update(overrides)
    return Config(**base)


class FakeGateway:
    def __init__(self, reply: Reply | None = None, exc: Exception | None = None) -> None:
        self.reply = reply or Reply("pong", 1, last_message_id=7)
        self.exc = exc
        self.ready = True
        self.prompts: list[str] = []
        self.reset_called = False

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def send_and_wait(self, text: str) -> Reply:
        self.prompts.append(text)
        if self.exc:
            raise self.exc
        return self.reply

    async def recent_messages(self, limit: int = 10) -> list[dict]:
        return []

    def history_payload(self, limit: int = 10) -> list[dict]:
        return []

    def stats_payload(self) -> dict:
        return {"requests": len(self.prompts), "uptime_s": 0, "busy": False}

    async def reset(self) -> bool:
        self.reset_called = True
        return True


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Run a shell command in the workspace",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    }
]


def post(client: TestClient, payload: dict):  # noqa: ANN201
    return client.post("/v1/chat/completions", json=payload)


class ModelsAndAuthTest(unittest.TestCase):
    def test_models_listed(self) -> None:
        with TestClient(create_app(make_cfg(), FakeGateway())) as client:
            body = client.get("/v1/models").json()
            self.assertEqual(body["data"][0]["id"], "instnict")

    def test_token_required_when_configured(self) -> None:
        cfg = make_cfg(token="secret")
        with TestClient(create_app(cfg, FakeGateway())) as client:
            self.assertEqual(client.get("/v1/models").status_code, 401)
            ok = client.get("/v1/models", headers={"authorization": "Bearer secret"})
            self.assertEqual(ok.status_code, 200)


class ChatTest(unittest.TestCase):
    def test_plain_completion(self) -> None:
        gateway = FakeGateway()
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(client, {"model": "instnict", "messages": [{"role": "user", "content": "hi"}]}).json()
            self.assertEqual(body["choices"][0]["message"]["content"], "pong")
            self.assertEqual(body["choices"][0]["finish_reason"], "stop")
            self.assertEqual(gateway.prompts, ["hi"])

    def test_reply_is_redacted(self) -> None:
        gateway = FakeGateway(Reply("key ghp_abcdefghijklmnopqrstuvwxyz0123456789", 1))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(client, {"messages": [{"role": "user", "content": "hi"}]}).json()
            self.assertNotIn("ghp_abcdefghijklmnop", body["choices"][0]["message"]["content"])

    def test_timeout_reports_telegram_id(self) -> None:
        gateway = FakeGateway(Reply("", 0, timed_out=True, last_message_id=99))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            response = post(client, {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(response.status_code, 504)
            self.assertEqual(response.json()["error"]["telegram_message_id"], 99)

    def test_flood_wait_maps_to_429(self) -> None:
        gateway = FakeGateway(exc=FloodWaitError(request=None, capture=5))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            response = post(client, {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.headers["retry-after"], "5")

    def test_health_and_reset(self) -> None:
        gateway = FakeGateway()
        with TestClient(create_app(make_cfg(), gateway)) as client:
            health = client.get("/health").json()
            self.assertTrue(health["ok"])
            self.assertIn("requests", health)
            self.assertTrue(client.post("/admin/reset").json()["reset"])
            self.assertTrue(gateway.reset_called)


TOOLS_READ = [
    {
        "type": "function",
        "function": {
            "name": "read",
            "description": "Read the contents of a file or directory",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }
]


class ToolCallingTest(unittest.TestCase):
    def test_command_translated_to_available_tool(self) -> None:
        gateway = FakeGateway(Reply('{"command":"ls"}', 1))
        with TestClient(create_app(make_cfg(tools_allowlist=("read",)), gateway)) as client:
            body = post(
                client,
                {"messages": [{"role": "user", "content": "list files"}], "tools": TOOLS_READ},
            ).json()
            choice = body["choices"][0]
            self.assertEqual(choice["finish_reason"], "tool_calls")
            call = choice["message"]["tool_calls"][0]
            self.assertEqual(call["function"]["name"], "read")
            self.assertEqual(json.loads(call["function"]["arguments"]), {"path": "."})

    def test_unmappable_command_falls_back_to_text(self) -> None:
        gateway = FakeGateway(Reply('{"command":"rm -rf /"}', 1))
        with TestClient(create_app(make_cfg(tools_allowlist=("read",)), gateway)) as client:
            body = post(
                client,
                {"messages": [{"role": "user", "content": "delete"}], "tools": TOOLS_READ},
            ).json()
            self.assertEqual(body["choices"][0]["finish_reason"], "stop")
            self.assertIn("no matching tool", body["choices"][0]["message"]["content"])

    def test_tool_call_response(self) -> None:
        gateway = FakeGateway(Reply('{"tool":"bash","arguments":{"command":"ls -la"}}', 1))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(
                client,
                {"messages": [{"role": "user", "content": "list files"}], "tools": TOOLS},
            ).json()

            choice = body["choices"][0]
            self.assertEqual(choice["finish_reason"], "tool_calls")
            call = choice["message"]["tool_calls"][0]
            self.assertEqual(call["function"]["name"], "bash")
            self.assertEqual(json.loads(call["function"]["arguments"]), {"command": "ls -la"})

            prompt = gateway.prompts[0]
            self.assertIn('{"command"', prompt)
            self.assertIn("Task: list files", prompt)

    def test_command_goes_to_opencode_shell_tool(self) -> None:
        gateway = FakeGateway(Reply('{"command":"wc -l a.txt"}', 1))
        cfg = make_cfg(tools_allowlist=("shell", "read"))
        tools = [
            {"type": "function", "function": {"name": "shell", "parameters": {"properties": {"command": {}}}}},
            {"type": "function", "function": {"name": "read", "parameters": {"properties": {"path": {}}}}},
        ]
        with TestClient(create_app(cfg, gateway)) as client:
            body = post(
                client, {"messages": [{"role": "user", "content": "count lines"}], "tools": tools}
            ).json()
            choice = body["choices"][0]
            self.assertEqual(choice["finish_reason"], "tool_calls")
            fn = choice["message"]["tool_calls"][0]["function"]
            self.assertEqual(fn["name"], "shell")
            self.assertEqual(json.loads(fn["arguments"]), {"command": "wc -l a.txt"})
            self.assertIn('{"command":"<shell command>"}', gateway.prompts[-1])

    def test_tool_choice_none_disables_protocol(self) -> None:
        gateway = FakeGateway(Reply('{"tool":"bash","arguments":{"command":"ls"}}', 1))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(
                client,
                {
                    "messages": [{"role": "user", "content": "hi"}],
                    "tools": TOOLS,
                    "tool_choice": "none",
                },
            ).json()
            self.assertEqual(body["choices"][0]["finish_reason"], "stop")
            self.assertNotIn("bash code block", gateway.prompts[0])

    def test_tool_result_is_forwarded(self) -> None:
        gateway = FakeGateway(Reply('{"answer":"done"}', 1))
        messages = [
            {"role": "user", "content": "list files"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "bash", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "a.txt\nb.txt"},
        ]
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(client, {"messages": messages, "tools": TOOLS}).json()
            self.assertEqual(body["choices"][0]["message"]["content"], "done")
            self.assertIn("a.txt", gateway.prompts[0])
            self.assertIn("[bash]", gateway.prompts[0])

    def test_unknown_tool_is_not_executed(self) -> None:
        gateway = FakeGateway(Reply('{"tool":"rm_rf","arguments":{}}', 1))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            body = post(
                client,
                {"messages": [{"role": "user", "content": "hi"}], "tools": TOOLS},
            ).json()
            self.assertEqual(body["choices"][0]["finish_reason"], "stop")
            self.assertIn("rm_rf", body["choices"][0]["message"]["content"])

    def test_streaming_tool_call(self) -> None:
        gateway = FakeGateway(Reply('{"tool":"bash","arguments":{"command":"pwd"}}', 1))
        with TestClient(create_app(make_cfg(), gateway)) as client:
            response = post(
                client,
                {
                    "messages": [{"role": "user", "content": "where am i"}],
                    "tools": TOOLS,
                    "stream": True,
                },
            )
            self.assertEqual(response.status_code, 200)
            text = response.text
            self.assertIn('"tool_calls"', text)
            self.assertIn('"finish_reason": "tool_calls"', text)
            self.assertIn("data: [DONE]", text)


if __name__ == "__main__":
    unittest.main()
