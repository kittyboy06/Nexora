"""Shared project and workspace path resolution with containment guards."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from backend.app.core.exceptions import PathTraversalException

logger = logging.getLogger("nexora.core.paths")


def get_project_root() -> Path:
    """Resolve the repository root even when launched from `backend/`."""
    cwd = Path.cwd()
    return (cwd.parent if cwd.name == "backend" else cwd).resolve()


def resolve_project_path(raw: str | Path) -> Path:
    """Resolve a config path relative to the project root (or canonicalize absolute paths)."""
    p = Path(raw)
    if p.is_absolute():
        return p.resolve()
    return (get_project_root() / p).resolve()


def resolve_workspace_path(
    workspace_root: Path,
    user_path: str,
    *,
    allow_unrestricted: bool = False,
    must_exist: bool = False,
) -> Path:
    """
    Canonicalize `user_path` under `workspace_root` unless `allow_unrestricted` is True.

    Raises PathTraversalException when escaping `workspace_root` in restricted mode,
    or FileNotFoundError when `must_exist=True` and the target does not exist.
    """
    root = workspace_root.resolve()
    if allow_unrestricted:
        cleaned = (user_path or ".").strip() or "."
        if len(cleaned) == 2 and cleaned[1] == ":" and cleaned[0].isalpha():
            cleaned = f"{cleaned}\\"
        if os.name == "nt" and cleaned.startswith("/") and not cleaned.startswith("//"):
            drive_target = Path(cleaned).resolve()
            ws_candidate = (root / (cleaned.lstrip("/") or ".")).resolve()
            target = drive_target if drive_target.exists() else ws_candidate
        else:
            candidate = Path(cleaned).expanduser()
            target = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    else:
        clean_path = (user_path or ".").lstrip("\\/ ")
        if ":" in clean_path:
            clean_path = clean_path.split(":", 1)[1].lstrip("\\/ ")
        target = (root / clean_path).resolve()
        if not target.is_relative_to(root):
            logger.warning("Path traversal attempt blocked: '%s' -> '%s'", user_path, target)
            raise PathTraversalException(
                message=f"Access denied: path '{user_path}' escapes workspace sandbox.",
                details={"requested_path": user_path, "resolved_path": str(target)},
            )

    if must_exist and not target.exists():
        raise FileNotFoundError(f"File or directory '{user_path}' does not exist.")
    return target


def sanitize_identifier_segment(raw: str, label: str = "id") -> str:
    """Validate that an identifier (e.g., task_id) is a single safe path segment."""
    cleaned = (raw or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or Path(cleaned).name != cleaned:
        raise PathTraversalException(
            message=f"Invalid {label} path segment: '{raw}'.",
            details={label: raw},
        )
    return cleaned
