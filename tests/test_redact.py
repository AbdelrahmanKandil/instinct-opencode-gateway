from __future__ import annotations

import os
import unittest

from instnict_gateway.redact import _env_secrets, redact


class RedactTest(unittest.TestCase):
    def test_dotenv_line_keeps_key(self) -> None:
        out = redact("OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz123456")
        self.assertIn("OPENAI_API_KEY", out)
        self.assertNotIn("sk-abcdef", out)

    def test_bearer_token(self) -> None:
        self.assertNotIn("abc.def.ghi", redact("Authorization: Bearer abc.def.ghi"))

    def test_jwt(self) -> None:
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        self.assertEqual(redact(f"token {jwt}"), "token [REDACTED_JWT]")

    def test_aws_and_github_keys(self) -> None:
        out = redact("AKIAABCDEFGHIJKLMNOP and ghp_abcdefghijklmnopqrstuvwxyz0123456789")
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", out)
        self.assertNotIn("ghp_abcdefghijklmnop", out)

    def test_assignment_in_prose(self) -> None:
        out = redact('client_secret: "abcd1234efgh5678"')
        self.assertIn("client_secret", out)
        self.assertNotIn("abcd1234efgh5678", out)

    def test_normal_text_untouched(self) -> None:
        text = 'def hello():\n    print("hello")\n'
        self.assertEqual(redact(text), text)

    def test_env_secret_redacted(self) -> None:
        os.environ["DEMO_API_KEY"] = "Zx9Qw8Er7Ty6Ui5Op4"
        _env_secrets.cache_clear()
        try:
            self.assertEqual(redact("value Zx9Qw8Er7Ty6Ui5Op4 here"), "value [REDACTED] here")
        finally:
            del os.environ["DEMO_API_KEY"]
            _env_secrets.cache_clear()


if __name__ == "__main__":
    unittest.main()
