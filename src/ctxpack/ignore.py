"""Smart repository walker with .gitignore support, binary detection, and globs."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".venv",
        "venv",
        "env",
        ".idea",
        ".vscode",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".turbo",
        ".cache",
        "coverage",
        "htmlcov",
        "vendor",
        "Pods",
        ".gradle",
        "release-artifacts",
        "out",
    }
)

DEFAULT_IGNORED_FILES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
        "bun.lockb",
        "Cargo.lock",
        "poetry.lock",
        "Pipfile.lock",
        "uv.lock",
        "composer.lock",
        "Gemfile.lock",
        "go.sum",
        "flake.lock",
        "pubspec.lock",
        "Podfile.lock",
        "gradle.lockfile",
        "packages.lock.json",
        ".DS_Store",
        "Thumbs.db",
    }
)

DEFAULT_IGNORED_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.css",
    ".map",
    ".pyc",
    ".pyo",
    ".pyd",
    ".egg-info",
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        # Images
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".tif",
        ".tiff",
        ".psd",
        ".avif",
        ".heic",
        # Archives & packages
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".ear",
        ".whl",
        ".pyz",
        ".deb",
        ".rpm",
        ".dmg",
        ".iso",
        # Compiled binaries & libraries
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".a",
        ".o",
        ".obj",
        ".lib",
        ".class",
        ".wasm",
        ".bin",
        ".elf",
        ".pdb",
        # Audio & video
        ".mp3",
        ".mp4",
        ".m4a",
        ".wav",
        ".flac",
        ".ogg",
        ".avi",
        ".mov",
        ".mkv",
        ".webm",
        # Fonts
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".eot",
        # Binary docs, databases & ML weights
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".parquet",
        ".feather",
        ".npy",
        ".npz",
        ".pt",
        ".pth",
        ".onnx",
        ".safetensors",
        ".gguf",
    }
)

_TEXT_CONTROL_BYTES: frozenset[int] = frozenset({7, 8, 9, 10, 12, 13, 27})


@dataclass(frozen=True, slots=True)
class WalkedFile:
    """Metadata for a single eligible file discovered during repository walk."""

    abs_path: Path
    rel_path: str  # Always POSIX style (forward slashes)
    size_bytes: int


@dataclass(slots=True)
class WalkResult:
    """Result of walking a repository with filtering statistics."""

    files: list[WalkedFile] = field(default_factory=list)
    skipped_ignored: int = 0
    skipped_binary: int = 0
    skipped_large: int = 0
    skipped_errors: int = 0


@dataclass(frozen=True, slots=True)
class GitIgnoreRule:
    """A single compiled .gitignore rule scoped to a base directory."""

    base_rel: str  # "" for repo root, or POSIX path like "src/pkg"
    raw_pattern: str
    negated: bool
    dir_only: bool
    anchored: bool
    file_regex: re.Pattern[str]
    dir_regex: re.Pattern[str]

    def matches(self, rel_posix: str, is_dir: bool) -> bool:
        """Return True if this rule matches *rel_posix* (relative to repo root)."""
        if self.base_rel:
            prefix = self.base_rel + "/"
            if not rel_posix.startswith(prefix):
                return False
            subpath = rel_posix[len(prefix) :]
        else:
            subpath = rel_posix

        if not subpath:
            return False

        regex = self.dir_regex if is_dir else self.file_regex
        return regex.match(subpath) is not None


def _glob_to_regex_body(pattern: str) -> str:
    """Translate a POSIX glob pattern (supporting ``**``, ``*``, ``?``, ``[...]``) to regex."""
    i = 0
    n = len(pattern)
    out: list[str] = []

    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                # Handle **/ , /** , /**/ , and standalone **
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                content = pattern[i + 1 : j]
                if content.startswith("!"):
                    content = "^" + content[1:]
                elif content.startswith("^"):
                    content = "\\" + content
                out.append(f"[{content}]")
                i = j + 1
        elif ch == "\\":
            if i + 1 < n:
                out.append(re.escape(pattern[i + 1]))
                i += 2
            else:
                out.append(r"\\")
                i += 1
        else:
            out.append(re.escape(ch))
            i += 1

    return "".join(out)


def _strip_unescaped_trailing_spaces(line: str) -> str:
    """Strip trailing spaces unless escaped with a backslash (gitignore spec)."""
    end = len(line)
    while end > 0 and line[end - 1] == " ":
        # Count consecutive preceding backslashes.
        bs = 0
        idx = end - 2
        while idx >= 0 and line[idx] == "\\":
            bs += 1
            idx -= 1
        if bs % 2 == 1:
            # The space is escaped; stop stripping.
            break
        end -= 1
    return line[:end]


def parse_gitignore_lines(
    lines: Sequence[str],
    base_rel: str = "",
) -> list[GitIgnoreRule]:
    """Compile lines from a ``.gitignore`` file into :class:`GitIgnoreRule` objects."""
    rules: list[GitIgnoreRule] = []
    norm_base = base_rel.strip("/")

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        line = _strip_unescaped_trailing_spaces(line)
        if not line:
            continue
        if line.startswith("#"):
            continue

        negated = False
        if line.startswith("!"):
            negated = True
            line = line[1:]
        elif line.startswith(r"\#") or line.startswith(r"\!"):
            line = line[1:]

        if not line:
            continue

        dir_only = line.endswith("/")
        if dir_only:
            line = line.rstrip("/")
        if not line:
            continue

        # Leading slash anchors to base_rel; any internal slash also anchors.
        anchored = False
        if line.startswith("/"):
            anchored = True
            line = line.lstrip("/")
        elif "/" in line:
            anchored = True

        if not line:
            continue

        body = _glob_to_regex_body(line)
        prefix = "^" if anchored else "^(?:.*/)?"

        if dir_only:
            # Matches the directory itself (or nested dirs) when is_dir=True,
            # and strictly matches descendants when is_dir=False.
            dir_re = re.compile(f"{prefix}{body}(?:/.*)?$")
            file_re = re.compile(f"{prefix}{body}/.*$")
        else:
            both_re = re.compile(f"{prefix}{body}(?:/.*)?$")
            dir_re = both_re
            file_re = both_re

        rules.append(
            GitIgnoreRule(
                base_rel=norm_base,
                raw_pattern=raw_line.strip(),
                negated=negated,
                dir_only=dir_only,
                anchored=anchored,
                file_regex=file_re,
                dir_regex=dir_re,
            )
        )

    return rules


def load_gitignore_file(path: Path, base_rel: str = "") -> list[GitIgnoreRule]:
    """Read and parse a ``.gitignore`` file if it exists and is readable."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return parse_gitignore_lines(text.splitlines(), base_rel=base_rel)


