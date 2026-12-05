"""Wave 1 Software Engineering Tools: code_search, code_patch_diff, code_run_tests."""

from __future__ import annotations

import asyncio
import fnmatch
import os
from pathlib import Path
import re
import shlex
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "bin", "obj", "dist", ".pytest_cache"}
_ALLOWED_TEST_PREFIXES = (
    ("pytest",),
    ("python", "-m", "pytest"),
    ("dotnet", "test"),
    ("npm", "test"),
    ("npx", "vitest"),
    ("npx", "jest"),
)


def _resolve_target(raw_path: str, workspace_root: Path, unrestricted: bool) -> Path:
    p = Path(raw_path)
    resolved = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
    if not unrestricted:
        ws = workspace_root.resolve()
        if resolved != ws and ws not in resolved.parents:
            raise ValueError(f"Path '{resolved}' is outside workspace '{ws}'.")
    return resolved


class CodeSearchArgs(BaseModel):
    pattern: str = Field(..., min_length=1, description="Regex or plain text pattern to search")
    path: str = Field(default=".", description="Directory or file path to search")
    file_glob: str = Field(default="*", description="Filename glob filter (e.g. '*.py', '*.cs')")
    max_results: int = Field(default=40, ge=1, le=200)


class CodeSearchTool(BaseTool):
    name = "code_search"
    description = "Search source files for a regex or symbol pattern with file/line matches."
    risk_level = RiskLevel.SAFE
    category = "05 Software Engineering"
    args_schema = CodeSearchArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        pattern: str,
        path: str = ".",
        file_glob: str = "*",
        max_results: int = 40,
        **kwargs: Any,
    ) -> dict[str, Any]:
        target = _resolve_target(path, self.workspace_root, self.allow_unrestricted)
        if not target.exists():
            raise FileNotFoundError(f"Search path does not exist: {target}")
        try:
            regex = re.compile(pattern)
        except re.error:
            regex = re.compile(re.escape(pattern))

        matches: list[dict[str, Any]] = []
        files_to_scan: list[Path] = []
        if target.is_file():
            files_to_scan.append(target)
        else:
            for root, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
                for fname in files:
                    if fnmatch.fnmatch(fname, file_glob):
                        files_to_scan.append(Path(root) / fname)

        for fp in files_to_scan:
            if len(matches) >= max_results:
                break
            try:
                if fp.stat().st_size > 1_000_000:
                    continue
                text = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    matches.append({
                        "file": str(fp),
                        "line": idx,
                        "text": line.strip()[:200],
                    })
                    if len(matches) >= max_results:
                        break

        return {"pattern": pattern, "count": len(matches), "matches": matches}


class CodePatchDiffArgs(BaseModel):
    path: str = Field(..., min_length=1, description="Target source file path")
    old_text: str = Field(..., min_length=1, description="Exact existing text block to replace")
    new_text: str = Field(..., description="Replacement text block")


class CodePatchDiffTool(BaseTool):
    name = "code_patch_diff"
    description = "Apply a deterministic unique search-and-replace patch to a source file."
    risk_level = RiskLevel.CONTROLLED
    category = "05 Software Engineering"
    args_schema = CodePatchDiffArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, path: str, old_text: str, new_text: str, **kwargs: Any) -> dict[str, Any]:
        target = _resolve_target(path, self.workspace_root, self.allow_unrestricted)
        if not target.is_file():
            raise FileNotFoundError(f"Target file does not exist: {target}")

        original = target.read_text(encoding="utf-8")
        occurrences = original.count(old_text)
        if occurrences == 0:
            raise ValueError(f"old_text was not found in {target}")
        if occurrences > 1:
            raise ValueError(f"old_text matched {occurrences} times in {target}; include more context to make it unique.")

        updated = original.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        return {
            "path": str(target),
            "patched": True,
            "removed_lines": old_text.count("\n") + 1,
            "added_lines": new_text.count("\n") + 1,
        }


class CodeRunTestsArgs(BaseModel):
    command: str = Field(default="python -m pytest -q", description="Allowlisted test command (pytest, dotnet test, npm test)")
    working_dir: str = Field(default=".", description="Repository or project directory")
    timeout_seconds: int = Field(default=60, ge=5, le=300)


class CodeRunTestsTool(BaseTool):
    name = "code_run_tests"
    description = "Execute an allowlisted test suite (pytest, dotnet test, npm test) and capture results."
    risk_level = RiskLevel.CONTROLLED
    category = "05 Software Engineering"
    args_schema = CodeRunTestsArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        command: str = "python -m pytest -q",
        working_dir: str = ".",
        timeout_seconds: int = 60,
        **kwargs: Any,
    ) -> dict[str, Any]:
        cwd = _resolve_target(working_dir, self.workspace_root, self.allow_unrestricted)
        if not cwd.is_dir():
            raise NotADirectoryError(f"Working directory does not exist: {cwd}")

        tokens = shlex.split(command, posix=(os.name != "nt"))
        if not tokens:
            raise ValueError("Test command cannot be empty.")

        lower_tokens = tuple(t.lower() for t in tokens)
        allowed = any(lower_tokens[: len(prefix)] == prefix for prefix in _ALLOWED_TEST_PREFIXES)
        if not allowed:
            raise ValueError(
                f"Test command '{tokens[0]}' is not in the allowlisted test runners "
                "(pytest, python -m pytest, dotnet test, npm test, npx vitest/jest)."
            )

        def _run_sync() -> tuple[int, str, str]:
            import subprocess
            proc = subprocess.run(
                tokens,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            return proc.returncode, proc.stdout, proc.stderr

        rc, out, err = await asyncio.to_thread(_run_sync)
        return {
            "command": command,
            "working_dir": str(cwd),
            "exit_code": rc,
            "passed": rc == 0,
            "stdout": out[-4000:],
            "stderr": err[-2000:],
        }


def register_code_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools = [
        CodeSearchTool(workspace_root, allow_unrestricted),
        CodePatchDiffTool(workspace_root, allow_unrestricted),
        CodeRunTestsTool(workspace_root, allow_unrestricted),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
