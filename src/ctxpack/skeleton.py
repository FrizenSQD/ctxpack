"""AST and brace-aware code skeletonizers for 70-85% LLM token reduction.

Extracts imports, types, classes, decorators/attributes, docstrings, and
function/method signatures while eliding implementation bodies.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".markdown": "markdown",
    ".xml": "xml",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".sql": "sql",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".ps1": "powershell",
    ".dockerfile": "dockerfile",
    ".rb": "ruby",
    ".php": "php",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".cs": "csharp",
    ".lua": "lua",
    ".r": "r",
    ".ini": "ini",
    ".cfg": "ini",
    ".env": "dotenv",
    ".txt": "text",
}

_SKELETON_FAMILY: dict[str, str] = {
    "python": "python",
    "javascript": "jsts",
    "jsx": "jsts",
    "typescript": "jsts",
    "tsx": "jsts",
    "go": "go",
    "rust": "rust",
    "java": "java",
    "c": "cpp",
    "cpp": "cpp",
}


@dataclass(frozen=True, slots=True)
class SkeletonResult:
    """Output of skeletonizing a source file."""

    content: str
    original_chars: int
    skeleton_chars: int
    language: str
    skeletonized: bool

    @property
    def saved_ratio(self) -> float:
        if self.original_chars <= 0:
            return 0.0
        return max(0.0, 1.0 - (self.skeleton_chars / self.original_chars))


def detect_language(path: str | Path) -> str:
    """Infer a syntax-highlighting language identifier from a file path."""
    p = Path(path)
    name_lower = p.name.lower()
    if name_lower == "dockerfile" or name_lower.startswith("dockerfile."):
        return "dockerfile"
    if name_lower == "makefile":
        return "makefile"
    return LANGUAGE_BY_EXT.get(p.suffix.lower(), "text")


# ---------------------------------------------------------------------------
# Python AST skeletonizer
# ---------------------------------------------------------------------------


def _format_docstring(doc: str, indent: str, max_lines: int = 5) -> list[str]:
    """Format a cleaned Python docstring cleanly with bounded line count."""
    lines = [line.rstrip() for line in doc.strip().splitlines()]
    if not lines:
        return []
    if len(lines) == 1:
        escaped = lines[0].replace('"""', r'\"\"\"')
        return [f'{indent}"""{escaped}"""']

    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + ["..."]

    out = [f'{indent}"""{lines[0].replace(chr(34)*3, chr(92)+chr(34)*3)}']
    for line in lines[1:]:
        escaped = line.replace('"""', r'\"\"\"')
        out.append(f"{indent}{escaped}" if escaped else "")
    out.append(f'{indent}"""')
    return out


def _format_type_params(node: ast.AST) -> str:
    """Format PEP 695 type parameters (Python 3.12+) if present on *node*."""
    type_params = getattr(node, "type_params", None)
    if not type_params:
        return ""
    rendered = ", ".join(ast.unparse(tp) for tp in type_params)
    return f"[{rendered}]"


def _summarize_value(value: ast.AST, max_len: int = 90) -> str:
    """Unparse a constant/default expression, collapsing large literals to ``...``."""
    rendered = ast.unparse(value)
    if "\n" in rendered or len(rendered) > max_len:
        return "..."
    return rendered


def _extract_python_docstring(node: ast.AST) -> str | None:
    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        return ast.get_docstring(node, clean=True)
    return None


def _is_docstring_stmt(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _render_python_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    indent: str,
) -> list[str]:
    lines: list[str] = []
    for deco in node.decorator_list:
        lines.append(f"{indent}@{ast.unparse(deco)}")

    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    tparams = _format_type_params(node)
    args_src = ast.unparse(node.args)
    ret_src = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    header = f"{indent}{prefix}{node.name}{tparams}({args_src}){ret_src}:"

    doc = _extract_python_docstring(node)
    if doc:
        lines.append(header)
        lines.extend(_format_docstring(doc, indent + "    "))
        lines.append(f"{indent}    ...")
    else:
        lines.append(f"{header} ...")
    return lines


