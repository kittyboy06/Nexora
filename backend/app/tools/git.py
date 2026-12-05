"""Wave 1 Git & Repository Intelligence Tools."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


def _resolve_repo(repo_dir: str, workspace_root: Path, unrestricted: bool) -> Path:
    p = Path(repo_dir)
    resolved = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
    if not unrestricted:
        ws = workspace_root.resolve()
        if resolved != ws and ws not in resolved.parents:
            raise ValueError(f"Repository path '{resolved}' is outside workspace '{ws}'.")
    if not resolved.is_dir():
        raise NotADirectoryError(f"Repository directory does not exist: {resolved}")
    return resolved


async def _run_git(args: list[str], cwd: Path, timeout: int = 20) -> tuple[int, str, str]:
    def _exec() -> tuple[int, str, str]:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr

    return await asyncio.to_thread(_exec)


class GitStatusArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")


class GitStatusTool(BaseTool):
    name = "git_status"
    description = "Inspect current git branch and working tree status."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitStatusArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, repo_dir: str = ".", **kwargs: Any) -> dict[str, Any]:
        cwd = _resolve_repo(repo_dir, self.workspace_root, self.allow_unrestricted)
        rc, out, err = await _run_git(["status", "--short", "--branch"], cwd)
        if rc != 0:
            raise RuntimeError(f"git status failed: {err.strip() or out.strip()}")
        return {"repo_dir": str(cwd), "status": out.strip()}


class GitDiffArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")
    staged: bool = Field(default=False, description="Show staged diff (--cached)")
    path: Optional[str] = Field(default=None, description="Optional relative file filter")


class GitDiffTool(BaseTool):
    name = "git_diff"
    description = "Inspect git diff for unstaged or staged changes."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitDiffArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        repo_dir: str = ".",
        staged: bool = False,
        path: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        cwd = _resolve_repo(repo_dir, self.workspace_root, self.allow_unrestricted)
        cmd = ["diff", "--stat"]
        if staged:
            cmd.append("--cached")
        if path:
            cmd.extend(["--", path])
        rc, stat_out, err = await _run_git(cmd, cwd)
        if rc != 0:
            raise RuntimeError(f"git diff failed: {err.strip()}")
        full_cmd = ["diff"] + (["--cached"] if staged else []) + (["--", path] if path else [])
        _, diff_out, _ = await _run_git(full_cmd, cwd)
        return {"repo_dir": str(cwd), "stat": stat_out.strip(), "diff": diff_out[:6000]}


class GitLogArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")
    limit: int = Field(default=15, ge=1, le=50)


class GitLogTool(BaseTool):
    name = "git_log"
    description = "Show recent git commit history."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitLogArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(self, repo_dir: str = ".", limit: int = 15, **kwargs: Any) -> dict[str, Any]:
        cwd = _resolve_repo(repo_dir, self.workspace_root, self.allow_unrestricted)
        rc, out, err = await _run_git(["log", f"-n{limit}", "--oneline"], cwd)
        if rc != 0:
            raise RuntimeError(f"git log failed: {err.strip()}")
        commits = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return {"repo_dir": str(cwd), "count": len(commits), "commits": commits}


class GitBranchCommitArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")
    message: str = Field(..., min_length=1, description="Commit message")
    branch: Optional[str] = Field(default=None, description="Optional new/existing branch to switch to")
    stage_all: bool = Field(default=False, description="Stage all tracked/untracked changes before commit")


class GitBranchCommitTool(BaseTool):
    name = "git_branch_commit"
    description = "Create/switch a git branch and commit staged or all changes."
    risk_level = RiskLevel.SENSITIVE
    category = "07 Git & Repo"
    args_schema = GitBranchCommitArgs

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True):
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    async def execute(
        self,
        message: str,
        repo_dir: str = ".",
        branch: Optional[str] = None,
        stage_all: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        cwd = _resolve_repo(repo_dir, self.workspace_root, self.allow_unrestricted)
        if branch:
            rc, _, err = await _run_git(["checkout", "-B", branch], cwd)
            if rc != 0:
                raise RuntimeError(f"git checkout failed: {err.strip()}")
        if stage_all:
            rc, _, err = await _run_git(["add", "-A"], cwd)
            if rc != 0:
                raise RuntimeError(f"git add failed: {err.strip()}")
        rc, out, err = await _run_git(["commit", "-m", message], cwd)
        if rc != 0:
            raise RuntimeError(f"git commit failed: {err.strip() or out.strip()}")
        return {"repo_dir": str(cwd), "branch": branch, "output": out.strip()}


def register_git_tools(
    registry: ToolRegistry,
    workspace_root: Path,
    allow_unrestricted: bool = True,
) -> list[str]:
    tools = [
        GitStatusTool(workspace_root, allow_unrestricted),
        GitDiffTool(workspace_root, allow_unrestricted),
        GitLogTool(workspace_root, allow_unrestricted),
        GitBranchCommitTool(workspace_root, allow_unrestricted),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
