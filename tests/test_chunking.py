from __future__ import annotations

import re
import unittest
from types import SimpleNamespace
from unittest import mock

from instnict_gateway import telegram as tg
from instnict_gateway.assembler import Reply
from instnict_gateway.chunking import part_prefix, split_prompt
from instnict_gateway.server import plan_prompt
from instnict_gateway.telegram import TelegramGateway
from test_telegram import make_cfg

CAP = 300


def body_of(part: str, index: int, total: int) -> str:
    prefix = part_prefix(index, total)
    assert part.startswith(prefix)
    return part[len(prefix):]


class SplitTest(unittest.TestCase):
    def test_short_text_is_returned_unchanged(self) -> None:
        self.assertEqual(split_prompt("hello", CAP, 4), ["hello"])
        self.assertEqual(split_prompt("x" * CAP, CAP, 4), ["x" * CAP])

    def test_part_count_and_size_cap(self) -> None:
        text = ("word " * 120).strip()  # ~600 chars
        parts = split_prompt(text, CAP, 4)
        self.assertIsNotNone(parts)
        self.assertGreaterEqual(len(parts), 2)
        self.assertLessEqual(len(parts), 4)
        for part in parts:
            self.assertLessEqual(len(part), CAP)

    def test_bodies_join_back_exactly(self) -> None:
        text = "\n\n".join(f"paragraph {i} " + "lorem ipsum " * 12 for i in range(8))
        parts = split_prompt(text, CAP, 8)
        self.assertIsNotNone(parts)
        total = len(parts)
        self.assertEqual("".join(body_of(p, i, total) for i, p in enumerate(parts, 1)), text)

    def test_prefixes_say_wait_then_do_the_task(self) -> None:
        parts = split_prompt("a " * 400, CAP, 4)
        total = len(parts)
        for i, part in enumerate(parts[:-1], 1):
            self.assertTrue(part.startswith(f"Part {i} of {total}. Do not answer or do anything yet, just reply OK."))
            self.assertIn("Wait for the last part", part)
        last = parts[-1]
        self.assertTrue(last.startswith(f"Part {total} of {total}."))
        self.assertIn(f"This was the last part ({total} of {total}). Now do the whole task", last)

    def test_prefers_paragraph_then_line_then_word_boundaries(self) -> None:
        text = ("a" * 150 + "\n\n" + "b" * 150 + "\n" + "c " * 60)
        parts = split_prompt(text, CAP, 4)
        first = body_of(parts[0], 1, len(parts))
        self.assertTrue(first.endswith("\n\n") or first.endswith("\n") or first.endswith(" "))
        self.assertLess(len(first), 300)

    def test_hard_cut_when_no_boundary(self) -> None:
        text = "x" * 700
        parts = split_prompt(text, CAP, 4)
        self.assertIsNotNone(parts)
        total = len(parts)
        self.assertEqual("".join(body_of(p, i, total) for i, p in enumerate(parts, 1)), text)

    def test_too_long_for_the_cap_returns_none(self) -> None:
        text = "word " * 2000  # ~10k chars, far more than 4 parts of 300
        self.assertIsNone(split_prompt(text, CAP, 4))

    def test_max_parts_is_respected(self) -> None:
        text = "word " * 150  # ~750 chars: needs 3 parts of ~300
        self.assertIsNotNone(split_prompt(text, CAP, 4))
        self.assertIsNone(split_prompt(text, CAP, 2))

    def test_exact_part_numbers(self) -> None:
        parts = split_prompt("word " * 150, CAP, 8)
        total = len(parts)
        for i, part in enumerate(parts, 1):
            self.assertTrue(part.startswith(f"Part {i} of {total}."))
        self.assertEqual(len(re.findall(r"^Part \d of \d\.", "\n".join(parts), re.M)), total)


def user_msgs(text: str) -> list[dict]:
    return [{"role": "user", "content": text}]


