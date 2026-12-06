"""Tests for token estimation and file budget ranking."""

from __future__ import annotations

import unittest

from ctxpack.tokens import (
    FileTokenInfo,
    estimate_tokens,
    format_bytes,
    format_compact_tokens,
    format_token_count,
    rank_files,
)


class TestTokens(unittest.TestCase):
    def test_empty_string_returns_zero(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)

    def test_prose_and_code_estimates_are_reasonable(self) -> None:
        prose = "Smart repository context packing cuts wasted LLM tokens dramatically."
        prose_tokens = estimate_tokens(prose)
        self.assertGreaterEqual(prose_tokens, 8)
        self.assertLessEqual(prose_tokens, 25)

        code = (
            "def compute_user_score(user_id: int, weights: list[float]) -> float:\n"
            "    total = sum(w * 2.5 for w in weights if w > 0)\n"
            "    return round(total / max(1, user_id), 4)\n"
        )
        code_tokens = estimate_tokens(code)
        self.assertGreaterEqual(code_tokens, 30)
        self.assertLessEqual(code_tokens, 90)

    def test_unicode_multibyte_estimation(self) -> None:
        cyrillic = "Автоматическое сжатие контекста репозитория"
        self.assertGreaterEqual(estimate_tokens(cyrillic), 15)

    def test_rank_files_ordering_and_top_n(self) -> None:
        files = [
            FileTokenInfo("b.py", original_tokens=500, packed_tokens=200, original_bytes=2000),
            FileTokenInfo("a.py", original_tokens=300, packed_tokens=200, original_bytes=1200),
            FileTokenInfo("c.py", original_tokens=1000, packed_tokens=800, original_bytes=4000),
        ]
        ranked = rank_files(files, top_n=2)
        self.assertEqual([f.rel_path for f in ranked], ["c.py", "a.py"])
        self.assertAlmostEqual(files[0].reduction_pct, 60.0)

    def test_formatters(self) -> None:
        self.assertEqual(format_token_count(12345), "12,345")
        self.assertEqual(format_compact_tokens(950), "950")
        self.assertEqual(format_compact_tokens(15400), "15.4k")
        self.assertEqual(format_compact_tokens(2_500_000), "2.50M")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2.0 KB")


if __name__ == "__main__":
    unittest.main()
