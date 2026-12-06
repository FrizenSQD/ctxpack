# ctxpack

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero-2ea44f)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/FrizenSQD/ctxpack/actions/workflows/ci.yml/badge.svg)](https://github.com/FrizenSQD/ctxpack/actions/workflows/ci.yml)

**Smart repository context packer for AI coding agents & LLMs — with AST skeleton compression, token budgeting, multi-chunk splitting, and automatic secret redaction.**

Pure Python standard library. Zero runtime dependencies. Single-file `.pyz` zipapp ready.

---

## Why `ctxpack` in 2026?

Modern AI coding agents and long-context LLMs (Claude, GPT, Gemini, local coding models) perform dramatically better when given **clean, structured, budget-aware repository snapshots** rather than raw directory dumps:

- **Context bloat kills reasoning quality and burns token budgets.** Dumping lockfiles, minified bundles, binary files, and 500-line function implementations wastes context window capacity and degrades retrieval accuracy.
- **Architecture first, details on demand.** With `--skeleton`, `ctxpack` parses Python via `ast` and extracts signatures/types/interfaces for JS/TS, Go, Rust, Java, and C/C++ — cutting token consumption by **70–85%** while preserving imports, classes, decorators, type annotations, and docstrings.
- **Never leak secrets into prompts.** Accidentally pasting `.env` tokens, cloud credentials, or private keys into third-party LLM chats is a real security incident. `ctxpack` scans and masks secrets **by default** before any context leaves your machine.

---

## Features

- **Zero Runtime Dependencies**: Runs anywhere on Python 3.10+ (tested on Python 3.14) — install via `pip` or run the standalone `ctxpack-v1.0.0.pyz` zipapp with no virtual environment required.
- **AST & Multi-Language Skeleton Compression (`--skeleton`)**:
  - **Python (`.py`, `.pyi`)**: True `ast` extraction preserving module/class/method docstrings, imports (`if TYPE_CHECKING:` included), decorators, type parameters, signatures, and constants. Output remains syntactically valid Python.
  - **JS/TS, Go, Rust, Java, C/C++**: Brace- and comment-aware signature extractors preserving imports/includes, interfaces, structs, enums, traits, classes, doc comments, and method headers while collapsing implementation bodies to `{ /* ... */ }`.
- **Automatic Secret Scanner & Redactor (enabled by default)**:
  - Detects and replaces OpenAI (`sk-...`), Anthropic (`sk-ant-...`), GitHub (`ghp_`/`gho_`/`github_pat_`), AWS (`AKIA...`), Stripe (`sk_live_`), Slack (`xox...`), Google (`AIza...`), JWTs, multiline PEM private keys, credentialed DB/broker URIs, and high-entropy `API_KEY=` / `SECRET=` assignments (using Shannon entropy + placeholder filtering).
  - Runs **before** skeletonization so secrets inside default arguments or constants never leak.
  - Reports exact redacted counts per rule in the summary table (disable explicitly with `--no-redact`).
- **Smart `.gitignore` & Binary Filtering**:
  - Honors nested `.gitignore` and `.ctxpackignore` rules (comments, `!` negations, directory-only rules, anchored paths, `**` globs).
  - Automatically skips `.git`, `node_modules`, `target`, `dist`, `__pycache__`, lockfiles (`package-lock.json`, `Cargo.lock`, `poetry.lock`, `go.sum`, etc.), minified assets, and binary files (extension + null-byte & UTF-8 heuristics).
  - Fine-grained filtering via repeatable `--include` and `--exclude` globs.
- **LLM-Friendly Formats (`--format md|xml|json`)**:
  - **Markdown (`md`)**: Directory tree + files with collision-safe dynamic backtick fences.
  - **XML (`xml`)**: Well-formed `<repository><directory_tree/><files><file path="...">` with safe CDATA escaping (ideal for Claude-style structured prompts).
  - **JSON (`json`)**: Machine-readable payload for agent pipelines and tool integrations.
- **Token Budgeting & Multi-Chunk Splitting (`--max-tokens N`)**:
  - Calibrated zero-dependency BPE token estimator for code and prose.
  - Splits large repositories cleanly into `chunk-01.md`, `chunk-02.md`, ... (even splitting single oversized files along line boundaries).
  - Built-in `--stats-only` mode with a formatted box-drawn summary and top-N token-heavy file ranking.

---

## Installation

### Option 1: Standalone Zipapp (Zero Install)

Download `ctxpack-v1.0.0.pyz` from [GitHub Releases](https://github.com/FrizenSQD/ctxpack/releases) and run it directly with Python 3.10+:

```bash
python ctxpack-v1.0.0.pyz --version
python ctxpack-v1.0.0.pyz . --stats-only
```

### Option 2: Install from Source (PEP 621)

```bash
git clone https://github.com/FrizenSQD/ctxpack.git
cd ctxpack
pip install .
ctxpack --version
```

### Option 3: Run Directly from Repository

```bash
PYTHONPATH=src python -m ctxpack . --stats-only
```

---

## Usage Examples

### 1. Audit Repository Token Budget (`--stats-only`)

```bash
ctxpack . --stats-only
```

### 2. Pack Compressed AST Skeleton as XML for an AI Agent

```bash
ctxpack . --skeleton --format xml --output context.xml
```

### 3. Split a Large Codebase into 32k-Token Chunks

```bash
ctxpack ./my-service --max-tokens 32000 --output ./chunks
# Writes: ./chunks/chunk-01.md, ./chunks/chunk-02.md, ...
```

### 4. Filter by Glob and Pipe JSON into Tooling

```bash
ctxpack . --format json --include "src/**" --exclude "*.test.ts" --quiet | jq '.summary'
```

### CLI Reference

| Flag | Default | Description |
| --- | --- | --- |
| `path` | `.` | Repository directory or single file to pack |
| `-f, --format {md,xml,json}` | `md` | Output serialization format |
| `-s, --skeleton` | off | Compress supported languages to AST/signature skeletons |
| `-m, --max-tokens N` | unlimited | Split packed context into token-bounded chunks |
| `-o, --output PATH` | stdout | Output file path or directory for multi-chunk output |
| `-i, --include GLOB` | all | Include only files matching glob (repeatable) |
| `-e, --exclude GLOB` | none | Exclude matching files/directories (repeatable) |
| `--redact-secrets` / `--no-redact` | redact on | Enable or disable automatic secret redaction |
| `--stats-only` | off | Show summary & top-files token table without file contents |
| `--top-files N` | `10` | Number of largest files shown in the summary table |
| `--max-file-size BYTES` | `1048576` | Skip individual files exceeding size limit (1 MiB) |
| `--no-gitignore` | off | Ignore `.gitignore` / `.ctxpackignore` rules |
| `-q, --quiet` | off | Suppress summary table output |
| `-V, --version` | — | Print version and exit |

---

## Architecture

```text
src/ctxpack/
├── __init__.py   # Package version and public Python API exports
├── __main__.py   # `python -m ctxpack` entrypoint
├── cli.py        # Argparse CLI, summary table renderer (UTF-8 + ASCII fallback)
├── ignore.py     # Nested .gitignore compiler, binary detector, deterministic walker
├── secrets.py    # Provider regexes + Shannon entropy secret scanner & redactor
├── skeleton.py   # Python AST skeletonizer + JS/TS/Go/Rust/Java/C++ extractors
├── tokens.py     # BPE-calibrated code/prose token estimator & file ranker
└── packer.py     # Directory tree builder, MD/XML/JSON formatters, chunking engine
```

### Processing Pipeline

1. **Walk & Filter (`ignore.py`)**: Deterministic sorted traversal applying default excludes, nested `.gitignore` rules, `--include`/`--exclude` globs, size caps, and binary checks.
2. **Redact Secrets (`secrets.py`)**: Scans normalized UTF-8 file text and masks provider tokens, PEM keys, credentialed URIs, and high-entropy assignments.
3. **Skeletonize (`skeleton.py`)**: When `--skeleton` is active, compresses supported source files into structural skeletons while keeping config/docs verbatim.
4. **Budget & Pack (`tokens.py`, `packer.py`)**: Builds the directory tree, allocates files across token-bounded chunks (splitting oversized files along line boundaries), and emits Markdown, XML, or JSON.

---

## Running Tests & Building the Zipapp

```bash
# Run the full unittest suite (Linux/macOS)
PYTHONPATH=src python -m unittest discover -s tests -v

# Run the full unittest suite (Windows PowerShell)
$env:PYTHONPATH="src"; python -m unittest discover -s tests -v

# Build self-contained runnable zipapp
python scripts/build_zipapp.py --output release-artifacts/ctxpack-v1.0.0.pyz
python release-artifacts/ctxpack-v1.0.0.pyz --version
```

---

## License

MIT License — Copyright (c) 2026 [Timur Tugarin](https://github.com/FrizenSQD). See [LICENSE](LICENSE) for details.
