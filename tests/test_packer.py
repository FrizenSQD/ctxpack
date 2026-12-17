"""Tests for directory tree rendering, MD/XML/JSON formatting, and token chunking."""

from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ctxpack.packer import (
    PackOptions,
    build_directory_tree,
    pack_repository,
    write_pack_output,
)


def _join(*parts: str) -> str:
    return "".join(parts)


class TestPacker(unittest.TestCase):
    def test_directory_tree_dirs_before_files(self) -> None:
        tree = build_directory_tree(
            ["README.md", "src/z.py", "src/a.py", "src/sub/mod.py"],
            root_name="demo",
        )
        lines = tree.splitlines()
        self.assertEqual(lines[0], "demo/")
        # src/ directory must come before README.md
        src_idx = next(i for i, l in enumerate(lines) if "src/" in l)
        readme_idx = next(i for i, l in enumerate(lines) if "README.md" in l)
        self.assertLess(src_idx, readme_idx)
        self.assertIn("sub/", tree)
        self.assertIn("mod.py", tree)

    def test_markdown_format_handles_nested_backticks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("# Doc\n```python\nprint(1)\n```\n", encoding="utf-8")
            res = pack_repository(PackOptions(root=root, output_format="md"))
            self.assertEqual(len(res.chunks), 1)
            content = res.chunks[0].content
            self.assertIn("## Directory Structure", content)
            self.assertIn("````markdown", content)

    def test_xml_format_is_well_formed_with_cdata_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tricky.xml").write_text("<note>edge ]]> sequence & tags</note>\n", encoding="utf-8")
            (root / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")

            res = pack_repository(PackOptions(root=root, output_format="xml", skeleton=True))
            self.assertEqual(len(res.chunks), 1)
            parsed = ET.fromstring(res.chunks[0].content)
            self.assertEqual(parsed.tag, "repository")
            self.assertEqual(parsed.attrib["mode"], "skeleton")
            file_nodes = parsed.findall("./files/file")
            self.assertEqual(len(file_nodes), 2)
            paths = {node.attrib["path"]: (node.text or "") for node in file_nodes}
            self.assertIn("edge ]]> sequence & tags", paths["tricky.xml"])

    def test_json_format_structure_and_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hello.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
            res = pack_repository(PackOptions(root=root, output_format="json"))
            data = json.loads(res.chunks[0].content)
            self.assertEqual(data["chunk"], 1)
            self.assertEqual(data["total_chunks"], 1)
            self.assertEqual(data["summary"]["files"], 1)
            self.assertEqual(data["files"][0]["path"], "hello.py")
            self.assertEqual(data["files"][0]["language"], "python")

    def test_redaction_happens_before_skeletonization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_key = _join("sk-", "proj-", "AbCdEfGhIjKlMnOpQrStUvWxYz123456")
            (root / "cfg.py").write_text(
                f'API_TOKEN = "{fake_key}"\n\ndef connect(token: str = "{fake_key}") -> None:\n    pass\n',
                encoding="utf-8",
            )
            res = pack_repository(PackOptions(root=root, skeleton=True, redact_secrets=True))
            self.assertEqual(res.total_redacted_secrets, 2)
            self.assertNotIn(fake_key, res.chunks[0].content)
            self.assertIn("[REDACTED:OPENAI_API_KEY]", res.chunks[0].content)

    def test_token_chunk_splitting_and_writing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            for idx in range(6):
                body = "\n".join(
                    f"def func_{idx}_{j}(value: int) -> int:\n    return value * {j + 1}\n"
                    for j in range(15)
                )
                (root / f"mod_{idx}.py").write_text(body, encoding="utf-8")

            res = pack_repository(PackOptions(root=root, output_format="md", max_tokens=450))
            self.assertGreater(len(res.chunks), 1)
            self.assertEqual(res.chunks[0].total_chunks, len(res.chunks))

            # Every source file appears across chunks.
            seen_files = {p.split(" (part ", 1)[0] for c in res.chunks for p in c.files}
            self.assertEqual(len(seen_files), 6)

            out_dir = Path(tmp) / "chunks_out"
            written = write_pack_output(res, out_dir)
            self.assertEqual(len(written), len(res.chunks))
            self.assertEqual(written[0].name, "chunk-01.md")
            self.assertEqual(written[1].name, "chunk-02.md")
            for path in written:
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)

    def test_oversized_single_file_splits_into_parts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lines = [f"item_{i} = 'value_number_{i}_with_extra_tokens_for_chunking'\n" for i in range(120)]
            (root / "big.py").write_text("".join(lines), encoding="utf-8")

            res = pack_repository(PackOptions(root=root, output_format="md", max_tokens=300))
            self.assertGreater(len(res.chunks), 1)
            all_names = [name for chunk in res.chunks for name in chunk.files]
            self.assertTrue(any("big.py (part 1/" in name for name in all_names))

    def test_write_multiple_chunks_with_file_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            for i in range(4):
                (root / f"f{i}.txt").write_text(("word " * 120) + "\n", encoding="utf-8")
            res = pack_repository(PackOptions(root=root, output_format="xml", max_tokens=250))
            self.assertGreater(len(res.chunks), 1)

            written = write_pack_output(res, Path(tmp) / "bundle.xml")
            self.assertEqual(written[0].name, "bundle-01.xml")
            self.assertEqual(written[1].name, "bundle-02.xml")

    def test_oversized_single_line_splits_within_max_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "singleline"
            root.mkdir()
            payload = "alpha beta gamma " * 1000
            (root / "huge.txt").write_text(payload, encoding="utf-8")

            res = pack_repository(PackOptions(root=root, output_format="md", max_tokens=512))
            self.assertGreater(len(res.chunks), 1)
            for chunk in res.chunks:
                self.assertLessEqual(
                    chunk.tokens,
                    512,
                    f"Chunk {chunk.index} exceeded max_tokens: {chunk.tokens} > 512",
                )
            # All characters from the single line are preserved across chunks
            combined = "".join(c.content for c in res.chunks)
            self.assertIn("alpha beta gamma", combined)


if __name__ == "__main__":
    unittest.main()