class PlanTest(unittest.TestCase):
    def cfg(self, **kw):
        return make_cfg(tools_mode="off", max_prompt_chars=CAP, max_prompt_parts=4, **kw)

    def test_long_prompt_becomes_parts(self) -> None:
        plan = plan_prompt(user_msgs("word " * 150), self.cfg(), {})
        self.assertGreater(len(plan.parts), 1)
        self.assertEqual(plan.text, plan.parts[-1])
        for part in plan.parts:
            self.assertLessEqual(len(part), CAP)

    def test_over_the_cap_falls_back_to_truncation_with_a_log(self) -> None:
        with self.assertLogs("instnict.server", level="WARNING") as logs:
            plan = plan_prompt(user_msgs("word " * 2000), self.cfg(), {})
        self.assertEqual(plan.parts, ())
        self.assertTrue(plan.text.endswith("[...truncated]"))
        self.assertIn("truncating", logs.output[0])

    def test_one_part_setting_keeps_old_truncation(self) -> None:
        cfg = make_cfg(tools_mode="off", max_prompt_chars=CAP, max_prompt_parts=1)
        plan = plan_prompt(user_msgs("word " * 150), cfg, {})
        self.assertEqual(plan.parts, ())
        self.assertTrue(plan.text.endswith("[...truncated]"))

    def test_short_prompt_is_untouched(self) -> None:
        plan = plan_prompt(user_msgs("hi"), self.cfg(), {})
        self.assertEqual((plan.text, plan.parts), ("hi", ()))


class PartsGateway(TelegramGateway):
    def __init__(self, **kw) -> None:
        super().__init__(make_cfg(part_gap_ms=0, part_ack_s=1, **kw))
        self.ready = True
        self.client = object()
        self.bot = object()
        self.sent: list[str] = []

    async def _send_with_flood_retry(self, text: str):  # noqa: ANN201
        self.sent.append(text)
        return SimpleNamespace(id=len(self.sent))


class PartsExchangeTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_last_reply_is_returned(self) -> None:
        gateway = PartsGateway()
        replies = iter([Reply(text="OK", messages=1, last_message_id=11),
                        Reply(text="OK", messages=1, last_message_id=12),
                        Reply(text="THE ANSWER", messages=2, last_message_id=13)])
        calls: list[dict] = []

        async def fake_collect(queue, **kw):  # noqa: ANN001
            calls.append(kw)
            return next(replies)

        with mock.patch.object(tg, "collect_reply", fake_collect):
            reply = await gateway.send_and_wait("last", parts=["p1", "p2", "p3"])

        self.assertEqual(reply.text, "THE ANSWER")
        self.assertEqual(gateway.sent, ["p1", "p2", "p3"])
        self.assertEqual([c["start_after"] for c in calls], [1, 2, 3])
        self.assertEqual(calls[0]["max_wait_s"], 1)  # short ack timeout
        self.assertEqual(calls[2]["max_wait_s"], gateway.cfg.max_wait_s)
        self.assertEqual(gateway.stats["sent"], 3)
        self.assertEqual(gateway.history[-1]["parts"], 3)

    async def test_ack_timeout_does_not_resend_or_fail(self) -> None:
        gateway = PartsGateway()
        replies = iter([Reply(text="", messages=0, last_message_id=0, timed_out=True),
                        Reply(text="done", messages=1, last_message_id=5)])

        async def fake_collect(queue, **kw):  # noqa: ANN001
            return next(replies)

        with mock.patch.object(tg, "collect_reply", fake_collect):
            reply = await gateway.send_and_wait("x", parts=["a", "b"])
        self.assertEqual(reply.text, "done")
        self.assertEqual(gateway.sent, ["a", "b"])  # each part exactly once

    async def test_gap_between_parts(self) -> None:
        gateway = PartsGateway()
        gateway.cfg = make_cfg(part_gap_ms=3000, part_ack_s=1)
        sleeps: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        async def fake_collect(queue, **kw):  # noqa: ANN001
            return Reply(text="ok", messages=1, last_message_id=1)

        with mock.patch.object(tg, "collect_reply", fake_collect), mock.patch.object(tg.asyncio, "sleep", fake_sleep):
            await gateway.send_and_wait("x", parts=["a", "b", "c"])
        self.assertGreaterEqual(len(sleeps), 2)
        self.assertTrue(all(2.0 < s <= 3.0 for s in sleeps[-2:]))

    async def test_same_parts_are_deduplicated(self) -> None:
        gateway = PartsGateway()

        async def fake_collect(queue, **kw):  # noqa: ANN001
            return Reply(text="r", messages=1, last_message_id=1)

        with mock.patch.object(tg, "collect_reply", fake_collect):
            await gateway.send_and_wait("x", parts=["a", "b"])
            await gateway.send_and_wait("x", parts=["a", "b"])
        self.assertEqual(gateway.sent, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