def is_ignored_by_rules(
    rel_posix: str,
    is_dir: bool,
    rules: Sequence[GitIgnoreRule],
) -> bool:
    """Evaluate ordered gitignore rules (last matching rule wins)."""
    ignored = False
    for rule in rules:
        if rule.matches(rel_posix, is_dir=is_dir):
            ignored = not rule.negated
    return ignored


def compile_user_glob(pattern: str) -> re.Pattern[str]:
    """Compile a user-supplied ``--include`` or ``--exclude`` glob pattern."""
    norm = pattern.replace("\\", "/").strip()
    if norm.startswith("./"):
        norm = norm[2:]
    if norm.endswith("/"):
        norm = norm + "**"

    if "/" in norm:
        anchored_norm = norm.lstrip("/")
        body = _glob_to_regex_body(anchored_norm)
        return re.compile(f"^{body}$")

    body = _glob_to_regex_body(norm)
    return re.compile(f"^(?:.*/)?{body}$")


def match_any_glob(rel_posix: str, compiled_patterns: Sequence[re.Pattern[str]]) -> bool:
    """Return True if *rel_posix* matches any compiled user glob."""
    return any(pat.match(rel_posix) is not None for pat in compiled_patterns)


def is_binary_file(path: Path, sample_size: int = 8192) -> bool:
    """Detect whether *path* is a binary file using extension and byte heuristics."""
    suffix = path.suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        return True

    try:
        with path.open("rb") as fh:
            chunk = fh.read(sample_size)
    except OSError:
        return True

    if not chunk:
        return False

    if b"\x00" in chunk:
        return True

    # Try decoding as UTF-8 (trimming up to 3 trailing bytes in case sample_size
    # split a multibyte sequence).
    decoded_utf8 = False
    for trim in range(4):
        candidate = chunk[:-trim] if trim else chunk
        if not candidate:
            break
        try:
            candidate.decode("utf-8")
            decoded_utf8 = True
            break
        except UnicodeDecodeError:
            continue

    if decoded_utf8:
        suspicious = sum(
            1 for b in chunk if (b < 32 and b not in _TEXT_CONTROL_BYTES) or b == 127
        )
        return (suspicious / len(chunk)) > 0.10

    # Non-UTF-8 fallback: allow mostly-ASCII/single-byte legacy text, reject dense binary.
    non_text = sum(
        1
        for b in chunk
        if (b < 32 and b not in _TEXT_CONTROL_BYTES) or b == 127 or b >= 128
    )
    return (non_text / len(chunk)) > 0.30


def _is_default_ignored_file(filename: str) -> bool:
    if filename in DEFAULT_IGNORED_FILES:
        return True
    lower = filename.lower()
    return any(lower.endswith(sfx) for sfx in DEFAULT_IGNORED_SUFFIXES)


