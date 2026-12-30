"""Trusted capability boundaries and timing for all workflow roles."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter

from .frontmatter import parse_frontmatter

# Profiles can only narrow the built-in capability bounds.
ROLE_LIMITS = {
    "planner": {"inspect", "plan", "choose_parent", "decide"},
    "executor": {
        "prepare",
        "generate",
        "repair",
        "solve",
        "files",
        "run_python",
        "shell",
        "delegate",
        "mcp",
    },
    "verifier": {"verify", "assess", "compute"},
    "reviewer": {"review", "select"},
    "memory": {"retrieve", "summarize", "checkpoint", "evolve"},
}


@dataclass
class RoleRuntime:
    profiles: Path = field(default_factory=lambda: Path(__file__).with_name("roles"))
    trace: list = field(default_factory=list)

    def __post_init__(self):
        self.roles = {}
        for role, limit in ROLE_LIMITS.items():
            profile = parse_frontmatter((self.profiles / f"{role}.md").read_text(encoding="utf-8-sig"))
            if profile.meta.get("name") != role:
                raise ValueError("角色文件名与身份不一致")
            allowed = {s.strip() for s in profile.meta.get("tools", "").split(",") if s.strip()}
            if not allowed <= limit or not allowed:
                raise PermissionError(f"非法工具范围 {role}")
            self.roles[role] = {"tools": allowed, "instruction": profile.body.strip()}

    def describe(self):
        return {
            role: {"instruction": spec["instruction"], "tools": sorted(spec["tools"])}
            for role, spec in self.roles.items()
        }

    def call(self, role: str, name: str, tool: Callable, *args, **kwargs):
        with self.audit(role, name):
            return tool(*args, **kwargs)

    @contextmanager
    def audit(self, role, name):
        start = perf_counter()
        ok = False
        try:
            if name not in self.roles.get(role, {}).get("tools", set()):
                raise PermissionError(f"{role} 无权执行 {name}")
            yield
            ok = True
        finally:
            self.trace.append(
                {"role": role, "tool": name, "ok": ok, "ms": round((perf_counter() - start) * 1000, 2)}
            )
