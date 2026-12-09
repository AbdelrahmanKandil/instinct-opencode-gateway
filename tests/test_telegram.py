from __future__ import annotations

import asyncio
import time
import unittest
from pathlib import Path

from instnict_gateway.assembler import Reply
from instnict_gateway.config import Config
from instnict_gateway.telegram import TelegramGateway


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
        reset_command="",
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


class FakeExchangeGateway(TelegramGateway):
    def __init__(self, cfg: Config) -> None:
        super().__init__(cfg)
        self.ready = True
        self.calls = 0

    async def _exchange(self, text: str) -> Reply:
        self.calls += 1
        await asyncio.sleep(0.02)
        return Reply(text=f"reply-{self.calls}", messages=1, last_message_id=self.calls)


class DedupeTest(unittest.IsolatedAsyncioTestCase):
    async def test_same_prompt_is_sent_once(self) -> None:
        gateway = FakeExchangeGateway(make_cfg())
        first = await gateway.send_and_wait("hello")
        second = await gateway.send_and_wait("hello")
        self.assertEqual(gateway.calls, 1)
        self.assertEqual(first.text, second.text)
        self.assertEqual(gateway.stats["dedupe_hits"], 1)

    async def test_concurrent_identical_prompts_share_one_send(self) -> None:
        gateway = FakeExchangeGateway(make_cfg())
        replies = await asyncio.gather(*[gateway.send_and_wait("same") for _ in range(3)])
        self.assertEqual(gateway.calls, 1)
        self.assertEqual({r.text for r in replies}, {"reply-1"})

    async def test_different_prompts_send_again(self) -> None:
        gateway = FakeExchangeGateway(make_cfg())
        await gateway.send_and_wait("one")
        await gateway.send_and_wait("two")
        self.assertEqual(gateway.calls, 2)

    async def test_expired_dedupe_sends_again(self) -> None:
        gateway = FakeExchangeGateway(make_cfg(dedupe_s=0))
        await gateway.send_and_wait("hello")
        await gateway.send_and_wait("hello")
        self.assertEqual(gateway.calls, 2)

    async def test_min_gap_between_different_prompts(self) -> None:
        from unittest.mock import AsyncMock, patch

        gateway = TelegramGateway(make_cfg(min_send_gap_ms=80))
        gateway.ready = True
        gateway.client = FakeClient()
        gateway.bot = object()
        started = time.monotonic()
        with patch(
            "instnict_gateway.telegram.collect_reply",
            new=AsyncMock(return_value=Reply("ok", 1)),
        ):
            await gateway.send_and_wait("one")
            await gateway.send_and_wait("two")
        self.assertGreaterEqual(time.monotonic() - started, 0.08)
        self.assertEqual(len(gateway.client.sent), 2)


class FakeClient:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_message(self, bot, text):
        self.sent.append(text)

        class Sent:
            id = 1

        return Sent()


class ResetTest(unittest.IsolatedAsyncioTestCase):
    async def test_reset_sends_configured_command(self) -> None:
        gateway = TelegramGateway(make_cfg(reset_command="/new"))
        gateway.ready = True
        gateway.client = FakeClient()
        gateway.bot = object()
        self.assertTrue(await gateway.reset())
        self.assertEqual(gateway.client.sent, ["/new"])

    async def test_reset_without_command_is_noop(self) -> None:
        gateway = TelegramGateway(make_cfg(reset_command=""))
        gateway.ready = True
        gateway.client = FakeClient()
        gateway.bot = object()
        self.assertFalse(await gateway.reset())
        self.assertEqual(gateway.client.sent, [])


if __name__ == "__main__":
    unittest.main()