def _render_python_assign(stmt: ast.Assign | ast.AnnAssign, indent: str) -> str | None:
    if isinstance(stmt, ast.AnnAssign):
        target = ast.unparse(stmt.target)
        ann = ast.unparse(stmt.annotation)
        if stmt.value is not None:
            val = _summarize_value(stmt.value)
            return f"{indent}{target}: {ann} = {val}"
        return f"{indent}{target}: {ann}"

    # Regular Assign: keep simple named assignments (constants, __all__, TypeVar, etc.)
    targets = [ast.unparse(t) for t in stmt.targets]
    if not targets:
        return None
    val = _summarize_value(stmt.value)
    return f"{indent}{' = '.join(targets)} = {val}"


def _render_python_class(node: ast.ClassDef, indent: str) -> list[str]:
    lines: list[str] = []
    for deco in node.decorator_list:
        lines.append(f"{indent}@{ast.unparse(deco)}")

    tparams = _format_type_params(node)
    bases = [ast.unparse(b) for b in node.bases]
    for kw in node.keywords:
        if kw.arg is None:
            bases.append(f"**{ast.unparse(kw.value)}")
        else:
            bases.append(f"{kw.arg}={ast.unparse(kw.value)}")
    bases_src = f"({', '.join(bases)})" if bases else ""
    lines.append(f"{indent}class {node.name}{tparams}{bases_src}:")

    body_indent = indent + "    "
    body_lines: list[str] = []

    doc = _extract_python_docstring(node)
    if doc:
        body_lines.extend(_format_docstring(doc, body_indent))

    for idx, stmt in enumerate(node.body):
        if idx == 0 and _is_docstring_stmt(stmt):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if body_lines:
                body_lines.append("")
            body_lines.extend(_render_python_function(stmt, body_indent))
        elif isinstance(stmt, ast.ClassDef):
            if body_lines:
                body_lines.append("")
            body_lines.extend(_render_python_class(stmt, body_indent))
        elif isinstance(stmt, (ast.AnnAssign, ast.Assign)):
            rendered = _render_python_assign(stmt, body_indent)
            if rendered is not None:
                body_lines.append(rendered)

    if not body_lines:
        lines.append(f"{body_indent}...")
    else:
        lines.extend(body_lines)
    return lines


