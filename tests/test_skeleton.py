"""Tests for Python AST and multi-language brace-aware code skeletonization."""

from __future__ import annotations

import ast
import unittest

from ctxpack.skeleton import detect_language, skeletonize_source


class TestPythonSkeleton(unittest.TestCase):
    def test_extracts_imports_classes_decorators_signatures_and_docstrings(self) -> None:
        source = '''"""Payment gateway client module."""

from __future__ import annotations
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from http.client import HTTPConnection

DEFAULT_TIMEOUT: int = 30
HUGE_TABLE = {"k" + str(i): i * 100 for i in range(50)}


@dataclass(frozen=True)
class ChargeRequest:
    """Immutable charge payload."""

    amount_cents: int
    currency: str = "USD"

    @property
    def is_valid(self) -> bool:
        """Check whether amount is positive."""
        if self.amount_cents <= 0:
            return False
        if len(self.currency) != 3:
            return False
        return True

    async def send(self, endpoint: str, retries: int = 3) -> dict[str, str]:
        """Dispatch request over HTTP with retries."""
        attempt = 0
        while attempt < retries:
            payload = json.dumps({"amount": self.amount_cents, "currency": self.currency})
            if payload:
                return {"status": "ok", "endpoint": endpoint}
            attempt += 1
        raise RuntimeError("unreachable")


def format_receipt(order_id: str, total: float) -> str:
    header = f"ORDER #{order_id}"
    body = f"TOTAL: {total:.2f}"
    footer = "THANK YOU"
    lines = [header, "-" * 20, body, "-" * 20, footer]
    return "\\n".join(lines)
'''
        res = skeletonize_source(source, "payments/client.py")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "python")

        # Must remain syntactically valid Python!
        ast.parse(res.content)

        # Imports, docstrings, decorators, signatures preserved
        self.assertIn('"""Payment gateway client module."""', res.content)
        self.assertIn("from dataclasses import dataclass", res.content)
        self.assertIn("if TYPE_CHECKING:", res.content)
        self.assertIn("DEFAULT_TIMEOUT: int = 30", res.content)
        self.assertIn("@dataclass(frozen=True)", res.content)
        self.assertIn("class ChargeRequest:", res.content)
        self.assertIn("@property", res.content)
        self.assertIn("def is_valid(self) -> bool:", res.content)
        self.assertIn("async def send(self, endpoint: str, retries: int=3) -> dict[str, str]:", res.content)
        self.assertIn("def format_receipt(order_id: str, total: float) -> str: ...", res.content)

        # Implementation bodies stripped
        self.assertNotIn("while attempt < retries:", res.content)
        self.assertNotIn("THANK YOU", res.content)
        self.assertGreater(res.saved_ratio, 0.25)

    def test_python_syntax_error_falls_back_cleanly(self) -> None:
        broken = "def broken(:\n    pass\n"
        res = skeletonize_source(broken, "broken.py")
        self.assertFalse(res.skeletonized)
        self.assertEqual(res.content, broken)


