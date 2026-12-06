"""ctxpack: Smart repository context packer for AI coding agents & LLMs."""

from __future__ import annotations

__version__ = "1.0.0"

from .ignore import WalkResult, WalkedFile, is_binary_file, walk_repository
from .packer import (
    OutputFormat,
    PackChunk,
    PackOptions,
    PackResult,
    PackedFile,
    build_directory_tree,
    pack_repository,
    write_pack_output,
)
from .secrets import RedactionResult, SecretFinding, redact_secrets, shannon_entropy
from .skeleton import SkeletonResult, detect_language, skeletonize_source
from .tokens import FileTokenInfo, estimate_tokens, rank_files

__all__ = [
    "__version__",
    "FileTokenInfo",
    "OutputFormat",
    "PackChunk",
    "PackOptions",
    "PackResult",
    "PackedFile",
    "RedactionResult",
    "SecretFinding",
    "SkeletonResult",
    "WalkResult",
    "WalkedFile",
    "build_directory_tree",
    "detect_language",
    "estimate_tokens",
    "is_binary_file",
    "pack_repository",
    "rank_files",
    "redact_secrets",
    "shannon_entropy",
    "skeletonize_source",
    "walk_repository",
    "write_pack_output",
]
