"""Fast token count estimation and file budget ranking.

Provides a zero-dependency heuristic tokenizer calibrated against modern BPE
vocabularies (cl100k_base / o200k_base) across both source code and prose.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Sequence

# Pattern matching code & prose lexical units:
# 1. Multi-character operators / punctuation pairs common in code
# 2. Runs of horizontal whitespace (indentation often merges ~4 spaces per token)
# 3. Line breaks
# 4. ASCII words / identifiers (further split on camelCase/snake_case boundaries)
# 5. Numeric literals
# 6. Individual ASCII punctuation/symbols
# 7. Non-ASCII Unicode characters (Cyrillic, CJK, emoji, etc.)
_LEX_RE = re.compile(
    r"(?:==|!=|<=|>=|->|=>|::|&&|\|\||\*\*|//|/\*|\*/|<<|>>|\+=|-=|\*=|/=|\.\.\.)"
    r"|[ \t]+"
    r"|\r?\n"
    r"|[A-Za-z_][A-Za-z0-9_]*"
    r"|\d+(?:\.\d+)?"
    r"|[^\sA-Za-z0-9_\x80-\uffff]"
    r"|[^\x00-\x7f]+"
)

_CAMEL_SPLIT_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\b)|\d+")


@dataclass(frozen=True, slots=True)
class FileTokenInfo:
    """Summary of token metrics for a single packed file."""

    rel_path: str
    original_tokens: int
    packed_tokens: int
    original_bytes: int
    skeletonized: bool = False
    redacted_count: int = 0

    @property
    def saved_tokens(self) -> int:
        return max(0, self.original_tokens - self.packed_tokens)

    @property
    def reduction_pct(self) -> float:
        if self.original_tokens <= 0:
            return 0.0
        return (self.saved_tokens / self.original_tokens) * 100.0


def _estimate_identifier_tokens(ident: str) -> int:
    """Estimate BPE token count for an ASCII word or code identifier."""
    length = len(ident)
    if length <= 4:
        return 1

    # Split snake_case segments while accounting for underscores.
    if "_" in ident:
        parts = [p for p in ident.split("_") if p]
        if not parts:
            return max(1, math.ceil(length / 4))
        total = 0
        for part in parts:
            total += _estimate_identifier_tokens(part)
        # Underscores often attach to the following subword token in BPE,
        # adding minimal overhead unless there are many segments.
        return max(1, total)

    # Split camelCase / PascalCase into natural subwords.
    subwords = _CAMEL_SPLIT_RE.findall(ident)
    if len(subwords) > 1:
        return sum(max(1, math.ceil(len(sw) / 5.5)) for sw in subwords)

    # Plain English word or lowercase identifier (~4.5-5.5 chars per token).
    return max(1, math.ceil(length / 4.8))


def estimate_tokens(text: str) -> int:
    """Estimate the number of LLM tokens in *text*.

    Designed to stay within ~5-12% of cl100k_base/o200k_base for mixed source
    code, Markdown, XML, and JSON without external dependencies.
    """
    if not text:
        return 0

    tokens = 0
    for match in _LEX_RE.finditer(text):
        piece = match.group(0)
        first = piece[0]

        if first in (" ", "\t"):
            # Indentation spaces group tightly in modern BPE (~4 spaces/token),
            # single inter-word spaces usually merge with the adjacent word.
            plen = len(piece)
            if plen >= 2:
                tokens += math.ceil(plen / 4)
        elif first in ("\n", "\r"):
            tokens += 1
        elif first.isascii() and (first.isalpha() or first == "_"):
            tokens += _estimate_identifier_tokens(piece)
        elif first.isascii() and first.isdigit():
            tokens += max(1, math.ceil(len(piece) / 2.8))
        elif first.isascii():
            # Single punctuation or multi-char operator.
            tokens += 1
        else:
            # Non-ASCII runs (Cyrillic, CJK, accented scripts, emoji).
            # UTF-8 multibyte characters average ~1.1-1.5 tokens each.
            tokens += max(1, math.ceil(len(piece) * 1.25))

    return max(1, tokens)


def rank_files(
    files: Sequence[FileTokenInfo],
    *,
    top_n: int | None = None,
    by_original: bool = False,
) -> list[FileTokenInfo]:
    """Return files sorted descending by token count (with path tie-breaker)."""
    ranked = sorted(
        files,
        key=lambda f: (
            -(f.original_tokens if by_original else f.packed_tokens),
            f.rel_path,
        ),
    )
    if top_n is not None and top_n >= 0:
        return ranked[:top_n]
    return ranked


def format_token_count(count: int) -> str:
    """Format an integer token count with thousands separators."""
    return f"{count:,}"


def format_compact_tokens(count: int) -> str:
    """Format token count compactly (e.g., 14.2k, 1.3M)."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 10_000:
        return f"{count / 1_000:.1f}k"
    return f"{count:,}"


def format_bytes(num_bytes: int) -> str:
    """Format byte counts in human-readable units."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    value = float(num_bytes)
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{num_bytes} B"
