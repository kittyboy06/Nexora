"""Local GGUF directory scanner with magic-header validation, shard grouping, and path safety."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any

from backend.app.models.local_models import ModelItem

logger = logging.getLogger("nexora.models.scanner")

GGUF_MAGIC = b"GGUF"
SHARD_PATTERN = re.compile(r"^(?P<base>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$", re.IGNORECASE)
QUANT_PATTERN = re.compile(
    r"(?:^|[._-])((?:I?Q[1-8](?:_[0-9A-Z]+)*)|(?:F16|F32|BF16))(?:[._-]|$)",
    re.IGNORECASE,
)


def infer_quantization(filename: str) -> str | None:
    """Infer GGUF quantization label (e.g. Q4_K_M) from a filename."""
    stem = Path(filename).stem
    match = QUANT_PATTERN.search(stem)
    return match.group(1).upper() if match else None


def is_valid_gguf_file(path: Path) -> bool:
    """Verify a file exists, is non-empty, and starts with the GGUF magic header."""
    try:
        if not path.is_file() or path.stat().st_size < 8:
            return False
        with path.open("rb") as fh:
            return fh.read(4) == GGUF_MAGIC
    except OSError:
        return False


class ModelDirectoryScanner:
    """Safely discovers and validates GGUF models inside a configured local directory."""

    def __init__(self, models_dir: Path):
        self.models_dir = models_dir.resolve()

    def _is_within_root(self, candidate: Path) -> bool:
        try:
            resolved = candidate.resolve()
            return resolved.is_relative_to(self.models_dir)
        except OSError:
            return False

    @staticmethod
    def _read_sidecar_meta(gguf_path: Path) -> dict[str, Any]:
        meta_path = gguf_path.with_name(f"{gguf_path.name}.meta.json")
        if not meta_path.is_file():
            return {}
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.debug("Ignoring unreadable metadata sidecar %s: %s", meta_path, exc)
            return {}

    def scan(self) -> list[ModelItem]:
        """Scan models_dir recursively and return validated logical GGUF models."""
        if not self.models_dir.exists() or not self.models_dir.is_dir():
            return []

        shard_groups: dict[tuple[Path, str], list[tuple[int, int, Path]]] = {}
        standalone: list[Path] = []

        for path in sorted(self.models_dir.rglob("*.gguf")):
            if path.name.startswith(".") or path.suffix.lower() != ".gguf":
                continue
            if any(part.lower() in {"quarantine", ".tmp", "__pycache__"} for part in path.parts):
                continue
            if not self._is_within_root(path):
                logger.warning("Skipping GGUF outside models_dir boundary: %s", path)
                continue
            if not is_valid_gguf_file(path):
                logger.debug("Skipping invalid or incomplete GGUF file: %s", path)
                continue

            shard_match = SHARD_PATTERN.match(path.name)
            if shard_match:
                base = shard_match.group("base")
                part = int(shard_match.group("part"))
                total = int(shard_match.group("total"))
                shard_groups.setdefault((path.parent, base), []).append((part, total, path))
            else:
                standalone.append(path)

        items: list[ModelItem] = []

        for path in standalone:
            items.append(self._build_item(path, total_size=path.stat().st_size, shard_count=1))

        for (_parent, _base), parts in sorted(shard_groups.items(), key=lambda entry: str(entry[0])):
            parts.sort(key=lambda t: t[0])
            first_part, expected_total, primary_path = parts[0]
            if first_part != 1:
                logger.warning("Skipping split GGUF missing shard 00001: %s", primary_path)
                continue
            if len(parts) < expected_total:
                logger.warning(
                    "Skipping incomplete split GGUF %s (%d/%d shards present)",
                    primary_path.name,
                    len(parts),
                    expected_total,
                )
                continue
            total_size = sum(p.stat().st_size for _, _, p in parts)
            items.append(self._build_item(primary_path, total_size=total_size, shard_count=expected_total))

        items.sort(key=lambda item: item.name.casefold())
        return items

    def _build_item(self, primary_path: Path, total_size: int, shard_count: int) -> ModelItem:
        rel_name = primary_path.resolve().relative_to(self.models_dir).as_posix()
        stat = primary_path.stat()
        meta = self._read_sidecar_meta(primary_path)
        quant = meta.get("quantization") or infer_quantization(primary_path.name)

        return ModelItem(
            name=rel_name,
            filename=primary_path.name,
            path=str(primary_path.resolve()),
            size_bytes=total_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            digest=meta.get("sha256"),
            repo_id=meta.get("repo_id"),
            quantization=quant,
            shard_count=shard_count,
        )

    def resolve_model(self, target: str) -> ModelItem | None:
        """Resolve a logical model name, basename, or stem to an installed ModelItem."""
        if not target:
            return None
        normalized = target.strip().replace("\\", "/")
        items = self.scan()
        if not items:
            return None

        # 1. Exact logical name match
        for item in items:
            if item.name == normalized or item.name.casefold() == normalized.casefold():
                return item

        # 2. Exact filename match
        for item in items:
            if item.filename.casefold() == normalized.casefold():
                return item

        # 3. Stem match (strip only .gguf suffix so version dots like 3.2 are preserved)
        target_stem = (normalized[:-5] if normalized.lower().endswith(".gguf") else normalized).rsplit("/", 1)[-1].casefold()
        for item in items:
            item_stem = (item.filename[:-5] if item.filename.lower().endswith(".gguf") else item.filename).casefold()
            if item_stem == target_stem:
                return item

        return None
