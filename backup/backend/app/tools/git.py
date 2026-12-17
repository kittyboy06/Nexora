"""Wave 1 Git & Repository Intelligence Tools."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool, WorkspaceTool
from backend.app.tools.registry import ToolRegistry


async def _run_git(args: list[str], cwd: Path, timeout: int = 20) -> tuple[int, str, str]:
    def _exec() -> tuple[int, str, str]:
        proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr

    return await asyncio.to_thread(_exec)


class _GitRepoTool(WorkspaceTool):
    """Shared base for workspace-scoped git repository commands."""

    def _resolve_repo_dir(self, repo_dir: str) -> Path:
        cwd = self.resolve_path(repo_dir)
        if not cwd.is_dir():
            raise NotADirectoryError(f"Repository directory does not exist: {cwd}")
        return cwd


class GitStatusArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")


class GitStatusTool(_GitRepoTool):
    name = "git_status"
    description = "Inspect current git branch and working tree status."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitStatusArgs

    async def execute(self, repo_dir: str = ".", **kwargs: Any) -> dict[str, Any]:
        cwd = self._resolve_repo_dir(repo_dir)
        rc, out, err = await _run_git(["status", "--short", "--branch"], cwd)
        if rc != 0:
            raise RuntimeError(f"git status failed: {err.strip() or out.strip()}")
        return {"repo_dir": str(cwd), "status": out.strip()}


class GitDiffArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")
    staged: bool = Field(default=False, description="Show staged diff (--cached)")
    path: Optional[str] = Field(default=None, description="Optional relative file filter")


class GitDiffTool(_GitRepoTool):
    name = "git_diff"
    description = "Inspect git diff for unstaged or staged changes."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitDiffArgs

    async def execute(
        self,
        repo_dir: str = ".",
        staged: bool = False,
        path: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        cwd = self._resolve_repo_dir(repo_dir)
        flag = ["--cached"] if staged else []
        filter_args = ["--", path] if path else []
        rc, stat_out, err = await _run_git(["diff", "--stat", *flag, *filter_args], cwd)
        if rc != 0:
            raise RuntimeError(f"git diff failed: {err.strip()}")
        _, diff_out, _ = await _run_git(["diff", *flag, *filter_args], cwd)
        return {"repo_dir": str(cwd), "stat": stat_out.strip(), "diff": diff_out[:6000]}


class GitLogArgs(BaseModel):
    repo_dir: str = Field(default=".", description="Path to git repository")
    limit: int = Field(default=15, ge=1, le=50)


class GitLogTool(_GitRepoTool):
    name = "git_log"
    description = "Show recent git commit history."
    risk_level = RiskLevel.SAFE
    category = "07 Git & Repo"
    args_schema = GitLogArgs

    async def execute(self, repo_dir: str = ".", limit: int = 15, **kwargs: Any) -> dict[str, Any]:
        cwd = self._resolve_repo_dir(repo_dir)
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


class GitBranchCommitTool(_GitRepoTool):
    name = "git_branch_commit"
    description = "Create/switch a git branch and commit staged or all changes."
    risk_level = RiskLevel.SENSITIVE
    category = "07 Git & Repo"
    args_schema = GitBranchCommitArgs

    async def execute(
        self,
        message: str,
        repo_dir: str = ".",
        branch: Optional[str] = None,
        stage_all: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        cwd = self._resolve_repo_dir(repo_dir)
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
    tools: list[BaseTool] = [
        GitStatusTool(workspace_root, allow_unrestricted),
        GitDiffTool(workspace_root, allow_unrestricted),
        GitLogTool(workspace_root, allow_unrestricted),
        GitBranchCommitTool(workspace_root, allow_unrestricted),
    ]
    for t in tools:
        registry.register(t)
    return [t.name for t in tools]