def _is_type_checking_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def skeletonize_python(source: str) -> tuple[str, bool]:
    """Compress Python source code into a valid AST-derived structural skeleton."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, False

    out: list[str] = []
    doc = _extract_python_docstring(tree)
    if doc:
        out.extend(_format_docstring(doc, ""))
        out.append("")

    imports: list[str] = []
    declarations: list[list[str]] = []

    for idx, stmt in enumerate(tree.body):
        if idx == 0 and _is_docstring_stmt(stmt):
            continue
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            imports.append(ast.unparse(stmt))
        elif isinstance(stmt, ast.If) and _is_type_checking_guard(stmt):
            tc_imports = [
                f"    {ast.unparse(sub)}"
                for sub in stmt.body
                if isinstance(sub, (ast.Import, ast.ImportFrom))
            ]
            if tc_imports:
                imports.append("if TYPE_CHECKING:\n" + "\n".join(tc_imports))
        elif isinstance(stmt, ast.ClassDef):
            declarations.append(_render_python_class(stmt, ""))
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            declarations.append(_render_python_function(stmt, ""))
        elif isinstance(stmt, (ast.AnnAssign, ast.Assign)):
            rendered = _render_python_assign(stmt, "")
            if rendered is not None:
                declarations.append([rendered])
        elif hasattr(ast, "TypeAlias") and isinstance(stmt, ast.TypeAlias):
            declarations.append([ast.unparse(stmt)])

    if imports:
        out.extend(imports)
        out.append("")

    for decl in declarations:
        out.extend(decl)
        out.append("")

    skeleton = "\n".join(out).strip()
    if not skeleton:
        return source, False
    return skeleton + "\n", True


# ---------------------------------------------------------------------------
# Brace-aware multi-language skeletonizer (JS/TS, Go, Rust, Java, C/C++)
# ---------------------------------------------------------------------------


def _scan_braces_and_strings(
    line: str,
    in_block_comment: bool,
    *,
    allow_backtick: bool = True,
) -> tuple[int, int, bool, int]:
    """Scan *line* outside comments and string literals.

    Returns ``(opens, closes, next_in_block_comment, first_open_idx)`` where
    *first_open_idx* is the character index of the first code ``{`` or ``-1``.
    """
    opens = 0
    closes = 0
    first_open = -1
    i = 0
    n = len(line)
    in_quote: str | None = None

    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if in_quote is not None:
            if ch == "\\" and in_quote != "`":
                i += 2
                continue
            if ch == "\\" and in_quote == "`" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue

        # Line comment starts -> ignore rest of line
        if ch == "/" and nxt == "/":
            break
        # Block comment starts
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue

        # String / char literal starts
        if ch in ('"', "'") or (allow_backtick and ch == "`"):
            in_quote = ch
            i += 1
            continue

        if ch == "{":
            opens += 1
            if first_open == -1:
                first_open = i
        elif ch == "}":
            closes += 1

        i += 1

    return opens, closes, in_block_comment, first_open


def _strip_inline_body(line: str, first_open_idx: int) -> str:
    """Replace everything from the opening ``{`` onward with ``{ /* ... */ }``."""
    prefix = line[:first_open_idx].rstrip()
    return f"{prefix} {{ /* ... */ }}"


# Language-specific header detectors
_JSTS_KEEP_FULL_BLOCK_RE = re.compile(
    r"^\s*(?:export\s+)?(?:declare\s+)?(?:interface|enum|type)\b"
)
_JSTS_CONTAINER_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:declare\s+)?(?:class|namespace)\b"
)
_JSTS_TOP_DECL_RE = re.compile(
    r"^\s*(?:import\b|export\b|async\s+function\b|function\b|const\b|let\b|var\b|declare\b|type\b|interface\b|enum\b|@)"
)
_JSTS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|abstract|override|async|get|set)\s+)*"
    r"(?:constructor|[*]?[A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\("
)
_JSTS_FIELD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|readonly|declare|override)\s+)+"
    r"[A-Za-z_$#][\w$]*\s*[?!]?\s*(?::|=|;)"
)

_GO_STRUCT_IFACE_RE = re.compile(
    r"^\s*type\s+\w+(?:\[[^\]]+\])?\s+(?:struct|interface)\b"
)
_GO_TOP_RE = re.compile(r"^\s*(?:package\b|import\b|type\b|func\b|const\b|var\b)")

_RUST_KEEP_FULL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|union)\b"
)
_RUST_CONTAINER_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?(?:trait|impl|mod)\b"
)
_RUST_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:default\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+\"[^\"]+\"\s+)?fn\b"
)
_RUST_TOP_RE = re.compile(
    r"^\s*(?:use\b|pub\b|mod\b|type\b|const\b|static\b|struct\b|enum\b|trait\b|impl\b|fn\b|async\s+fn\b|unsafe\b|extern\b|#\[|//!|///)"
)

_JAVA_CONTAINER_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|abstract|final|static|sealed|non-sealed)\s+)*"
    r"(?:class|interface|enum|record|@interface)\b"
)
_JAVA_TOP_RE = re.compile(r"^\s*(?:package\b|import\b|@)")
_JAVA_MEMBER_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|native|default|strictfp)\s+)*"
    r"(?:<[^>]+>\s+)?[\w<>\[\].,?]+\s+\w+\s*\("
)
_JAVA_CTOR_RE = re.compile(
    r"^\s*(?:(?:public|protected|private)\s+)?[A-Z]\w*\s*\("
)

_CPP_CONTAINER_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?(?:class|struct|union|enum(?:\s+class)?|namespace)\b"
)
_CPP_DIRECTIVE_RE = re.compile(
    r"^\s*(?:#include\b|#define\b|#pragma\b|using\b|typedef\b|template\b|extern\b|public:|private:|protected:|friend\b)"
)
_CPP_FUNC_RE = re.compile(
    r"^\s*(?:(?:static|inline|virtual|explicit|constexpr|consteval|extern|const|unsigned|signed|struct|class)\s+)*"
    r"[\w:~<>*&\s]+?\s+[\w:~]+\s*\([^;]*$"
)


def _skeletonize_brace_language(source: str, family: str) -> tuple[str, bool]:
    """Extract structural skeletons from brace-delimited languages."""
    lines = source.splitlines()
    if not lines:
        return source, False

    allow_backtick = family in ("jsts", "go")
    out: list[str] = []

    depth = 0
    in_block_comment = False
    # Stack of block kinds opened at depth 1, 2, ...
    # Kinds: "full" (keep verbatim), "container" (keep member headers), "skip" (elide body)
    block_stack: list[str] = []
    pending_docs: list[str] = []
    in_doc_comment = False
    in_paren_import = False  # Go `import ( ... )` or JS multiline `import { ... }`

    def _current_mode() -> str:
        if "skip" in block_stack:
            return "skip"
        if not block_stack:
            return "top"
        return block_stack[-1]

    def _flush_docs() -> None:
        if pending_docs:
            out.extend(pending_docs)
            pending_docs.clear()

    def _is_control_flow(stripped: str) -> bool:
        return bool(
            re.match(
                r"^(?:if|else|for|while|switch|catch|try|do|match|loop|select)\b",
                stripped,
            )
        )

    for raw_line in lines:
        stripped = raw_line.strip()
        prev_in_block = in_block_comment
        opens, closes, next_in_block, first_open = _scan_braces_and_strings(
            raw_line, in_block_comment, allow_backtick=allow_backtick
        )
        mode = _current_mode()

        # Inside a skipped function/method body: only track brace balance.
        if mode == "skip":
            for _ in range(opens):
                block_stack.append("skip")
            for _ in range(closes):
                if block_stack:
                    block_stack.pop()
            depth = max(0, depth + opens - closes)
            in_block_comment = next_in_block
            continue

        # Inside a "full" block (interface/struct/enum): keep verbatim until closed.
        if mode == "full":
            out.append(raw_line)
            for _ in range(opens):
                block_stack.append("full")
            for _ in range(closes):
                if block_stack:
                    block_stack.pop()
            depth = max(0, depth + opens - closes)
            in_block_comment = next_in_block
            continue

        # Blank line resets detached doc comments.
        if not stripped and not prev_in_block:
            if pending_docs and len(pending_docs) > 0:
                pending_docs.clear()
            if out and out[-1] != "":
                out.append("")
            in_block_comment = next_in_block
            continue

        # Handle doc comments & decorators/attributes buffered for the next declaration.
        if prev_in_block:
            if in_doc_comment:
                pending_docs.append(raw_line)
                if not next_in_block:
                    in_doc_comment = False
            in_block_comment = next_in_block
            continue

        if stripped.startswith("/**"):
            pending_docs.append(raw_line)
            if next_in_block:
                in_doc_comment = True
            in_block_comment = next_in_block
            continue

        if stripped.startswith("/*"):
            in_block_comment = next_in_block
            continue

        if (family == "rust" and (stripped.startswith("///") or stripped.startswith("//!"))) or (
            family == "go" and stripped.startswith("//")
        ):
            if stripped.startswith("//!"):
                out.append(raw_line)
            else:
                pending_docs.append(raw_line)
            in_block_comment = next_in_block
            continue

        if stripped.startswith("//"):
            in_block_comment = next_in_block
            continue

        # Attributes / annotations / decorators before declarations
        if (family == "rust" and stripped.startswith("#[")) or (
            family in ("jsts", "java") and stripped.startswith("@")
        ):
            pending_docs.append(raw_line)
            in_block_comment = next_in_block
            continue

        # Multiline Go `import ( ... )` or JS `import { ... } from ...`
        if in_paren_import:
            out.append(raw_line)
            if (family == "go" and ")" in stripped) or (
                family == "jsts" and ("from " in stripped or ";" in stripped or "}" in stripped)
            ):
                in_paren_import = False
            depth = max(0, depth + opens - closes)
            in_block_comment = next_in_block
            continue

        # Closing brace of a container (class / impl / trait / namespace)
        if closes > 0 and opens == 0 and stripped.startswith("}"):
            pending_docs.clear()
            emitted_close = False
            for _ in range(closes):
                if block_stack:
                    popped = block_stack.pop()
                    if popped == "container" and not emitted_close:
                        out.append(raw_line)
                        emitted_close = True
            depth = max(0, depth + opens - closes)
            in_block_comment = next_in_block
            continue

        # Determine how to classify this declaration line at top-level or container-level.
        keep_line = False
        new_block_kind: str | None = None

        if family == "jsts":
            if stripped.startswith("import "):
                _flush_docs()
                out.append(raw_line)
                if opens > closes and "from " not in stripped:
                    in_paren_import = True
                depth = max(0, depth + opens - closes)
                in_block_comment = next_in_block
                continue

            if stripped.startswith("export ") and " from " in stripped:
                _flush_docs()
                out.append(raw_line)
                depth = max(0, depth + opens - closes)
                in_block_comment = next_in_block
                continue

            if _JSTS_KEEP_FULL_BLOCK_RE.match(raw_line):
                keep_line = True
                new_block_kind = "full"
            elif _JSTS_CONTAINER_RE.match(raw_line):
                keep_line = True
                new_block_kind = "container"
            elif mode == "container":
                if (
                    not _is_control_flow(stripped)
                    and (_JSTS_METHOD_RE.match(raw_line) or _JSTS_FIELD_RE.match(raw_line))
                ):
                    keep_line = True
                    new_block_kind = "skip" if opens > 0 else None
            elif mode == "top":
                if _JSTS_TOP_DECL_RE.match(raw_line):
                    keep_line = True
                    if opens > 0 and (
                        "function " in stripped
                        or "function(" in stripped
                        or "=>" in stripped
                        or opens > closes
                    ):
                        new_block_kind = "skip"

        elif family == "go":
            if re.match(r"^\s*import\s*\($", raw_line):
                _flush_docs()
                out.append(raw_line)
                in_paren_import = True
                in_block_comment = next_in_block
                continue
            if _GO_STRUCT_IFACE_RE.match(raw_line):
                keep_line = True
                new_block_kind = "full"
            elif stripped.startswith("func "):
                keep_line = True
                new_block_kind = "skip"
            elif _GO_TOP_RE.match(raw_line):
                keep_line = True
                new_block_kind = "full" if opens > 0 else None

        elif family == "rust":
            if _RUST_KEEP_FULL_RE.match(raw_line):
                keep_line = True
                new_block_kind = "full"
            elif _RUST_CONTAINER_RE.match(raw_line):
                keep_line = True
                new_block_kind = "container"
            elif _RUST_FN_RE.match(raw_line):
                keep_line = True
                new_block_kind = "skip"
            elif mode == "container":
                if stripped.startswith(("type ", "const ", "pub type ", "pub const ")):
                    keep_line = True
                elif opens > 0 and not _is_control_flow(stripped):
                    # Continuation line of multiline fn signature (e.g., `) -> Result<()> {` or `where ... {`)
                    keep_line = True
                    new_block_kind = "skip"
            elif mode == "top":
                if _RUST_TOP_RE.match(raw_line):
                    keep_line = True
                    if opens > 0:
                        new_block_kind = "skip"
                elif opens > 0 and stripped.startswith((")", "where ", "->")):
                    keep_line = True
                    new_block_kind = "skip"

        elif family == "java":
            if _JAVA_CONTAINER_RE.match(raw_line):
                keep_line = True
                new_block_kind = "container"
            elif mode == "top":
                if _JAVA_TOP_RE.match(raw_line):
                    keep_line = True
            elif mode == "container":
                if not _is_control_flow(stripped):
                    if _JAVA_MEMBER_METHOD_RE.match(raw_line) or _JAVA_CTOR_RE.match(raw_line):
                        keep_line = True
                        new_block_kind = "skip" if opens > 0 else None
                    elif stripped.endswith(";") and not stripped.startswith(("return ", "throw ")):
                        keep_line = True

        elif family == "cpp":
            if _CPP_CONTAINER_RE.match(raw_line):
                keep_line = True
                if re.match(r"^\s*enum\b", raw_line):
                    new_block_kind = "full"
                else:
                    new_block_kind = "container"
            elif _CPP_DIRECTIVE_RE.match(raw_line):
                keep_line = True
                if opens > 0:
                    new_block_kind = "container"
            elif not _is_control_flow(stripped):
                if opens > 0 and "(" in raw_line:
                    keep_line = True
                    new_block_kind = "skip"
                elif stripped.endswith(";") and not stripped.startswith(("return ", "break", "continue")):
                    keep_line = True
                elif _CPP_FUNC_RE.match(raw_line):
                    keep_line = True

        # Emit line and update block stack cleanly.
        if keep_line:
            _flush_docs()
            if new_block_kind == "skip" and opens > 0 and first_open != -1:
                out.append(_strip_inline_body(raw_line, first_open))
                net_opens = opens - closes
                for _ in range(max(0, net_opens)):
                    block_stack.append("skip")
            else:
                out.append(raw_line)
                if opens > closes:
                    kind_to_push = new_block_kind or "skip"
                    for _ in range(opens - closes):
                        block_stack.append(kind_to_push)
                elif closes > opens:
                    for _ in range(closes - opens):
                        if block_stack:
                            block_stack.pop()
        else:
            # Even if we didn't keep the line, keep brace depth synchronized!
            if opens > closes:
                for _ in range(opens - closes):
                    block_stack.append("skip")
            elif closes > opens:
                for _ in range(closes - opens):
                    if block_stack:
                        block_stack.pop()

        depth = max(0, depth + opens - closes)
        in_block_comment = next_in_block

    # Collapse excessive consecutive blank lines
    cleaned: list[str] = []
    for line in out:
        if line == "" and (not cleaned or cleaned[-1] == ""):
            continue
        cleaned.append(line)

    skeleton = "\n".join(cleaned).strip()
    if not skeleton:
        return source, False
    return skeleton + "\n", True


def skeletonize_source(source: str, path: str | Path) -> SkeletonResult:
    """Compress *source* into a structural skeleton if its language is supported.

    Unsupported file types (Markdown, JSON, YAML, TOML, etc.) are returned
    unchanged with ``skeletonized=False``.
    """
    language = detect_language(path)
    family = _SKELETON_FAMILY.get(language)
    orig_len = len(source)

    if family is None or not source.strip():
        return SkeletonResult(
            content=source,
            original_chars=orig_len,
            skeleton_chars=orig_len,
            language=language,
            skeletonized=False,
        )

    if family == "python":
        skeleton, ok = skeletonize_python(source)
    else:
        skeleton, ok = _skeletonize_brace_language(source, family)

    if not ok:
        return SkeletonResult(
            content=source,
            original_chars=orig_len,
            skeleton_chars=orig_len,
            language=language,
            skeletonized=False,
        )

    return SkeletonResult(
        content=skeleton,
        original_chars=orig_len,
        skeleton_chars=len(skeleton),
        language=language,
        skeletonized=True,
    )