def walk_repository(
    root: Path,
    *,
    include: Sequence[str] = (),
    exclude: Sequence[str] = (),
    respect_gitignore: bool = True,
    max_file_size: int = 1_048_576,
    use_default_ignores: bool = True,
) -> WalkResult:
    """Walk *root* deterministically, applying ignore rules, globs, and binary checks."""
    resolved_root = root.resolve()
    result = WalkResult()

    include_patterns = [compile_user_glob(p) for p in include if p.strip()]
    exclude_patterns = [compile_user_glob(p) for p in exclude if p.strip()]

    # Support pointing directly at a single file.
    if resolved_root.is_file():
        rel_posix = resolved_root.name
        if exclude_patterns and match_any_glob(rel_posix, exclude_patterns):
            result.skipped_ignored += 1
            return result
        if include_patterns and not match_any_glob(rel_posix, include_patterns):
            result.skipped_ignored += 1
            return result
        try:
            size = resolved_root.stat().st_size
        except OSError:
            result.skipped_errors += 1
            return result
        if size > max_file_size:
            result.skipped_large += 1
            return result
        if is_binary_file(resolved_root):
            result.skipped_binary += 1
            return result
        result.files.append(
            WalkedFile(abs_path=resolved_root, rel_path=rel_posix, size_bytes=size)
        )
        return result

    if not resolved_root.is_dir():
        raise FileNotFoundError(f"Target path does not exist: {root}")

    # Track active gitignore rules per directory stack so nested .gitignore files
    # apply strictly to their subtrees and can override parent rules.
    rules_by_dir: dict[Path, list[GitIgnoreRule]] = {}

    for current_str, dirnames, filenames in os.walk(resolved_root, topdown=True, followlinks=False):
        current_dir = Path(current_str)
        rel_dir = current_dir.relative_to(resolved_root)
        rel_dir_posix = "" if rel_dir == Path(".") else rel_dir.as_posix()

        parent_rules = rules_by_dir.get(current_dir.parent, [])
        active_rules = list(parent_rules)

        if respect_gitignore:
            for ignore_name in (".gitignore", ".ctxpackignore"):
                ignore_file = current_dir / ignore_name
                if ignore_file.is_file():
                    active_rules.extend(
                        load_gitignore_file(ignore_file, base_rel=rel_dir_posix)
                    )

        rules_by_dir[current_dir] = active_rules

        # Sort in-place for deterministic traversal across operating systems.
        dirnames.sort()
        filenames.sort()

        # Check whether any negation rule exists; if a negated rule might re-include
        # a file inside an ignored directory, we still prune default ignored dirs
        # (like .git/node_modules) immediately for speed.
        has_negations = any(r.negated for r in active_rules)

        kept_dirs: list[str] = []
        for dirname in dirnames:
            child_rel = f"{rel_dir_posix}/{dirname}" if rel_dir_posix else dirname
            if use_default_ignores and (
                dirname in DEFAULT_IGNORED_DIRS or dirname.endswith(".egg-info")
            ):
                result.skipped_ignored += 1
                continue

            if exclude_patterns and (
                match_any_glob(child_rel, exclude_patterns)
                or match_any_glob(child_rel + "/", exclude_patterns)
            ):
                result.skipped_ignored += 1
                continue

            if respect_gitignore and is_ignored_by_rules(
                child_rel, is_dir=True, rules=active_rules
            ):
                if not has_negations:
                    result.skipped_ignored += 1
                    continue
                # Even with negations, if no negated rule could target inside child_rel, prune.
                could_reinclude = any(
                    r.negated
                    and (
                        not r.base_rel
                        or child_rel.startswith(r.base_rel)
                        or r.base_rel.startswith(child_rel)
                    )
                    for r in active_rules
                )
                if not could_reinclude:
                    result.skipped_ignored += 1
                    continue

            kept_dirs.append(dirname)

        dirnames[:] = kept_dirs

        for filename in filenames:
            file_path = current_dir / filename
            if file_path.is_symlink():
                result.skipped_ignored += 1
                continue

            rel_posix = f"{rel_dir_posix}/{filename}" if rel_dir_posix else filename

            if use_default_ignores and _is_default_ignored_file(filename):
                result.skipped_ignored += 1
                continue

            if exclude_patterns and match_any_glob(rel_posix, exclude_patterns):
                result.skipped_ignored += 1
                continue

            if respect_gitignore and is_ignored_by_rules(
                rel_posix, is_dir=False, rules=active_rules
            ):
                result.skipped_ignored += 1
                continue

            if include_patterns and not match_any_glob(rel_posix, include_patterns):
                result.skipped_ignored += 1
                continue

            try:
                size = file_path.stat().st_size
            except OSError:
                result.skipped_errors += 1
                continue

            if size > max_file_size:
                result.skipped_large += 1
                continue

            if is_binary_file(file_path):
                result.skipped_binary += 1
                continue

            result.files.append(
                WalkedFile(abs_path=file_path, rel_path=rel_posix, size_bytes=size)
            )

    result.files.sort(key=lambda f: f.rel_path)
    return result
