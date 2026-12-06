"""Command-line interface and formatted summary renderer for ctxpack."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence, TextIO

from . import __version__
from .packer import OutputFormat, PackOptions, PackResult, pack_repository, write_pack_output
from .tokens import format_bytes, format_token_count


def _supports_utf8(stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None) or ""
    return "utf" in encoding.lower()


def _safe_write(stream: TextIO, text: str) -> None:
    """Write *text* to *stream*, falling back gracefully if console encoding is narrow."""
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        stream.write(safe)


def _truncate_path(rel_path: str, max_len: int) -> str:
    if len(rel_path) <= max_len:
        return rel_path
    if max_len <= 5:
        return rel_path[:max_len]
    return "..." + rel_path[-(max_len - 3) :]


def _render_bar(fraction: float, width: int, use_unicode: bool) -> str:
    clamped = max(0.0, min(1.0, fraction))
    filled = int(round(clamped * width))
    if use_unicode:
        return ("█" * filled) + ("░" * (width - filled))
    return ("#" * filled) + ("-" * (width - filled))


def render_summary_table(
    result: PackResult,
    *,
    top_n: int = 10,
    written_paths: Sequence[Path] = (),
    use_unicode: bool = True,
) -> str:
    """Format a clean box-drawn summary and top-files token budget table."""
    width = 76
    inner = width - 2

    if use_unicode:
        tl, tr, bl, br = "╭", "╮", "╰", "╯"
        ml, mr, h, v = "├", "┤", "─", "│"
    else:
        tl, tr, bl, br = "+", "+", "+", "+"
        ml, mr, h, v = "+", "+", "-", "|"

    def _row(text: str) -> str:
        if len(text) > inner - 2:
            text = text[: inner - 5] + "..."
        return f"{v} {text:<{inner - 2}} {v}"

    def _kv(label: str, value: str) -> str:
        return _row(f"{label:<18} {value}")

    top_border = f"{tl}{h * inner}{tr}"
    mid_border = f"{ml}{h * inner}{mr}"
    bot_border = f"{bl}{h * inner}{br}"

    mode_str = "skeleton (AST + signatures)" if result.skeleton_enabled else "full"
    chunk_count = len(result.chunks) if result.chunks else 1
    chunk_label = f"{chunk_count} chunk" if chunk_count == 1 else f"{chunk_count} chunks"

    skipped_parts: list[str] = []
    if result.skipped_ignored:
        skipped_parts.append(f"{result.skipped_ignored} ignored")
    if result.skipped_binary:
        skipped_parts.append(f"{result.skipped_binary} binary")
    if result.skipped_large:
        skipped_parts.append(f"{result.skipped_large} too large")
    if result.skipped_errors:
        skipped_parts.append(f"{result.skipped_errors} unreadable")
    skipped_summary = ", ".join(skipped_parts) if skipped_parts else "none"

    if result.skeleton_enabled and result.total_original_tokens > 0:
        tokens_str = (
            f"{format_token_count(result.total_original_tokens)} -> "
            f"{format_token_count(result.total_packed_tokens)} "
            f"(-{result.token_savings_pct:.1f}% saved)"
        )
    else:
        tokens_str = f"{format_token_count(result.total_packed_tokens)} content tokens"

    if result.chunks:
        tokens_str += f" | {format_token_count(result.total_output_tokens)} output"

    if not result.redaction_enabled:
        secret_str = "DISABLED (--no-redact)"
    elif result.total_redacted_secrets == 0:
        secret_str = "0 secrets detected (clean)"
    else:
        details = ", ".join(
            f"{k}:{v}" for k, v in sorted(result.redacted_by_rule.items())
        )
        secret_str = f"{result.total_redacted_secrets} redacted ({details})"

    lines: list[str] = [
        top_border,
        _row(f"ctxpack v{__version__}  |  Repository Context Summary"),
        mid_border,
        _kv("Repository:", f"{result.repo_name} ({_truncate_path(str(result.root), 42)})"),
        _kv("Mode / Format:", f"{mode_str}  |  {result.output_format.upper()} ({chunk_label})"),
        _kv("Files Packed:", f"{len(result.files)} files ({format_bytes(result.total_bytes)})"),
        _kv("Files Skipped:", skipped_summary),
        _kv("Token Budget:", tokens_str),
        _kv("Secret Scan:", secret_str),
        _kv("Elapsed Time:", f"{result.duration_ms:.1f} ms"),
    ]

    if written_paths:
        lines.append(mid_border)
        if len(written_paths) == 1:
            lines.append(_kv("Output File:", _truncate_path(str(written_paths[0]), 53)))
        else:
            lines.append(_kv("Output Chunks:", f"{len(written_paths)} files written"))
            for wp in written_paths[:5]:
                lines.append(_row(f"  - {_truncate_path(str(wp), inner - 6)}"))
            if len(written_paths) > 5:
                lines.append(_row(f"  ... and {len(written_paths) - 5} more chunk files"))

    top_entries = result.top_files(limit=top_n) if top_n > 0 else []
    if top_entries:
        lines.append(mid_border)
        lines.append(_row(f"Top {len(top_entries)} Files by Packed Tokens"))
        lines.append(
            _row(f"{'#':>2}  {'File':<32}  {'Tokens':>8}  {'Share':>5}  {'Budget':<10}  {'Flags'}")
        )
        denom = max(1, result.total_packed_tokens)
        for rank, info in enumerate(top_entries, start=1):
            share = info.packed_tokens / denom
            bar = _render_bar(share, 10, use_unicode)
            flags: list[str] = []
            if info.skeletonized:
                flags.append(f"-{info.reduction_pct:.0f}%")
            if info.redacted_count:
                flags.append(f"!{info.redacted_count}s")
            flag_str = " ".join(flags)
            path_col = _truncate_path(info.rel_path, 32)
            lines.append(
                _row(
                    f"{rank:>2}  {path_col:<32}  {format_token_count(info.packed_tokens):>8}  "
                    f"{share * 100:>4.1f}%  {bar}  {flag_str}"
                )
            )

    lines.append(bot_border)
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """Create the ctxpack CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="ctxpack",
        description=(
            "Smart repository context packer for AI coding agents & LLMs with "
            "AST skeleton compression, token budgeting, chunking, and automatic secret redaction."
        ),
        epilog=(
            "Examples:\n"
            "  ctxpack . --stats-only\n"
            "  ctxpack . --skeleton --format xml --output context.xml\n"
            "  ctxpack ./repo --max-tokens 32000 --output ./chunks\n"
            "  ctxpack ./repo --include '*.py' --exclude 'tests/*'\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="Path to the repository directory or single file to pack (default: '.').",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="output_format",
        choices=("md", "xml", "json"),
        default="md",
        help="Output serialization format: md, xml, or json (default: md).",
    )
    parser.add_argument(
        "-s",
        "--skeleton",
        action="store_true",
        help=(
            "Compress supported source files into AST/signature skeletons "
            "(Python, JS/TS, Go, Rust, Java, C/C++) to cut token usage by 70-85%%."
        ),
    )
    parser.add_argument(
        "-m",
        "--max-tokens",
        type=int,
        default=None,
        metavar="N",
        help="Automatically split output into token-bounded chunks (e.g., 32000).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help="Output file path or directory for multi-chunk output (default: stdout).",
    )
    parser.add_argument(
        "-i",
        "--include",
        action="append",
        default=[],
        metavar="GLOB",
        help="Only include files matching GLOB (repeatable, e.g., --include '*.py').",
    )
    parser.add_argument(
        "-e",
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Exclude files or directories matching GLOB (repeatable).",
    )

    redact_group = parser.add_mutually_exclusive_group()
    redact_group.add_argument(
        "--redact-secrets",
        dest="redact_secrets",
        action="store_true",
        default=True,
        help="Automatically detect and redact secrets before output (enabled by default).",
    )
    redact_group.add_argument(
        "--no-redact",
        dest="redact_secrets",
        action="store_false",
        help="Disable automatic secret redaction (use with caution).",
    )

    parser.add_argument(
        "--stats-only",
        action="store_true",
        help="Print token budget summary and top-files table without emitting file contents.",
    )
    parser.add_argument(
        "--top-files",
        type=int,
        default=10,
        metavar="N",
        help="Number of largest files to list in the summary table (default: 10).",
    )
    parser.add_argument(
        "--max-file-size",
        type=int,
        default=1_048_576,
        metavar="BYTES",
        help="Skip individual files larger than BYTES (default: 1048576).",
    )
    parser.add_argument(
        "--no-gitignore",
        action="store_true",
        help="Do not apply .gitignore or .ctxpackignore rules.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress the formatted summary table when emitting packed content.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"ctxpack {__version__}",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Entry point for the ``ctxpack`` console script."""
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.max_tokens is not None and args.max_tokens <= 0:
        _safe_write(err_stream, "ctxpack: error: --max-tokens must be a positive integer.\n")
        return 2

    if args.top_files < 0:
        _safe_write(err_stream, "ctxpack: error: --top-files must be >= 0.\n")
        return 2

    if args.max_file_size <= 0:
        _safe_write(err_stream, "ctxpack: error: --max-file-size must be a positive integer.\n")
        return 2

    target_path = Path(args.path)
    if not target_path.exists():
        _safe_write(err_stream, f"ctxpack: error: path does not exist: {target_path}\n")
        return 2

    exclude_globs = list(args.exclude)
    if args.output is not None:
        try:
            rel_out = args.output.resolve().relative_to(target_path.resolve()).as_posix()
            if rel_out and rel_out != ".":
                exclude_globs.append(rel_out)
                exclude_globs.append(rel_out.rstrip("/") + "/**")
        except ValueError:
            pass

    output_format: OutputFormat = args.output_format
    options = PackOptions(
        root=target_path,
        output_format=output_format,
        skeleton=args.skeleton,
        max_tokens=args.max_tokens,
        include=list(args.include),
        exclude=exclude_globs,
        redact_secrets=args.redact_secrets,
        stats_only=args.stats_only,
        top_files=args.top_files,
        max_file_size=args.max_file_size,
        respect_gitignore=not args.no_gitignore,
    )

    try:
        result = pack_repository(options)
    except OSError as exc:
        _safe_write(err_stream, f"ctxpack: error: failed to pack repository: {exc}\n")
        return 1

    if args.stats_only:
        table = render_summary_table(
            result,
            top_n=args.top_files,
            use_unicode=_supports_utf8(out_stream),
        )
        _safe_write(out_stream, table)
        return 0

    if args.output is not None:
        try:
            written = write_pack_output(result, args.output)
        except OSError as exc:
            _safe_write(err_stream, f"ctxpack: error: failed to write output: {exc}\n")
            return 1

        if not args.quiet:
            table = render_summary_table(
                result,
                top_n=args.top_files,
                written_paths=written,
                use_unicode=_supports_utf8(out_stream),
            )
            _safe_write(out_stream, table)
        return 0

    # Emit packed content directly to stdout so piping/redirection stays clean.
    for idx, chunk in enumerate(result.chunks):
        if idx > 0:
            _safe_write(
                out_stream,
                f"\n<!-- ctxpack:chunk-boundary {chunk.index}/{chunk.total_chunks} -->\n\n"
                if output_format != "json"
                else "\n",
            )
        _safe_write(out_stream, chunk.content)

    if not args.quiet:
        table = render_summary_table(
            result,
            top_n=args.top_files,
            use_unicode=_supports_utf8(err_stream),
        )
        _safe_write(err_stream, table)

    return 0
