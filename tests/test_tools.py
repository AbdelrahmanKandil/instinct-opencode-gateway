from __future__ import annotations

import unittest

from instnict_gateway.tools import ToolCall, parse_reply


class ParseReplyTest(unittest.TestCase):
    def test_fenced_bash_becomes_tool_call(self) -> None:
        answer, call = parse_reply("Sure:\n```bash\nls -la\n```", {"bash"})
        self.assertIsNone(answer)
        self.assertIsNotNone(call)
        self.assertEqual(call.name, "bash")
        self.assertEqual(call.arguments, {"command": "ls -la"})

    def test_dollar_prompt_is_stripped(self) -> None:
        _, call = parse_reply("```sh\n$ pwd\n```", {"bash"})
        self.assertEqual(call.arguments["command"], "pwd")

    def test_python_fence_is_plain_text(self) -> None:
        raw = "```python\nprint('hi')\n```"
        answer, call = parse_reply(raw, {"bash"})
        self.assertIsNone(call)
        self.assertEqual(answer, raw)

    def test_unknown_language_fence_is_text(self) -> None:
        raw = "```text\nhello\n```"
        _, call = parse_reply(raw, {"bash"})
        self.assertIsNone(call)

    def test_json_tool_call_still_supported(self) -> None:
        _, call = parse_reply('{"tool":"read","arguments":{"filePath":"a.txt"}}', {"read"})
        self.assertEqual(call, ToolCall("read", {"filePath": "a.txt"}))

    def test_json_answer(self) -> None:
        answer, call = parse_reply('{"answer":"done"}', {"bash"})
        self.assertEqual(answer, "done")
        self.assertIsNone(call)

    def test_fenced_json(self) -> None:
        _, call = parse_reply('```json\n{"tool":"bash","arguments":{"command":"id"}}\n```', {"bash"})
        self.assertEqual(call.name, "bash")

    def test_multiple_fences_are_text(self) -> None:
        raw = "```bash\nls\n```\nand\n```bash\npwd\n```"
        _, call = parse_reply(raw, {"bash"})
        self.assertIsNone(call)

    def test_bash_not_allowed(self) -> None:
        _, call = parse_reply("```bash\nls\n```", {"read"})
        self.assertIsNone(call)

    def test_plain_prose(self) -> None:
        answer, call = parse_reply("Here is your answer.", {"bash"})
        self.assertEqual(answer, "Here is your answer.")
        self.assertIsNone(call)


if __name__ == "__main__":
    unittest.main()
