import datetime
import fnmatch
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from backend.app.core.exceptions import (
    FileAlreadyExistsException,
    FileTooLargeException,
    PathTraversalException,
)

logger = logging.getLogger("nexora.filesystem")


class FilesystemService:
    """Service providing filesystem access, supporting direct drive paths or optional workspace confinement."""

    def __init__(
        self,
        workspace_root: Path,
        max_file_size_bytes: int = 5_000_000,
        allow_unrestricted_paths: bool = False,
        cache_service: Any = None,
        rag_service: Any = None,
    ):
        self.workspace_root = workspace_root.resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.max_file_size_bytes = max_file_size_bytes
        self.allow_unrestricted_paths = allow_unrestricted_paths
        self.cache_service = cache_service
        self.rag_service = rag_service

    def format_display_path(self, target: Path) -> str:
        """Return workspace-relative path when inside workspace_root, otherwise full filesystem path."""
        try:
            if target.is_relative_to(self.workspace_root):
                rel = str(target.relative_to(self.workspace_root)).replace("\\", "/")
                return "" if rel == "." else rel
        except ValueError:
            pass
        return str(target)

    def resolve_path(self, user_path: str, must_exist: bool = False) -> Path:
        """
        Resolve and canonicalize a path.
        When allow_unrestricted_paths is True, absolute drive paths (e.g. D:\\, C:\\Users) resolve directly.
        Otherwise confines paths strictly inside workspace_root.
        """
        if self.allow_unrestricted_paths:
            cleaned = (user_path or ".").strip() or "."
            if len(cleaned) == 2 and cleaned[1] == ":" and cleaned[0].isalpha():
                cleaned = f"{cleaned}\\"
            if os.name == "nt" and cleaned.startswith("/") and not cleaned.startswith("//"):
                # On Windows, a bare leading slash without a drive (e.g. "/inv_raw.txt")
                # from an LLM usually denotes a workspace-relative path unless it exists at drive root.
                drive_target = Path(cleaned).resolve()
                ws_candidate = (self.workspace_root / (cleaned.lstrip("/") or ".")).resolve()
                target = drive_target if drive_target.exists() else ws_candidate
            else:
                candidate = Path(cleaned).expanduser()
                target = candidate.resolve() if candidate.is_absolute() else (self.workspace_root / candidate).resolve()
            if must_exist and not target.exists():
                raise FileNotFoundError(f"File or directory '{user_path}' does not exist.")
            return target

        # Strip Windows drive letters or leading slashes to prevent root-relative jumping
        clean_path = user_path.lstrip("\\/ ")
        if ":" in clean_path:
            # Handle drive letter attempts like 'C:\evil'
            clean_path = clean_path.split(":", 1)[1].lstrip("\\/ ")

        target = (self.workspace_root / clean_path).resolve()

        if not target.is_relative_to(self.workspace_root):
            logger.warning("Path traversal attempt blocked: '%s' -> '%s'", user_path, target)
            raise PathTraversalException(
                message=f"Access denied: path '{user_path}' escapes workspace sandbox.",
                details={"requested_path": user_path, "resolved_path": str(target)},
            )

        if must_exist and not target.exists():
            raise FileNotFoundError(f"File or directory '{user_path}' does not exist.")

        return target

    def list_dir(self, path: str = ".") -> dict[str, Any]:
        """List files and directories at the target path."""
        target = self.resolve_path(path, must_exist=True)
        if not target.is_dir():
            raise NotADirectoryError(f"Path '{path}' is not a directory.")

        entries = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                is_dir = item.is_dir()
                stat = item.stat()
                size_bytes = stat.st_size if not is_dir else None
                modified = datetime.datetime.fromtimestamp(stat.st_mtime, tz=datetime.timezone.utc).isoformat()
            except OSError:
                is_dir = False
                size_bytes = None
                modified = None
            entries.append({
                "name": item.name,
                "is_dir": is_dir,
                "size_bytes": size_bytes,
                "modified_at": modified,
            })

        return {"path": self.format_display_path(target), "count": len(entries), "entries": entries}

    def search_files(self, pattern: str, path: str = ".") -> dict[str, Any]:
        """Search target path recursively using glob pattern."""
        target = self.resolve_path(path, must_exist=True)
        if not target.is_dir():
            raise NotADirectoryError(f"Search path '{path}' must be a directory.")

        matches = []
        for root, dirnames, filenames in os.walk(target, onerror=lambda _: None):
            root_path = Path(root)
            for name in list(dirnames) + list(filenames):
                if not fnmatch.fnmatch(name, pattern):
                    continue
                match = root_path / name
                if not self.allow_unrestricted_paths and not match.is_relative_to(self.workspace_root):
                    continue
                is_dir = name in dirnames
                size_bytes = None
                if not is_dir:
                    try:
                        size_bytes = match.stat().st_size
                    except OSError:
                        size_bytes = None
                matches.append({
                    "path": self.format_display_path(match),
                    "name": match.name,
                    "is_dir": is_dir,
                    "size_bytes": size_bytes,
                })
                if len(matches) >= 100:
                    return {"pattern": pattern, "match_count": len(matches), "matches": matches}

        return {"pattern": pattern, "match_count": len(matches), "matches": matches[:100]}

    def read_file(self, path: str, max_bytes: int = 5_000_000) -> dict[str, Any]:
        """Read content of a text file with size limits, optional cache, and auto-RAG indexing."""
        target = self.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(f"Target '{path}' is a directory, not a file.")

        size = target.stat().st_size
        effective_limit = min(max_bytes, self.max_file_size_bytes)
        if size > effective_limit:
            raise FileTooLargeException(
                message=f"File size ({size} bytes) exceeds maximum limit ({effective_limit} bytes). Use file_read_chunk or rag_ingest_file for large files.",
                details={"file_size": size, "limit": effective_limit},
            )

        if self.cache_service is not None:
            content, from_cache = self.cache_service.get_file_cached(
                target,
                extra_key=("raw_text", effective_limit),
                compute_fn=lambda: target.read_text(encoding="utf-8", errors="replace"),
            )
        else:
            content = target.read_text(encoding="utf-8", errors="replace")
            from_cache = False

        rag_doc_id = None
        if self.rag_service is not None and size >= getattr(self.rag_service, "auto_index_threshold_bytes", 16_384):
            try:
                ingest_res = self.rag_service.ingest_file(target)
                rag_doc_id = ingest_res.doc_id
            except Exception as exc:
                logger.debug("Auto-RAG ingest skipped for %s: %s", target, exc)

        result: dict[str, Any] = {
            "path": self.format_display_path(target),
            "size_bytes": size,
            "content": content,
        }
        if from_cache:
            result["from_cache"] = True
        if rag_doc_id:
            result["rag_doc_id"] = rag_doc_id
            result["rag_indexed"] = True
        return result

    def read_file_chunk(
        self,
        path: str,
        start_line: int = 1,
        num_lines: int = 200,
        index_in_rag: bool = True,
    ) -> dict[str, Any]:
        """Stream a specific line window from a file of any size without exceeding RAM/context limits."""
        target = self.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise IsADirectoryError(f"Target '{path}' is a directory, not a file.")

        start_line = max(1, int(start_line))
        num_lines = max(1, min(1000, int(num_lines)))
        end_target = start_line + num_lines - 1

        collected: list[str] = []
        total_lines = 0
        has_more = False
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            for line_no, line in enumerate(fh, 1):
                total_lines = line_no
                if line_no < start_line:
                    continue
                if line_no <= end_target:
                    collected.append(line.rstrip("\r\n"))
                else:
                    has_more = True
                    # Count remaining lines cheaply if small, or stop once we know there are more
                    if line_no > end_target + 50_000:
                        break

        rag_doc_id = None
        if index_in_rag and self.rag_service is not None:
            try:
                rag_doc_id = self.rag_service.ingest_file(target).doc_id
            except Exception as exc:
                logger.debug("RAG ingest skipped during read_file_chunk for %s: %s", target, exc)

        result: dict[str, Any] = {
            "path": self.format_display_path(target),
            "size_bytes": target.stat().st_size,
            "start_line": start_line,
            "end_line": start_line + len(collected) - 1 if collected else start_line - 1,
            "line_count": len(collected),
            "has_more": has_more,
            "next_start_line": (start_line + len(collected)) if has_more else None,
            "content": "\n".join(collected),
        }
        if rag_doc_id:
            result["rag_doc_id"] = rag_doc_id
            result["rag_indexed"] = True
        return result

    def create_file(self, path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        """Create a new file."""
        target = self.resolve_path(path)
        if target.exists() and not overwrite:
            raise FileAlreadyExistsException(
                message=f"File '{path}' already exists. Pass overwrite=True to replace.",
                details={"path": path},
            )

        content_bytes = content.encode("utf-8")
        if len(content_bytes) > self.max_file_size_bytes:
            raise FileTooLargeException(
                message=f"Content size ({len(content_bytes)} bytes) exceeds limit ({self.max_file_size_bytes} bytes)."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        logger.info("Created file: %s (size=%d bytes, overwrite=%s)", target, len(content_bytes), overwrite)

        return {"path": self.format_display_path(target), "size_bytes": len(content_bytes), "overwritten": overwrite}

    def edit_file(self, path: str, target_text: str, replacement_text: str) -> dict[str, Any]:
        """Replace target substring in existing file."""
        target_path = self.resolve_path(path, must_exist=True)
        if not target_path.is_file():
            raise IsADirectoryError(f"Target '{path}' is not a file.")

        original = target_path.read_text(encoding="utf-8")
        if target_text not in original:
            raise ValueError(f"Target text not found in '{path}'.")

        occurrences = original.count(target_text)
        updated = original.replace(target_text, replacement_text)
        target_path.write_text(updated, encoding="utf-8")
        logger.info("Edited file: %s (%d occurrences replaced)", target_path, occurrences)

        return {
            "path": self.format_display_path(target_path),
            "replacements_count": occurrences,
            "new_size_bytes": len(updated.encode("utf-8")),
        }

    def rename_file(self, source: str, target_name: str) -> dict[str, Any]:
        """Rename a file or folder in place or move within target path."""
        src_path = self.resolve_path(source, must_exist=True)
        if self.allow_unrestricted_paths and not any(sep in target_name for sep in ("/", "\\", ":")):
            dst_path = (src_path.parent / target_name).resolve()
        else:
            dst_path = self.resolve_path(target_name)
        if dst_path.exists():
            raise FileAlreadyExistsException(f"Destination '{target_name}' already exists.")

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        src_path.rename(dst_path)
        logger.info("Renamed '%s' to '%s'", src_path, dst_path)

        return {
            "source": self.format_display_path(src_path),
            "destination": self.format_display_path(dst_path),
        }

    def copy_file(self, source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        """Copy a file or directory."""
        src_path = self.resolve_path(source, must_exist=True)
        dst_path = self.resolve_path(destination)
        if dst_path.exists() and not overwrite:
            raise FileAlreadyExistsException(f"Destination '{destination}' already exists.")

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if src_path.is_dir():
            shutil.copytree(src_path, dst_path, dirs_exist_ok=overwrite)
        else:
            shutil.copy2(src_path, dst_path)

        logger.info("Copied '%s' to '%s'", src_path, dst_path)
        return {
            "source": self.format_display_path(src_path),
            "destination": self.format_display_path(dst_path),
            "overwritten": overwrite,
        }

    def move_file(self, source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        """Move a file or directory."""
        src_path = self.resolve_path(source, must_exist=True)
        dst_path = self.resolve_path(destination)
        if dst_path.exists() and not overwrite:
            raise FileAlreadyExistsException(f"Destination '{destination}' already exists.")

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(src_path, dst_path)
        logger.info("Moved '%s' to '%s'", src_path, dst_path)

        return {
            "source": self.format_display_path(src_path),
            "destination": self.format_display_path(dst_path),
        }

    def delete_file(self, path: str, recursive: bool = False) -> dict[str, Any]:
        """Delete a file or directory."""
        target = self.resolve_path(path, must_exist=True)
        if target == self.workspace_root or target == target.parent:
            raise PermissionError("Cannot delete workspace or drive root directory.")

        if target.is_dir():
            if recursive:
                shutil.rmtree(target)
            else:
                target.rmdir()
        else:
            target.unlink()

        logger.info("Deleted '%s' (recursive=%s)", target, recursive)
        return {"path": path, "deleted": True, "recursive": recursive}
