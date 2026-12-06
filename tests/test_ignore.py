"""Tests for .gitignore matching, binary detection, globs, and repository walking."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ctxpack.ignore import (
    is_binary_file,
    is_ignored_by_rules,
    parse_gitignore_lines,
    walk_repository,
)


class TestGitIgnoreRules(unittest.TestCase):
    def test_basic_patterns_and_comments(self) -> None:
        rules = parse_gitignore_lines(
            [
                "# comment line",
                "",
                "*.log",
                "temp/",
                "/root_only.txt",
            ]
        )
        self.assertTrue(is_ignored_by_rules("app.log", is_dir=False, rules=rules))
        self.assertTrue(is_ignored_by_rules("dir/app.log", is_dir=False, rules=rules))
        self.assertTrue(is_ignored_by_rules("temp", is_dir=True, rules=rules))
        self.assertTrue(is_ignored_by_rules("temp/cache.txt", is_dir=False, rules=rules))
        # Directory-only rule must not match a regular file with the same name.
        self.assertFalse(is_ignored_by_rules("temp", is_dir=False, rules=rules))
        # Anchored rule matches only at base root.
        self.assertTrue(is_ignored_by_rules("root_only.txt", is_dir=False, rules=rules))
        self.assertFalse(is_ignored_by_rules("sub/root_only.txt", is_dir=False, rules=rules))

    def test_negation_overrides_prior_ignore(self) -> None:
        rules = parse_gitignore_lines(
            [
                "*.log",
                "!important.log",
            ]
        )
        self.assertTrue(is_ignored_by_rules("debug.log", is_dir=False, rules=rules))
        self.assertFalse(is_ignored_by_rules("important.log", is_dir=False, rules=rules))
        self.assertFalse(is_ignored_by_rules("sub/important.log", is_dir=False, rules=rules))

    def test_double_star_glob_patterns(self) -> None:
        rules = parse_gitignore_lines(
            [
                "**/generated/*.py",
                "docs/**/drafts/**",
            ]
        )
        self.assertTrue(is_ignored_by_rules("generated/schema.py", is_dir=False, rules=rules))
        self.assertTrue(is_ignored_by_rules("pkg/generated/schema.py", is_dir=False, rules=rules))
        self.assertFalse(is_ignored_by_rules("pkg/generated/schema.txt", is_dir=False, rules=rules))
        self.assertTrue(is_ignored_by_rules("docs/v1/drafts/spec.md", is_dir=False, rules=rules))


class TestBinaryDetection(unittest.TestCase):
    def test_null_byte_detected_as_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "data.dat"
            p.write_bytes(b"HEADER\x00\x01\x02PAYLOAD")
            self.assertTrue(is_binary_file(p))

    def test_extension_detected_as_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "logo.png"
            p.write_bytes(b"not even real png bytes")
            self.assertTrue(is_binary_file(p))

    def test_utf8_multilingual_text_not_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "notes.md"
            p.write_text("# Привет мир\n日本語テキスト and emoji 🚀\n", encoding="utf-8")
            self.assertFalse(is_binary_file(p))

    def test_empty_file_not_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "__init__.py"
            p.write_bytes(b"")
            self.assertFalse(is_binary_file(p))


class TestWalkRepository(unittest.TestCase):
    def test_respects_gitignore_defaults_and_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("*.log\nsecret_dir/\n!keep.log\n", encoding="utf-8")
            (root / "main.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "debug.log").write_text("noise\n", encoding="utf-8")
            (root / "keep.log").write_text("important\n", encoding="utf-8")
            (root / "package-lock.json").write_text("{}\n", encoding="utf-8")
            (root / "bundle.min.js").write_text("var a=1;\n", encoding="utf-8")
            (root / "binary.bin").write_bytes(b"\x00\xff\x01\x02")
            (root / "secret_dir").mkdir()
            (root / "secret_dir" / "notes.txt").write_text("hidden\n", encoding="utf-8")
            (root / "node_modules" / "pkg").mkdir(parents=True)
            (root / "node_modules" / "pkg" / "index.js").write_text("export {};\n", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")

            res = walk_repository(root)
            rel_paths = [f.rel_path for f in res.files]
            self.assertIn("main.py", rel_paths)
            self.assertIn("keep.log", rel_paths)
            self.assertNotIn("debug.log", rel_paths)
            self.assertNotIn("package-lock.json", rel_paths)
            self.assertNotIn("bundle.min.js", rel_paths)
            self.assertNotIn("binary.bin", rel_paths)
            self.assertNotIn("secret_dir/notes.txt", rel_paths)
            self.assertNotIn("node_modules/pkg/index.js", rel_paths)
            self.assertNotIn(".git/config", rel_paths)
            self.assertGreaterEqual(res.skipped_binary, 1)
            self.assertGreaterEqual(res.skipped_ignored, 4)

    def test_nested_gitignore_scoping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            (root / "a" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
            (root / "a" / "skip.tmp").write_text("x", encoding="utf-8")
            (root / "b" / "stay.tmp").write_text("y", encoding="utf-8")

            res = walk_repository(root)
            rel_paths = [f.rel_path for f in res.files]
            self.assertNotIn("a/skip.tmp", rel_paths)
            self.assertIn("b/stay.tmp", rel_paths)

    def test_include_exclude_and_max_file_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            (root / "src" / "readme.md").write_text("# Doc\n", encoding="utf-8")
            (root / "src" / "huge.py").write_text("a = 1\n" * 500, encoding="utf-8")
            (root / "tests" / "test_app.py").write_text("assert True\n", encoding="utf-8")

            res = walk_repository(
                root,
                include=["*.py"],
                exclude=["tests/**"],
                max_file_size=200,
            )
            rel_paths = [f.rel_path for f in res.files]
            self.assertEqual(rel_paths, ["src/app.py"])
            self.assertEqual(res.skipped_large, 1)

    def test_single_file_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "solo.py"
            target.write_text("def hi(): return 42\n", encoding="utf-8")
            res = walk_repository(target)
            self.assertEqual(len(res.files), 1)
            self.assertEqual(res.files[0].rel_path, "solo.py")


if __name__ == "__main__":
    unittest.main()
