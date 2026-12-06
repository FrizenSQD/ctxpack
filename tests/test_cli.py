"""End-to-end CLI tests for ctxpack."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ctxpack.cli import main, render_summary_table
from ctxpack.packer import PackOptions, pack_repository


def _join(*parts: str) -> str:
    return "".join(parts)


class TestCLI(unittest.TestCase):
    def _create_sample_repo(self, root: Path) -> None:
        (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (root / "ignored.txt").write_text("must not appear\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "math_ops.py").write_text(
            '"""Math utilities."""\n\n'
            "def add(a: int, b: int) -> int:\n"
            '    """Return the sum of two numbers."""\n'
            "    intermediate = a + b\n"
            "    return intermediate\n",
            encoding="utf-8",
        )
        fake_gh = _join("ghp", "_", "1a2B3c4D5e6F7g8H9i0J1k2L3m4N5o6P")
        (root / "config.env").write_text(f"GITHUB_TOKEN={fake_gh}\n", encoding="utf-8")

    def test_stats_only_prints_summary_without_file_bodies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._create_sample_repo(repo)
            out, err = io.StringIO(), io.StringIO()
            code = main([str(repo), "--stats-only"], stdout=out, stderr=err)
            self.assertEqual(code, 0)
            summary = out.getvalue()
            self.assertIn("Repository Context Summary", summary)
            self.assertIn("Top 3 Files by Packed Tokens", summary)
            self.assertIn("1 redacted", summary)
            self.assertNotIn("intermediate = a + b", summary)

    def test_skeleton_xml_output_to_file_and_self_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._create_sample_repo(repo)
            out_file = repo / "packed.xml"

            out, err = io.StringIO(), io.StringIO()
            code = main(
                [str(repo), "--skeleton", "--format", "xml", "--output", str(out_file)],
                stdout=out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            self.assertTrue(out_file.is_file())

            parsed = ET.fromstring(out_file.read_text(encoding="utf-8"))
            self.assertEqual(parsed.attrib["mode"], "skeleton")
            self.assertEqual(parsed.attrib["redacted_secrets"], "1")
            xml_text = out_file.read_text(encoding="utf-8")
            self.assertIn("[REDACTED:GITHUB_TOKEN]", xml_text)
            self.assertNotIn("intermediate = a + b", xml_text)

            # Re-running with the same --output inside repo must not pack packed.xml itself.
            out2, err2 = io.StringIO(), io.StringIO()
            code2 = main(
                [str(repo), "--skeleton", "--format", "xml", "--output", str(out_file)],
                stdout=out2,
                stderr=err2,
            )
            self.assertEqual(code2, 0)
            parsed2 = ET.fromstring(out_file.read_text(encoding="utf-8"))
            file_paths = [el.attrib["path"] for el in parsed2.findall("./files/file")]
            self.assertNotIn("packed.xml", file_paths)

    def test_no_redact_flag_disables_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._create_sample_repo(repo)
            out, err = io.StringIO(), io.StringIO()
            code = main(
                [str(repo), "--format", "json", "--no-redact", "--quiet"],
                stdout=out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), "")
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["summary"]["redacted_secrets"], 0)
            env_file = next(f for f in payload["files"] if f["path"] == "config.env")
            self.assertNotIn("[REDACTED:", env_file["content"])

    def test_include_and_exclude_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._create_sample_repo(repo)
            out, err = io.StringIO(), io.StringIO()
            code = main(
                [str(repo), "--format", "json", "--include", "*.py", "--quiet"],
                stdout=out,
                stderr=err,
            )
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual([f["path"] for f in payload["files"]], ["src/math_ops.py"])

    def test_invalid_arguments_and_missing_path_return_exit_code_2(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        code = main(["/nonexistent/path/ctxpack_missing_dir"], stdout=out, stderr=err)
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err.getvalue())

        out2, err2 = io.StringIO(), io.StringIO()
        code2 = main([".", "--max-tokens", "0"], stdout=out2, stderr=err2)
        self.assertEqual(code2, 2)
        self.assertIn("--max-tokens", err2.getvalue())

    def test_ascii_summary_table_contains_only_ascii(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self._create_sample_repo(repo)
            result = pack_repository(PackOptions(root=repo, skeleton=True))
            ascii_table = render_summary_table(result, top_n=5, use_unicode=False)
            self.assertTrue(ascii_table.isascii())
            self.assertIn("+---", ascii_table)
            self.assertIn("src/math_ops.py", ascii_table)


if __name__ == "__main__":
    unittest.main()
