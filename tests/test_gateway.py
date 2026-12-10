from __future__ import annotations

import asyncio
import time
import unittest

from instnict_gateway.assembler import EDIT, FILE, NEW, TYPING, Event, collect_reply, decode_document, wants_document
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


class DocumentHelpersTest(unittest.TestCase):
    def test_wants_small_text_like_documents_only(self) -> None:
        self.assertTrue(wants_document("cases.json", "", 9000, 1_000_000))
        self.assertTrue(wants_document("NOTES.MD", "application/octet-stream", 10, 1_000_000))
        self.assertTrue(wants_document("x", "text/plain; charset=utf-8", 10, 1_000_000))
        self.assertFalse(wants_document("a.zip", "application/zip", 10, 1_000_000))
        self.assertFalse(wants_document("a.json", "", 2_000_000, 1_000_000))
        self.assertFalse(wants_document("a.json", "", 10, 0))
        self.assertFalse(wants_document("a.json", "", 0, 1_000_000))

    def test_decode_drops_bom_and_survives_bad_bytes(self) -> None:
        self.assertEqual(decode_document(b"\xef\xbb\xbf{}"), "{}")
        self.assertEqual(decode_document("{\"a\": \"ع\"}".encode("utf-8")), '{"a": "ع"}')
        self.assertIn("ok", decode_document(b"ok \xff"))


class MaxPromptTest(unittest.TestCase):
    def test_cap_is_configurable_and_default_unchanged(self) -> None:
        messages = [{"role": "user", "content": "x" * 4000}]
        self.assertEqual(len(build_prompt(messages, False, 4080)), 4000)
        self.assertTrue(build_prompt(messages, False).endswith("[...truncated]"))
        self.assertTrue(build_prompt(messages, False, 100).startswith("x" * 100 + "\n[...truncated]"))


class CollectReplyTest(unittest.IsolatedAsyncioTestCase):
    async def _collect(self, events, *, start_after=10, idle_ms=200, max_wait_s=3, file_grace_s=0.0, gap=0.02):
        queue: asyncio.Queue[Event] = asyncio.Queue()

        async def feed() -> None:
            await asyncio.sleep(0.02)
            for event in events:
                queue.put_nowait(event)
                await asyncio.sleep(gap)

        asyncio.create_task(feed())
        return await collect_reply(
            queue, start_after=start_after, idle_ms=idle_ms, max_wait_s=max_wait_s, file_grace_s=file_grace_s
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

    async def test_appends_the_document_that_arrives_after_the_text(self) -> None:
        now = time.monotonic()
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=11, text="16 cases", at=now),
                Event(kind=NEW, msg_id=12, has_media=True, pending_file=True, at=now),
                # the download takes longer than idle_ms: the reply must still wait for it
                Event(kind=FILE, msg_id=12, file_name="c.json", file_text='{"a": 1}', at=now),
            ],
            gap=0.0,
        )
        self.assertIn("16 cases", reply.text)
        self.assertIn('--- attached file: c.json ---\n{"a": 1}\n--- end of file ---', reply.text)
        self.assertNotIn("[media]", reply.text)

    async def test_waits_for_a_slow_download(self) -> None:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        queue.put_nowait(Event(kind=NEW, msg_id=11, text="saved", has_media=True, pending_file=True))

        async def late() -> None:
            await asyncio.sleep(0.6)  # three times idle_ms
            queue.put_nowait(Event(kind=FILE, msg_id=11, file_name="a.json", file_text="[1]"))

        asyncio.create_task(late())
        reply = await collect_reply(queue, start_after=10, idle_ms=200, max_wait_s=3)
        self.assertIn("[1]", reply.text)
        self.assertFalse(reply.timed_out)

    async def test_failed_download_falls_back_to_media_marker(self) -> None:
        reply = await self._collect(
            [
                Event(kind=NEW, msg_id=11, has_media=True, pending_file=True),
                Event(kind=FILE, msg_id=11, file_name="a.json", file_text=""),
            ]
        )
        self.assertEqual(reply.text, "[media]")

    async def test_document_without_pending_flag_stays_a_media_marker(self) -> None:
        reply = await self._collect([Event(kind=NEW, msg_id=11, has_media=True)])
        self.assertEqual(reply.text, "[media]")

    async def test_a_reply_that_mentions_a_file_waits_for_it(self) -> None:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        queue.put_nowait(Event(kind=NEW, msg_id=11, text="Saved as cases.json"))

        async def late() -> None:
            await asyncio.sleep(0.7)  # later than idle_ms=200, sooner than the grace
            queue.put_nowait(Event(kind=NEW, msg_id=12, has_media=True, pending_file=True))
            queue.put_nowait(Event(kind=FILE, msg_id=12, file_name="cases.json", file_text="{}"))

        asyncio.create_task(late())
        reply = await collect_reply(queue, start_after=10, idle_ms=200, max_wait_s=5, file_grace_s=2.0)
        self.assertIn("{}", reply.text)
        self.assertEqual(reply.messages, 2)

    async def test_no_hint_means_no_extra_wait(self) -> None:
        started = time.monotonic()
        reply = await self._collect([Event(kind=NEW, msg_id=11, text="plain answer")], file_grace_s=2.0)
        self.assertEqual(reply.text, "plain answer")
        self.assertLess(time.monotonic() - started, 1.0)

    async def test_times_out_without_messages(self) -> None:
        reply = await self._collect([], max_wait_s=0.3)
        self.assertTrue(reply.timed_out)
        self.assertEqual(reply.text, "")


if __name__ == "__main__":
    unittest.main()
