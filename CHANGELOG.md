# Changelog

All notable changes to `ctxpack` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-06

### Added
- **Smart repository walker (`ctxpack.ignore`)**: Deterministic cross-platform file discovery honoring nested `.gitignore` and `.ctxpackignore` rules (comments, negations `!`, anchored paths, directory-only rules, `**` globs), automatic binary detection (extension list + null-byte & UTF-8 heuristics), sensible defaults for build/VCS/lockfile exclusions, and custom `--include` / `--exclude` globs.
- **AST & brace-aware skeleton compressor (`ctxpack.skeleton`)**: Python `ast`-based skeleton extraction preserving module/class/function docstrings, imports, decorators, type annotations, constants, and signatures; plus brace-aware structural extractors for JavaScript/TypeScript, Go, Rust, Java, and C/C++ to reduce token usage by 70-85%.
- **Automatic secret scanner & redactor (`ctxpack.secrets`)**: Enabled by default (`--redact-secrets`, opt-out via `--no-redact`) to detect and mask OpenAI, Anthropic, GitHub, AWS, Stripe, Slack, Google API keys, JWTs, PEM private keys, credentialed URIs, and high-entropy `API_KEY=` / `SECRET=` assignments with Shannon entropy filtering and per-rule counts.
- **Token budget estimator & file ranking (`ctxpack.tokens`)**: Zero-dependency BPE-calibrated estimator for code and prose with top-N largest files budget breakdown.
- **Multi-format packer & chunking engine (`ctxpack.packer`)**: Deterministic ASCII/Unicode directory tree generation, Markdown (collision-safe backtick fences), well-formed XML (`<repository><file path="...">` with CDATA escaping), and JSON output, plus `--max-tokens N` automatic multi-chunk splitting (`chunk-01.md`, `chunk-02.md`, etc.) with line-boundary splitting for oversized files.
- **CLI & packaging (`ctxpack.cli`, `scripts/build_zipapp.py`)**: Full `argparse` CLI with formatted box-drawn summary tables (Unicode with automatic ASCII fallback on narrow consoles), `--stats-only` mode, self-exclusion of `--output` paths inside the target repo, PEP 621 `pyproject.toml`, and self-contained `.pyz` zipapp packaging.
- **Automated testing & CI**: 50 unit and integration tests under `tests/` and GitHub Actions workflow covering Linux and Windows across Python 3.12 and 3.13.
