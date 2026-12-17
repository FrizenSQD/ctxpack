"""Core repository packer: ASCII tree, Markdown/XML/JSON formatting, and chunking."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Sequence
from xml.sax.saxutils import quoteattr

from .ignore import walk_repository
from .secrets import redact_secrets
from .skeleton import detect_language, skeletonize_source
from .tokens import FileTokenInfo, estimate_tokens, rank_files

OutputFormat = Literal["md", "xml", "json"]

_XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


@dataclass(slots=True)
class PackOptions:
    """Configuration options controlling repository packing."""

    root: Path
    output_format: OutputFormat = "md"
    skeleton: bool = False
    max_tokens: int | None = None
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    redact_secrets: bool = True
    stats_only: bool = False
    top_files: int = 10
    max_file_size: int = 1_048_576
    respect_gitignore: bool = True


@dataclass(slots=True)
class PackedFile:
    """A single processed file ready to be serialized into context output."""

    rel_path: str
    language: str
    content: str
    original_bytes: int
    original_tokens: int
    packed_tokens: int
    skeletonized: bool
    redacted_count: int
    redacted_rules: dict[str, int] = field(default_factory=dict)

    def to_token_info(self) -> FileTokenInfo:
        return FileTokenInfo(
            rel_path=self.rel_path,
            original_tokens=self.original_tokens,
            packed_tokens=self.packed_tokens,
            original_bytes=self.original_bytes,
            skeletonized=self.skeletonized,
            redacted_count=self.redacted_count,
        )


@dataclass(slots=True)
class PackChunk:
    """One formatted output chunk bounded by the configured token budget."""

    index: int  # 1-based
    total_chunks: int
    content: str
    tokens: int
    files: list[str]


@dataclass(slots=True)
class PackResult:
    """Complete result of packing a repository."""

    root: Path
    repo_name: str
    output_format: OutputFormat
    skeleton_enabled: bool
    redaction_enabled: bool
    tree: str
    files: list[PackedFile]
    chunks: list[PackChunk]
    total_original_tokens: int
    total_packed_tokens: int
    total_output_tokens: int
    total_bytes: int
    total_redacted_secrets: int
    redacted_by_rule: dict[str, int]
    skipped_ignored: int
    skipped_binary: int
    skipped_large: int
    skipped_errors: int
    duration_ms: float

    def top_files(self, limit: int = 10) -> list[FileTokenInfo]:
        infos = [f.to_token_info() for f in self.files]
        return rank_files(infos, top_n=limit)

    @property
    def token_savings_pct(self) -> float:
        if self.total_original_tokens <= 0:
            return 0.0
        saved = max(0, self.total_original_tokens - self.total_packed_tokens)
        return (saved / self.total_original_tokens) * 100.0


# ---------------------------------------------------------------------------
# Directory tree builder
# ---------------------------------------------------------------------------


def build_directory_tree(rel_paths: Sequence[str], root_name: str = ".") -> str:
    """Render a deterministic ASCII/Unicode tree from POSIX relative paths."""
    root_node: dict[str, Any] = {}
    for rel in sorted(set(rel_paths)):
        parts = [p for p in rel.split("/") if p]
        cursor = root_node
        for part in parts[:-1]:
            child = cursor.setdefault(part, {})
            if child is None:
                child = {}
                cursor[part] = child
            cursor = child
        if parts:
            cursor.setdefault(parts[-1], None)

    lines = [f"{root_name}/"]

    def _render(node: dict[str, Any], prefix: str) -> None:
        # Directories first, then files; alphabetical within each group.
        entries = sorted(
            node.items(),
            key=lambda kv: (kv[1] is None, kv[0].lower(), kv[0]),
        )
        last_idx = len(entries) - 1
        for idx, (name, child) in enumerate(entries):
            is_last = idx == last_idx
            connector = "└── " if is_last else "├── "
            if child is not None:
                lines.append(f"{prefix}{connector}{name}/")
                extension = "    " if is_last else "│   "
                _render(child, prefix + extension)
            else:
                lines.append(f"{prefix}{connector}{name}")

    _render(root_node, "")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Formatters (Markdown, XML, JSON)
# ---------------------------------------------------------------------------


def _choose_fence(content: str) -> str:
    """Pick a backtick fence longer than any backtick run inside *content*."""
    longest = 0
    for match in re.finditer(r"`+", content):
        run = len(match.group(0))
        if run > longest:
            longest = run
    return "`" * max(3, longest + 1)


def _sanitize_xml_text(text: str) -> str:
    """Remove XML 1.0 illegal control chars and safely escape CDATA terminators."""
    cleaned = _XML_INVALID_CHARS_RE.sub("", text)
    return cleaned.replace("]]>", "]]]]><![CDATA[>")


def format_markdown_chunk(
    *,
    repo_name: str,
    tree: str,
    files: Sequence[PackedFile],
    chunk_index: int,
    total_chunks: int,
    skeleton_enabled: bool,
    redacted_count: int,
) -> str:
    """Serialize a chunk of packed files as clean Markdown."""
    mode = "skeleton" if skeleton_enabled else "full"
    chunk_tokens = sum(f.packed_tokens for f in files)
    title = (
        f"# Repository Context: {repo_name} (Chunk {chunk_index}/{total_chunks})"
        if total_chunks > 1
        else f"# Repository Context: {repo_name}"
    )

    parts: list[str] = [
        title,
        "",
        f"- **Mode:** `{mode}`",
        f"- **Files in chunk:** {len(files)}",
        f"- **Estimated content tokens:** {chunk_tokens:,}",
        f"- **Secrets redacted:** {redacted_count}",
        "",
        "## Directory Structure",
        "",
        "```text",
        tree,
        "```",
        "",
        "## Files",
        "",
    ]

    for pf in files:
        badges: list[str] = []
        if pf.skeletonized:
            badges.append("skeleton")
        if pf.redacted_count > 0:
            badges.append(f"{pf.redacted_count} redacted")
        suffix = f" ({', '.join(badges)})" if badges else ""
        fence = _choose_fence(pf.content)
        body = pf.content.rstrip("\n")
        parts.append(f"### `{pf.rel_path}`{suffix}")
        parts.append("")
        parts.append(f"{fence}{pf.language}")
        if body:
            parts.append(body)
        parts.append(fence)
        parts.append("")

    return "\n".join(parts).rstrip() + "\n"


def format_xml_chunk(
    *,
    repo_name: str,
    tree: str,
    files: Sequence[PackedFile],
    chunk_index: int,
    total_chunks: int,
    skeleton_enabled: bool,
    redacted_count: int,
) -> str:
    """Serialize a chunk of packed files as well-formed XML."""
    mode = "skeleton" if skeleton_enabled else "full"
    chunk_tokens = sum(f.packed_tokens for f in files)
    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f"<repository name={quoteattr(repo_name)} "
            f'chunk="{chunk_index}" total_chunks="{total_chunks}" '
            f'mode="{mode}" files="{len(files)}" '
            f'tokens="{chunk_tokens}" redacted_secrets="{redacted_count}">'
        ),
        f"  <directory_tree><![CDATA[\n{_sanitize_xml_text(tree)}\n]]></directory_tree>",
        "  <files>",
    ]

    for pf in files:
        skel_str = "true" if pf.skeletonized else "false"
        safe_body = _sanitize_xml_text(pf.content)
        lines.append(
            f"    <file path={quoteattr(pf.rel_path)} "
            f"language={quoteattr(pf.language)} "
            f'tokens="{pf.packed_tokens}" '
            f'original_tokens="{pf.original_tokens}" '
            f'skeleton="{skel_str}" '
            f'redacted="{pf.redacted_count}">'
            f"<![CDATA[\n{safe_body}\n]]></file>"
        )

    lines.append("  </files>")
    lines.append("</repository>")
    return "\n".join(lines) + "\n"


def format_json_chunk(
    *,
    repo_name: str,
    tree: str,
    files: Sequence[PackedFile],
    chunk_index: int,
    total_chunks: int,
    skeleton_enabled: bool,
    redacted_count: int,
) -> str:
    """Serialize a chunk of packed files as formatted JSON."""
    payload = {
        "repository": repo_name,
        "chunk": chunk_index,
        "total_chunks": total_chunks,
        "mode": "skeleton" if skeleton_enabled else "full",
        "summary": {
            "files": len(files),
            "estimated_tokens": sum(f.packed_tokens for f in files),
            "original_tokens": sum(f.original_tokens for f in files),
            "redacted_secrets": redacted_count,
        },
        "directory_tree": tree,
        "files": [
            {
                "path": pf.rel_path,
                "language": pf.language,
                "tokens": pf.packed_tokens,
                "original_tokens": pf.original_tokens,
                "bytes": pf.original_bytes,
                "skeletonized": pf.skeletonized,
                "redacted_secrets": pf.redacted_count,
                "content": pf.content,
            }
            for pf in files
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _render_chunk(
    fmt: OutputFormat,
    *,
    repo_name: str,
    tree: str,
    files: Sequence[PackedFile],
    chunk_index: int,
    total_chunks: int,
    skeleton_enabled: bool,
) -> str:
    redacted_count = sum(f.redacted_count for f in files)
    if fmt == "xml":
        return format_xml_chunk(
            repo_name=repo_name,
            tree=tree,
            files=files,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            skeleton_enabled=skeleton_enabled,
            redacted_count=redacted_count,
        )
    if fmt == "json":
        return format_json_chunk(
            repo_name=repo_name,
            tree=tree,
            files=files,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            skeleton_enabled=skeleton_enabled,
            redacted_count=redacted_count,
        )
    return format_markdown_chunk(
        repo_name=repo_name,
        tree=tree,
        files=files,
        chunk_index=chunk_index,
        total_chunks=total_chunks,
        skeleton_enabled=skeleton_enabled,
        redacted_count=redacted_count,
    )


# ---------------------------------------------------------------------------
# Token-budget chunking engine
# ---------------------------------------------------------------------------


def _split_long_line(line: str, budget: int) -> list[str]:
    """Split a single oversized line into lossless pieces each within *budget* tokens."""
    if estimate_tokens(line) <= budget or len(line) <= 1:
        return [line]

    pieces: list[str] = []
    start = 0
    n = len(line)
    while start < n:
        remaining = n - start
        if estimate_tokens(line[start:]) <= budget:
            pieces.append(line[start:])
            break
        lo, hi = 1, remaining
        best = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if estimate_tokens(line[start : start + mid]) <= budget:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        pieces.append(line[start : start + best])
        start += best
    return pieces


def _split_oversized_file(pf: PackedFile, budget: int) -> list[PackedFile]:
    """Split a single file exceeding *budget* tokens along line (or char) boundaries."""
    raw_lines = pf.content.splitlines(keepends=True)
    if not raw_lines:
        return [pf]

    safe_budget = max(16, budget)
    lines: list[str] = []
    for line in raw_lines:
        if estimate_tokens(line) > safe_budget:
            lines.extend(_split_long_line(line, safe_budget))
        else:
            lines.append(line)

    segments: list[str] = []
    current_lines: list[str] = []
    current_tokens = 0

    for line in lines:
        line_tokens = estimate_tokens(line)
        if current_lines and (current_tokens + line_tokens) > safe_budget:
            segments.append("".join(current_lines))
            current_lines = [line]
            current_tokens = line_tokens
        else:
            current_lines.append(line)
            current_tokens += line_tokens

    if current_lines:
        segments.append("".join(current_lines))

    if len(segments) <= 1:
        return [pf]

    base_path = pf.rel_path.split(" (part ", 1)[0]
    total_parts = len(segments)
    parts: list[PackedFile] = []
    for idx, seg in enumerate(segments, start=1):
        seg_tokens = estimate_tokens(seg)
        parts.append(
            PackedFile(
                rel_path=f"{base_path} (part {idx}/{total_parts})",
                language=pf.language,
                content=seg,
                original_bytes=len(seg.encode("utf-8", errors="replace")),
                original_tokens=seg_tokens,
                packed_tokens=seg_tokens,
                skeletonized=pf.skeletonized,
                redacted_count=pf.redacted_count if idx == 1 else 0,
                redacted_rules=pf.redacted_rules if idx == 1 else {},
            )
        )
    return parts


def _build_chunks(
    files: Sequence[PackedFile],
    *,
    repo_name: str,
    full_tree: str,
    fmt: OutputFormat,
    skeleton_enabled: bool,
    max_tokens: int | None,
) -> list[PackChunk]:
    """Group packed files into one or more token-bounded chunks."""
    if not files:
        rendered = _render_chunk(
            fmt,
            repo_name=repo_name,
            tree=full_tree,
            files=[],
            chunk_index=1,
            total_chunks=1,
            skeleton_enabled=skeleton_enabled,
        )
        return [
            PackChunk(
                index=1,
                total_chunks=1,
                content=rendered,
                tokens=estimate_tokens(rendered),
                files=[],
            )
        ]

    if max_tokens is None or max_tokens <= 0:
        rendered = _render_chunk(
            fmt,
            repo_name=repo_name,
            tree=full_tree,
            files=files,
            chunk_index=1,
            total_chunks=1,
            skeleton_enabled=skeleton_enabled,
        )
        return [
            PackChunk(
                index=1,
                total_chunks=1,
                content=rendered,
                tokens=estimate_tokens(rendered),
                files=[f.rel_path for f in files],
            )
        ]

    # Measure base document framing overhead and tree cost.
    base_overhead = 70
    tree_tokens = estimate_tokens(full_tree)
    include_full_tree_in_all = tree_tokens <= int(max_tokens * 0.30)
    per_file_wrapper = 24 if fmt != "json" else 34

    available_budget = max(
        64,
        max_tokens - base_overhead - (tree_tokens if include_full_tree_in_all else 40),
    )

    # Pre-split any single file that exceeds the entire per-chunk available budget.
    expanded: list[PackedFile] = []
    for pf in files:
        if pf.packed_tokens + per_file_wrapper > available_budget:
            expanded.extend(_split_oversized_file(pf, max(48, available_budget - per_file_wrapper)))
        else:
            expanded.append(pf)

    groups: list[list[PackedFile]] = []
    current_group: list[PackedFile] = []
    current_tokens = 0

    for pf in expanded:
        cost = pf.packed_tokens + per_file_wrapper
        if current_group and (current_tokens + cost) > available_budget:
            groups.append(current_group)
            current_group = [pf]
            current_tokens = cost
        else:
            current_group.append(pf)
            current_tokens += cost

    if current_group:
        groups.append(current_group)

    # Re-verify rendered chunk token counts and shrink budget if framing/tree pushed any chunk over max_tokens.
    for _attempt in range(5):
        total_chunks = len(groups)
        chunks: list[PackChunk] = []
        max_seen = 0
        for idx, group in enumerate(groups, start=1):
            if include_full_tree_in_all or total_chunks == 1:
                chunk_tree = full_tree
            else:
                base_paths = [f.rel_path.split(" (part ", 1)[0] for f in group]
                chunk_tree = build_directory_tree(base_paths, root_name=repo_name)

            rendered = _render_chunk(
                fmt,
                repo_name=repo_name,
                tree=chunk_tree,
                files=group,
                chunk_index=idx,
                total_chunks=total_chunks,
                skeleton_enabled=skeleton_enabled,
            )
            rendered_tokens = estimate_tokens(rendered)
            if rendered_tokens > max_seen:
                max_seen = rendered_tokens
            chunks.append(
                PackChunk(
                    index=idx,
                    total_chunks=total_chunks,
                    content=rendered,
                    tokens=rendered_tokens,
                    files=[f.rel_path for f in group],
                )
            )

        if max_seen <= max_tokens or available_budget <= 32:
            return chunks

        overshoot = max_seen - max_tokens
        available_budget = max(32, available_budget - overshoot - 16)
        include_full_tree_in_all = False

        expanded = []
        for pf in files:
            if pf.packed_tokens + per_file_wrapper > available_budget:
                expanded.extend(_split_oversized_file(pf, max(16, available_budget - per_file_wrapper)))
            else:
                expanded.append(pf)

        groups = []
        current_group = []
        current_tokens = 0
        for pf in expanded:
            cost = pf.packed_tokens + per_file_wrapper
            if current_group and (current_tokens + cost) > available_budget:
                groups.append(current_group)
                current_group = [pf]
                current_tokens = cost
            else:
                current_group.append(pf)
                current_tokens += cost
        if current_group:
            groups.append(current_group)

    return chunks


# ---------------------------------------------------------------------------
# Main packing orchestration & file writing
# ---------------------------------------------------------------------------


def pack_repository(options: PackOptions) -> PackResult:
    """Walk, redact, optionally skeletonize, and pack a repository into chunks."""
    start = time.perf_counter()
    resolved_root = options.root.resolve()
    repo_name = resolved_root.name or "repository"

    walk_res = walk_repository(
        resolved_root,
        include=options.include,
        exclude=options.exclude,
        respect_gitignore=options.respect_gitignore,
        max_file_size=options.max_file_size,
    )

    packed_files: list[PackedFile] = []
    redacted_by_rule: dict[str, int] = {}
    total_original_tokens = 0
    total_packed_tokens = 0
    total_bytes = 0
    total_redacted = 0
    skipped_errors = walk_res.skipped_errors

    for wf in walk_res.files:
        try:
            raw_text = wf.abs_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            skipped_errors += 1
            continue

        # Normalize CRLF -> LF for clean, deterministic cross-platform output.
        normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        orig_tokens = estimate_tokens(normalized)
        total_original_tokens += orig_tokens
        total_bytes += wf.size_bytes

        # 1. Secret redaction BEFORE skeletonization so no secret leaks into
        #    preserved constants, default values, docstrings, or comments.
        file_redacted_count = 0
        file_redacted_rules: dict[str, int] = {}
        processed = normalized
        if options.redact_secrets:
            redaction = redact_secrets(processed)
            processed = redaction.text
            file_redacted_count = redaction.count
            file_redacted_rules = redaction.rules_summary
            total_redacted += file_redacted_count
            for rule_name, rule_count in file_redacted_rules.items():
                redacted_by_rule[rule_name] = redacted_by_rule.get(rule_name, 0) + rule_count

        # 2. Optional AST / brace-aware skeletonization.
        lang = detect_language(wf.rel_path)
        skeletonized = False
        if options.skeleton:
            skel = skeletonize_source(processed, wf.rel_path)
            processed = skel.content
            lang = skel.language
            skeletonized = skel.skeletonized

        packed_tokens = estimate_tokens(processed)
        total_packed_tokens += packed_tokens

        packed_files.append(
            PackedFile(
                rel_path=wf.rel_path,
                language=lang,
                content=processed,
                original_bytes=wf.size_bytes,
                original_tokens=orig_tokens,
                packed_tokens=packed_tokens,
                skeletonized=skeletonized,
                redacted_count=file_redacted_count,
                redacted_rules=file_redacted_rules,
            )
        )

    tree = build_directory_tree([f.rel_path for f in packed_files], root_name=repo_name)

    chunks: list[PackChunk] = []
    if not options.stats_only:
        chunks = _build_chunks(
            packed_files,
            repo_name=repo_name,
            full_tree=tree,
            fmt=options.output_format,
            skeleton_enabled=options.skeleton,
            max_tokens=options.max_tokens,
        )

    total_output_tokens = (
        sum(c.tokens for c in chunks) if chunks else total_packed_tokens
    )
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    return PackResult(
        root=resolved_root,
        repo_name=repo_name,
        output_format=options.output_format,
        skeleton_enabled=options.skeleton,
        redaction_enabled=options.redact_secrets,
        tree=tree,
        files=packed_files,
        chunks=chunks,
        total_original_tokens=total_original_tokens,
        total_packed_tokens=total_packed_tokens,
        total_output_tokens=total_output_tokens,
        total_bytes=total_bytes,
        total_redacted_secrets=total_redacted,
        redacted_by_rule=redacted_by_rule,
        skipped_ignored=walk_res.skipped_ignored,
        skipped_binary=walk_res.skipped_binary,
        skipped_large=walk_res.skipped_large,
        skipped_errors=skipped_errors,
        duration_ms=elapsed_ms,
    )


def write_pack_output(
    result: PackResult,
    output_path: Path,
    *,
    force_chunk_dir: bool = False,
) -> list[Path]:
    """Write packed chunk(s) to *output_path* (single file or chunk directory).

    - Single chunk + file path -> writes directly to *output_path*.
    - Multiple chunks + directory (or extensionless path) -> writes
      ``chunk-01.<ext>``, ``chunk-02.<ext>``, ... inside *output_path*.
    - Multiple chunks + file path with extension (e.g. ``context.md``) ->
      writes ``context-01.md``, ``context-02.md``, ... in its parent directory.
    """
    ext = result.output_format
    written: list[Path] = []
    num_chunks = len(result.chunks)

    if num_chunks == 0:
        return written

    width = max(2, len(str(num_chunks)))
    is_dir_target = (
        force_chunk_dir
        or (output_path.exists() and output_path.is_dir())
        or (num_chunks > 1 and not output_path.suffix)
    )

    if num_chunks == 1 and not is_dir_target:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(result.chunks[0].content, encoding="utf-8", newline="\n")
        written.append(output_path)
        return written

    if is_dir_target:
        output_path.mkdir(parents=True, exist_ok=True)
        for chunk in result.chunks:
            filename = f"chunk-{chunk.index:0{width}d}.{ext}"
            target = output_path / filename
            target.write_text(chunk.content, encoding="utf-8", newline="\n")
            written.append(target)
        return written

    # Multiple chunks targeting a file path with an explicit extension
    output_path.parent.mkdir(parents=True, exist_ok=True)
    stem = output_path.stem
    suffix = output_path.suffix or f".{ext}"
    for chunk in result.chunks:
        filename = f"{stem}-{chunk.index:0{width}d}{suffix}"
        target = output_path.parent / filename
        target.write_text(chunk.content, encoding="utf-8", newline="\n")
        written.append(target)
    return written
