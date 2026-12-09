from __future__ import annotations

import asyncio
import time
import unittest

from instnict_gateway.assembler import EDIT, NEW, TYPING, Event, collect_reply
from instnict_gateway.server import build_prompt, strip_injections


class StripInjectionsTest(unittest.TestCase):
    def test_removes_superpowers_block_and_keeps_prompt(self) -> None:
        raw = (
            "<EXTREMELY_IMPORTANT>\nYou have superpowers.\n"
            "blah blah\n</EXTREMELY_IMPORTANT>Reply with ALPHA"
        )
        self.assertEqual(strip_injections(raw), "Reply with ALPHA")

    def test_removes_system_reminder(self) -> None:
        raw = "<system-reminder>internal note</system-reminder>fix the bug"
        self.assertEqual(strip_injections(raw), "fix the bug")

    def test_keeps_plain_text(self) -> None:
        self.assertEqual(strip_injections("hello"), "hello")

    def test_falls_back_when_only_injections(self) -> None:
        raw = "<EXTREMELY_IMPORTANT>x</EXTREMELY_IMPORTANT>"
        self.assertEqual(strip_injections(raw), raw)


class BuildPromptTest(unittest.TestCase):
    def test_last_user_message_wins(self) -> None:
        messages = [
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "second"},
        ]
        self.assertEqual(build_prompt(messages, False), "second")

    def test_content_parts(self) -> None:
        messages = [{"role": "user", "content": [{"type": "text", "text": "part one"}]}]
        self.assertEqual(build_prompt(messages, False), "part one")

    def test_truncates_long_prompt(self) -> None:
        messages = [{"role": "user", "content": "x" * 5000}]
        out = build_prompt(messages, False)
        self.assertLess(len(out), 4000)
        self.assertTrue(out.endswith("[...truncated]"))

    def test_preamble_opt_in(self) -> None:
        messages = [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi"},
        ]
        self.assertEqual(build_prompt(messages, True), "[system: be brief]\n\nhi")

    def test_no_user_message(self) -> None:
        with self.assertRaises(ValueError):
            build_prompt([{"role": "system", "content": "x"}], False)


class CollectReplyTest(unittest.IsolatedAsyncioTestCase):
    async def _collect(self, events, *, start_after=10, idle_ms=200, max_wait_s=3):
        queue: asyncio.Queue[Event] = asyncio.Queue()

        async def feed() -> None:
            await asyncio.sleep(0.02)
            for event in events:
                queue.put_nowait(event)
                await asyncio.sleep(0.02)

        asyncio.create_task(feed())
        return await collect_reply(
            queue, start_after=start_after, idle_ms=idle_ms, max_wait_s=max_wait_s
        )

    async def test_joins_messages_in_id_order(self) -> None:
        now = time.monotonic()
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=12, text="world", at=now),
                Event(kind=NEW, msg_id=11, text="hello", at=now),
            ]
        )
        self.assertEqual(reply.text, "hello\n\nworld")
        self.assertEqual(reply.messages, 2)
        self.assertFalse(reply.timed_out)

    async def test_edit_replaces_text(self) -> None:
        now = time.monotonic()
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=11, text="Hell", at=now),
                Event(kind=EDIT, msg_id=11, text="Hello", at=now),
            ]
        )
        self.assertEqual(reply.text, "Hello")

    async def test_ignores_old_messages(self) -> None:
        now = time.monotonic()
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=5, text="old"),
                Event(kind=NEW, msg_id=11, text="new", at=now),
            ]
        )
        self.assertEqual(reply.text, "new")

    async def test_typing_delays_completion(self) -> None:
        now = time.monotonic()
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=11, text="partial", at=now),
                Event(kind=TYPING, at=now),
                Event(kind=NEW, msg_id=12, text="more", at=now),
            ]
        )
        self.assertEqual(reply.text, "partial\n\nmore")

    async def test_times_out_without_messages(self) -> None:
        reply = await self._collect([], max_wait_s=0.3)
        self.assertTrue(reply.timed_out)
        self.assertEqual(reply.text, "")


if __name__ == "__main__":
    unittest.main()
