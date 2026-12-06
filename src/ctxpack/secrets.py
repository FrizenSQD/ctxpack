"""Automatic secret scanner and redactor for LLM context safety.

Detects and masks API keys, cloud credentials, private keys, JWTs, Slack/Stripe/
GitHub tokens, credentialed URIs, and high-entropy secret assignments before
repository content leaves the developer's machine.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SecretFinding:
    """Metadata for a single redacted secret (never stores the raw secret)."""

    rule: str
    line: int
    preview: str


@dataclass(slots=True)
class RedactionResult:
    """Outcome of running secret redaction over a text payload."""

    text: str
    count: int = 0
    findings: list[SecretFinding] = field(default_factory=list)

    @property
    def rules_summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.rule] = counts.get(finding.rule, 0) + 1
        return counts


@dataclass(frozen=True, slots=True)
class _SecretPattern:
    name: str
    regex: re.Pattern[str]
    placeholder: str


# Ordered from most specific to more general so provider tokens get accurate labels.
_PATTERNS: tuple[_SecretPattern, ...] = (
    _SecretPattern(
        name="PEM_PRIVATE_KEY",
        regex=re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"
            r"[\s\S]+?"
            r"-----END (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"
        ),
        placeholder="[REDACTED:PEM_PRIVATE_KEY]",
    ),
    _SecretPattern(
        name="ANTHROPIC_API_KEY",
        regex=re.compile(r"\bsk-ant-(?:api\d{2}-)?[A-Za-z0-9_-]{20,}\b"),
        placeholder="[REDACTED:ANTHROPIC_API_KEY]",
    ),
    _SecretPattern(
        name="OPENAI_API_KEY",
        regex=re.compile(
            r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}\b"
        ),
        placeholder="[REDACTED:OPENAI_API_KEY]",
    ),
    _SecretPattern(
        name="GITHUB_TOKEN",
        regex=re.compile(
            r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})\b"
        ),
        placeholder="[REDACTED:GITHUB_TOKEN]",
    ),
    _SecretPattern(
        name="AWS_ACCESS_KEY",
        regex=re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA)[0-9A-Z]{16}\b"),
        placeholder="[REDACTED:AWS_ACCESS_KEY]",
    ),
    _SecretPattern(
        name="STRIPE_SECRET_KEY",
        regex=re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}\b"),
        placeholder="[REDACTED:STRIPE_SECRET_KEY]",
    ),
    _SecretPattern(
        name="SLACK_TOKEN",
        regex=re.compile(r"\bxox(?:b|p|a|r|s)-[0-9A-Za-z-]{10,}\b"),
        placeholder="[REDACTED:SLACK_TOKEN]",
    ),
    _SecretPattern(
        name="JWT_TOKEN",
        regex=re.compile(
            r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}\b"
        ),
        placeholder="[REDACTED:JWT_TOKEN]",
    ),
    _SecretPattern(
        name="GOOGLE_API_KEY",
        regex=re.compile(r"\bAIza[0-9A-Za-z_-]{33,40}\b"),
        placeholder="[REDACTED:GOOGLE_API_KEY]",
    ),
)

# Credentials embedded inside connection strings: scheme://user:password@host
_URI_CRED_RE = re.compile(
    r"(?P<prefix>\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql)://[^:\s/@]+:)"
    r"(?P<secret>[^\s/\"'`]{8,})"
    r"(?P<suffix>@[A-Za-z0-9._-]+)"
)

# Generic high-entropy assignments such as API_KEY="...", SECRET=..., ACCESS_TOKEN: '...'
_ASSIGNMENT_RE = re.compile(
    r"(?P<prefix>"
    r"(?:^|[\s,{])"
    r"(?:export\s+)?"
    r"[\"']?[A-Za-z0-9_.-]*(?:"
    r"API[_-]?KEY|SECRET(?:[_-]?KEY)?|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|"
    r"REFRESH[_-]?TOKEN|PRIVATE[_-]?KEY|CLIENT[_-]?SECRET|SIGNING[_-]?SECRET|"
    r"WEBHOOK[_-]?SECRET|MASTER[_-]?KEY|ENCRYPTION[_-]?KEY|DB[_-]?PASS(?:WORD)?|"
    r"DATABASE[_-]?PASSWORD|PASSWORD|PASSWD|BEARER[_-]?TOKEN"
    r")[A-Za-z0-9_.-]*[\"']?"
    r"\s*(?:=|:)\s*"
    r"(?P<quote>[\"'`]?)"
    r")"
    r"(?P<value>[^\s\"'`,;)}\]#]{16,})"
    r"(?P<endquote>(?P=quote))",
    re.IGNORECASE | re.MULTILINE,
)

_PLACEHOLDER_SUBSTRINGS: tuple[str, ...] = (
    "redacted",
    "example",
    "placeholder",
    "changeme",
    "change_me",
    "your_",
    "your-",
    "dummy",
    "sample",
    "replace_me",
    "replace-me",
    "insert_",
    "todo",
    "fixme",
    "not_a_secret",
    "fake_",
    "mock_",
    "test_key_placeholder",
    "localhost",
)


def shannon_entropy(value: str) -> float:
    """Compute Shannon entropy (bits per character) of *value*."""
    if not value:
        return 0.0
    length = len(value)
    counts = Counter(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def _mask_preview(secret: str) -> str:
    """Build a safe, non-sensitive preview of a matched secret."""
    if len(secret) <= 8:
        return "***"
    return f"{secret[:4]}...({len(secret)} chars)"


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _is_likely_placeholder(value: str) -> bool:
    """Filter out obvious placeholders, env template references, and code expressions."""
    lower = value.lower()
    if any(marker in lower for marker in _PLACEHOLDER_SUBSTRINGS):
        return True
    if value.startswith(("${", "$(", "{{", "<", "http://", "https://", "/", "./", "../")):
        return True
    if any(ch in value for ch in ("(", ")", " ", "\t")):
        return True
    # Repeated single character like "xxxxxxxxxxxxxxxx" or "****************".
    if len(set(value)) <= 3:
        return True
    return False


def _is_high_entropy_secret(value: str) -> bool:
    """Check whether an assigned value looks like a real high-entropy secret."""
    if len(value) < 16 or _is_likely_placeholder(value):
        return False

    entropy = shannon_entropy(value)
    has_lower = any(c.islower() for c in value)
    has_upper = any(c.isupper() for c in value)
    has_digit = any(c.isdigit() for c in value)
    has_symbol = any(not c.isalnum() for c in value)
    char_classes = sum((has_lower, has_upper, has_digit, has_symbol))

    # Strict threshold to keep false positives near zero on prose/identifiers.
    if entropy >= 3.5 and char_classes >= 2:
        return True
    # Hex strings (e.g., 32/64-char SHA/HMAC keys) have max entropy 4.0 and 2 classes.
    if len(value) >= 24 and entropy >= 3.1 and char_classes >= 2:
        return True
    return False


def redact_secrets(text: str) -> RedactionResult:
    """Scan *text* and replace detected secrets with typed redaction placeholders.

    Returns a :class:`RedactionResult` containing the redacted text, total count,
    and per-finding metadata.
    """
    if not text:
        return RedactionResult(text=text, count=0, findings=[])

    findings: list[SecretFinding] = []
    current = text

    # 1. Known high-confidence provider & structured token patterns.
    for pattern in _PATTERNS:

        def _replace_known(match: re.Match[str], pat: _SecretPattern = pattern) -> str:
            raw = match.group(0)
            if "[REDACTED:" in raw:
                return raw
            findings.append(
                SecretFinding(
                    rule=pat.name,
                    line=_line_number_at(current, match.start()),
                    preview=_mask_preview(raw),
                )
            )
            return pat.placeholder

        current = pattern.regex.sub(_replace_known, current)

    # 2. Passwords inside database/broker connection URIs.
    def _replace_uri(match: re.Match[str]) -> str:
        secret = match.group("secret")
        if "[REDACTED:" in secret or _is_likely_placeholder(secret):
            return match.group(0)
        if shannon_entropy(secret) < 2.6:
            return match.group(0)
        findings.append(
            SecretFinding(
                rule="URI_CREDENTIALS",
                line=_line_number_at(current, match.start()),
                preview=_mask_preview(secret),
            )
        )
        return f"{match.group('prefix')}[REDACTED:URI_CREDENTIALS]{match.group('suffix')}"

    current = _URI_CRED_RE.sub(_replace_uri, current)

    # 3. High-entropy generic secret assignments (API_KEY=..., SECRET=..., etc.).
    def _replace_assignment(match: re.Match[str]) -> str:
        value = match.group("value")
        if "[REDACTED:" in value or not _is_high_entropy_secret(value):
            return match.group(0)
        findings.append(
            SecretFinding(
                rule="HIGH_ENTROPY_SECRET",
                line=_line_number_at(current, match.start()),
                preview=_mask_preview(value),
            )
        )
        return (
            f"{match.group('prefix')}"
            f"[REDACTED:HIGH_ENTROPY_SECRET]"
            f"{match.group('endquote')}"
        )

    current = _ASSIGNMENT_RE.sub(_replace_assignment, current)

    findings.sort(key=lambda f: (f.line, f.rule))
    return RedactionResult(text=current, count=len(findings), findings=findings)
