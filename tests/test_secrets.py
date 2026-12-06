"""Tests for secret detection, redaction, and entropy heuristics.

Synthetic test fixtures are assembled dynamically at runtime so no literal
token-like strings are stored in version control.
"""

from __future__ import annotations

import unittest

from ctxpack.secrets import redact_secrets, shannon_entropy


def _join(*parts: str) -> str:
    return "".join(parts)


class TestSecretRedaction(unittest.TestCase):
    def test_openai_and_anthropic_keys(self) -> None:
        openai_key = _join("sk-", "proj-", "AbCdEfGhIjKlMnOpQrStUvWxYz123456")
        anthropic_key = _join("sk-", "ant-", "api03-", "ZxYvWuTsRqPoNmLkJiHgFeDcBa987654")
        text = f"OPENAI_KEY={openai_key}\nANTHROPIC_KEY={anthropic_key}\n"

        res = redact_secrets(text)
        self.assertEqual(res.count, 2)
        self.assertIn("[REDACTED:OPENAI_API_KEY]", res.text)
        self.assertIn("[REDACTED:ANTHROPIC_API_KEY]", res.text)
        self.assertNotIn(openai_key, res.text)
        self.assertNotIn(anthropic_key, res.text)
        self.assertEqual(res.rules_summary["OPENAI_API_KEY"], 1)
        self.assertEqual(res.rules_summary["ANTHROPIC_API_KEY"], 1)

    def test_github_tokens(self) -> None:
        ghp = _join("ghp", "_", "1a2B3c4D5e6F7g8H9i0J1k2L3m4N5o6P")
        gho = _join("gho", "_", "9z8Y7x6W5v4U3t2S1r0Q9p8O7n6M5l4K")
        pat = _join("github", "_pat_", "11AABBCCDD_22EEFFGGHHIIJJKKLLMMNNOO")
        text = f"a={ghp}\nb={gho}\nc={pat}\n"

        res = redact_secrets(text)
        self.assertEqual(res.count, 3)
        self.assertEqual(res.rules_summary.get("GITHUB_TOKEN"), 3)
        for raw in (ghp, gho, pat):
            self.assertNotIn(raw, res.text)

    def test_aws_access_key(self) -> None:
        aws_id = _join("AK", "IA", "IOSFODNN7EXAMPLE")
        res = redact_secrets(f"aws_access_key_id = '{aws_id}'\n")
        self.assertEqual(res.count, 1)
        self.assertIn("[REDACTED:AWS_ACCESS_KEY]", res.text)
        self.assertNotIn(aws_id, res.text)

    def test_stripe_live_key(self) -> None:
        stripe_key = _join("sk", "_live_", "4eC39HqLyjWDarjtT1zdp7dc99")
        res = redact_secrets(f'STRIPE_KEY = "{stripe_key}"\n')
        self.assertEqual(res.count, 1)
        self.assertIn("[REDACTED:STRIPE_SECRET_KEY]", res.text)
        self.assertNotIn(stripe_key, res.text)

    def test_slack_tokens(self) -> None:
        slack_bot = _join("xox", "b-", "123456789012-", "987654321098-", "AbCdEfGhIjKlMnOp")
        slack_user = _join("xox", "p-", "111122223333-", "444455556666-", "ZyXwVuTsRqPoNmLk")
        res = redact_secrets(f"BOT={slack_bot}\nUSR={slack_user}\n")
        self.assertEqual(res.count, 2)
        self.assertEqual(res.rules_summary.get("SLACK_TOKEN"), 2)
        self.assertNotIn(slack_bot, res.text)
        self.assertNotIn(slack_user, res.text)

    def test_jwt_token(self) -> None:
        jwt = _join(
            "eyJ", "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.",
            "eyJ", "zdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkFsaWNlIn0.",
            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
        )
        res = redact_secrets(f"Authorization: Bearer {jwt}\n")
        self.assertEqual(res.count, 1)
        self.assertIn("[REDACTED:JWT_TOKEN]", res.text)
        self.assertNotIn(jwt, res.text)

    def test_pem_private_key_multiline(self) -> None:
        pem = _join(
            "-----BEGIN ", "RSA PRIVATE KEY-----\n",
            "MIIEowIBAAKCAQEAnFakeKeyBodyLineOne1234567890\n",
            "MIIEowIBAAKCAQEAnFakeKeyBodyLineTwo0987654321\n",
            "-----END ", "RSA PRIVATE KEY-----",
        )
        res = redact_secrets(f"key = '''\n{pem}\n'''\n")
        self.assertEqual(res.count, 1)
        self.assertIn("[REDACTED:PEM_PRIVATE_KEY]", res.text)
        self.assertNotIn("MIIEowIBAAKCAQEA", res.text)

    def test_google_api_key_and_uri_credentials(self) -> None:
        gkey = _join("AI", "za", "SyA1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R")
        db_pw = _join("P@ss", "W0rd!", "9xK2mQ7v")
        uri = f"DATABASE_URL=postgresql://appuser:{db_pw}@db.internal:5432/prod"
        res = redact_secrets(f"GOOGLE_KEY={gkey}\n{uri}\n")
        self.assertEqual(res.count, 2)
        self.assertIn("[REDACTED:GOOGLE_API_KEY]", res.text)
        self.assertIn("[REDACTED:URI_CREDENTIALS]", res.text)
        self.assertNotIn(gkey, res.text)
        self.assertNotIn(db_pw, res.text)

    def test_high_entropy_assignment_redacted_preserving_structure(self) -> None:
        secret_val = _join("9fK2mP7q", "R4tV8wZ1", "cF5hJ0nL3x")
        text = (
            f'API_KEY="{secret_val}"\n'
            f'{{"client_secret": "{secret_val}"}}\n'
        )
        res = redact_secrets(text)
        self.assertEqual(res.count, 2)
        self.assertIn('API_KEY="[REDACTED:HIGH_ENTROPY_SECRET]"', res.text)
        self.assertIn('"client_secret": "[REDACTED:HIGH_ENTROPY_SECRET]"', res.text)
        self.assertNotIn(secret_val, res.text)

    def test_placeholders_and_normal_code_not_redacted(self) -> None:
        safe_text = (
            'API_KEY="your_api_key_here"\n'
            'SECRET_KEY="changeme_placeholder_value"\n'
            'AUTH_TOKEN="${ENV_AUTH_TOKEN}"\n'
            'PASSWORD="xxxxxxxxxxxxxxxxxxxx"\n'
            'CLIENT_SECRET=os.environ.get("SECRET")\n'
            'ENDPOINT="https://api.example.com/v1/items"\n'
        )
        res = redact_secrets(safe_text)
        self.assertEqual(res.count, 0)
        self.assertEqual(res.text, safe_text)

    def test_findings_preview_never_exposes_full_secret(self) -> None:
        secret = _join("sk-", "proj-", "VerySecretMaterial9876543210abcd")
        res = redact_secrets(f"key = {secret}\n")
        self.assertEqual(len(res.findings), 1)
        self.assertNotIn("VerySecretMaterial", res.findings[0].preview)

    def test_shannon_entropy_behavior(self) -> None:
        self.assertEqual(shannon_entropy(""), 0.0)
        self.assertEqual(shannon_entropy("aaaaaaaaaa"), 0.0)
        self.assertGreater(shannon_entropy("aB3dE5fG7hI9jK1lM3nO5pQ7"), 4.0)


if __name__ == "__main__":
    unittest.main()