class TestMultiLanguageSkeleton(unittest.TestCase):
    def test_typescript_skeleton(self) -> None:
        ts_code = """import { Request, Response } from "express";

export interface UserProfile {
  id: string;
  email: string;
  roles: string[];
}

/**
 * Service handling user lifecycle operations.
 */
export class UserService {
  private readonly apiUrl: string;

  constructor(apiUrl: string) {
    this.apiUrl = apiUrl;
    console.log("initialized", apiUrl);
  }

  public async fetchUser(id: string): Promise<UserProfile> {
    const res = await fetch(`${this.apiUrl}/users/${id}`);
    if (!res.ok) {
      throw new Error("Failed to fetch user");
    }
    const data = await res.json();
    return data as UserProfile;
  }
}

export async function healthCheck(req: Request, res: Response): Promise<void> {
  const uptime = process.uptime();
  res.status(200).json({ ok: true, uptime });
}
"""
        res = skeletonize_source(ts_code, "src/users.ts")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "typescript")
        self.assertIn('import { Request, Response } from "express";', res.content)
        self.assertIn("export interface UserProfile {", res.content)
        self.assertIn("email: string;", res.content)
        self.assertIn("export class UserService {", res.content)
        self.assertIn("public async fetchUser(id: string): Promise<UserProfile> { /* ... */ }", res.content)
        self.assertIn("export async function healthCheck(req: Request, res: Response): Promise<void> { /* ... */ }", res.content)
        self.assertNotIn("Failed to fetch user", res.content)
        self.assertNotIn("process.uptime()", res.content)

    def test_go_skeleton(self) -> None:
        go_code = """package server

import (
\t"context"
\t"fmt"
)

// Config holds server startup parameters.
type Config struct {
\tHost string
\tPort int
}

type Handler interface {
\tServe(ctx context.Context) error
}

// Start boots the HTTP listener.
func (c *Config) Start(ctx context.Context) error {
\taddr := fmt.Sprintf("%s:%d", c.Host, c.Port)
\tif c.Port <= 0 {
\t\treturn fmt.Errorf("invalid port: %d", c.Port)
\t}
\tfmt.Println("listening on", addr)
\t<-ctx.Done()
\treturn ctx.Err()
}
"""
        res = skeletonize_source(go_code, "pkg/server.go")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "go")
        self.assertIn("package server", res.content)
        self.assertIn('"context"', res.content)
        self.assertIn("type Config struct {", res.content)
        self.assertIn("Port int", res.content)
        self.assertIn("type Handler interface {", res.content)
        self.assertIn("func (c *Config) Start(ctx context.Context) error { /* ... */ }", res.content)
        self.assertNotIn("listening on", res.content)

    def test_rust_skeleton(self) -> None:
        rs_code = """use std::collections::HashMap;

/// In-memory key-value store.
#[derive(Debug, Default)]
pub struct Store {
    entries: HashMap<String, String>,
}

impl Store {
    /// Insert a key-value pair and return the previous value.
    pub fn put(&mut self, key: String, value: String) -> Option<String> {
        let normalized = key.trim().to_lowercase();
        let prev = self.entries.insert(normalized, value);
        prev
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }
}
"""
        res = skeletonize_source(rs_code, "src/store.rs")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "rust")
        self.assertIn("use std::collections::HashMap;", res.content)
        self.assertIn("#[derive(Debug, Default)]", res.content)
        self.assertIn("pub struct Store {", res.content)
        self.assertIn("entries: HashMap<String, String>,", res.content)
        self.assertIn("impl Store {", res.content)
        self.assertIn("pub fn put(&mut self, key: String, value: String) -> Option<String> { /* ... */ }", res.content)
        self.assertNotIn("key.trim().to_lowercase()", res.content)

    def test_java_skeleton(self) -> None:
        java_code = """package com.example.auth;

import java.time.Instant;

public class TokenValidator {
    private final String issuer;

    public TokenValidator(String issuer) {
        this.issuer = issuer;
    }

    public boolean isExpired(Instant exp) {
        Instant now = Instant.now();
        return exp.isBefore(now);
    }
}
"""
        res = skeletonize_source(java_code, "TokenValidator.java")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "java")
        self.assertIn("package com.example.auth;", res.content)
        self.assertIn("public class TokenValidator {", res.content)
        self.assertIn("private final String issuer;", res.content)
        self.assertIn("public boolean isExpired(Instant exp) { /* ... */ }", res.content)
        self.assertNotIn("Instant.now()", res.content)

    def test_cpp_skeleton(self) -> None:
        cpp_code = """#include <vector>
#include <string>

namespace metrics {

class Counter {
public:
    void add(int delta) {
        value_ += delta;
        history_.push_back(value_);
    }

    int current() const {
        return value_;
    }

private:
    int value_ = 0;
    std::vector<int> history_;
};

int sum_all(const std::vector<int>& values) {
    int total = 0;
    for (int v : values) {
        total += v;
    }
    return total;
}

}
"""
        res = skeletonize_source(cpp_code, "include/counter.hpp")
        self.assertTrue(res.skeletonized)
        self.assertEqual(res.language, "cpp")
        self.assertIn("#include <vector>", res.content)
        self.assertIn("class Counter {", res.content)
        self.assertIn("void add(int delta) { /* ... */ }", res.content)
        self.assertIn("int sum_all(const std::vector<int>& values) { /* ... */ }", res.content)
        self.assertNotIn("history_.push_back", res.content)
        self.assertNotIn("total += v", res.content)

    def test_unsupported_language_unchanged(self) -> None:
        md = "# Title\n\nParagraph text.\n"
        res = skeletonize_source(md, "README.md")
        self.assertFalse(res.skeletonized)
        self.assertEqual(res.content, md)
        self.assertEqual(detect_language("Dockerfile"), "dockerfile")
        self.assertEqual(detect_language("Makefile"), "makefile")


if __name__ == "__main__":
    unittest.main()
