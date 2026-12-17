"""Filesystem persistence and SemVer bundle repository for NEXORA skills."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
import shutil
from typing import Any, Optional

from backend.app.core.json_utils import parse_markdown_frontmatter, read_json_file, write_json_atomic
from backend.app.skills.models import (
    SkillBundle,
    SkillManifest,
    SkillProvenance,
)

logger = logging.getLogger("nexora.skills.storage")

ID_REGEX = re.compile(r"^[a-z0-9\-_]+$")
VERSION_REGEX = re.compile(r"^\d+\.\d+\.\d+$")


def semver_key(version: str) -> tuple[int, int, int]:
    """Convert a strict 'X.Y.Z' version string into a sortable integer tuple."""
    if not VERSION_REGEX.match(version):
        return (0, 0, 0)
    parts = version.split(".")
    return int(parts[0]), int(parts[1]), int(parts[2])


def highest_semver(versions: Any) -> str:
    """Return the highest SemVer version key from a collection of version strings."""
    return max(versions, key=semver_key)


class SkillStorageRepository:
    """Encapsulates skill bundle reading, writing, integrity verification, and deletion."""

    def __init__(self, base_dir: Path, extra_dirs: list[Path]):
        self.base_dir = base_dir
        self.extra_dirs = extra_dirs
        self.registry_file = base_dir / "registry.json"

    def ensure_storage(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        if not self.registry_file.exists():
            self.save_registry_state({})

    def load_registry_state(self) -> dict[str, dict]:
        data = read_json_file(self.registry_file)
        if isinstance(data, dict):
            return data
        if self.registry_file.exists():
            logger.warning("Failed to parse registry.json; re-initializing.")
        return {}

    def save_registry_state(self, state: dict[str, dict]) -> None:
        try:
            write_json_atomic(self.registry_file, state)
        except Exception as exc:
            logger.error("Failed to write registry.json: %s", exc)

    @staticmethod
    def _broken_bundle(manifest: SkillManifest, error_msg: str) -> SkillBundle:
        return SkillBundle(
            manifest=manifest,
            provenance=SkillProvenance(source_url="unknown", skill_sha256=""),
            instructions="",
            is_enabled=False,
            is_active_version=False,
            is_valid=False,
            validation_error=error_msg,
        )

    @staticmethod
    def load_flat_skill_from_dir(skill_id: str, skill_dir: Path, skill_md_path: Path) -> Optional[SkillBundle]:
        """Load a flat <skill_id>/SKILL.md folder (YAML frontmatter + Markdown) as a SkillBundle."""
        try:
            instructions = skill_md_path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to read flat SKILL.md in %s: %s", skill_dir, exc)
            return None

        frontmatter, _body = parse_markdown_frontmatter(instructions)
        raw_ver = str(frontmatter.get("version") or "1.0.0").strip()
        version = raw_ver if VERSION_REGEX.match(raw_ver) else "1.0.0"
        name = str(frontmatter.get("name") or skill_id).strip()[:100] or skill_id
        description = str(frontmatter.get("description") or "").strip()[:500]
        if not description:
            for line in instructions.splitlines():
                stripped = line.strip().lstrip("#").strip()
                if stripped and stripped != "---":
                    description = stripped[:500]
                    break

        tags_raw = frontmatter.get("tags") or []
        tags = [str(t).strip() for t in tags_raw if str(t).strip()] if isinstance(tags_raw, list) else []
        actual_hash = hashlib.sha256(instructions.encode("utf-8")).hexdigest()

        manifest = SkillManifest(
            id=skill_id,
            name=name,
            version=version,
            description=description,
            tags=tags,
            author=str(frontmatter.get("author") or "").strip()[:100],
            license=str(frontmatter.get("license") or "MIT").strip()[:50] or "MIT",
            category=str(frontmatter.get("category") or "general").strip()[:50] or "general",
        )
        provenance = SkillProvenance(source_url=str(skill_dir), skill_sha256=actual_hash)
        return SkillBundle(
            manifest=manifest,
            provenance=provenance,
            instructions=instructions,
            is_enabled=True,
            is_active_version=True,
            is_valid=True,
            validation_error=None,
        )

    def load_bundle_from_disk(self, skill_id: str, version: str, version_dir: Path) -> Optional[SkillBundle]:
        """Safely parse manifest, markdown, and provenance from a version bundle directory."""
        manifest_path = version_dir / "manifest.json"
        skill_md_path = version_dir / "SKILL.md"
        provenance_path = version_dir / "provenance.json"

        if not manifest_path.exists():
            logger.warning("Missing manifest.json in %s", version_dir)
            return None

        try:
            manifest_data = read_json_file(manifest_path)
            if not isinstance(manifest_data, dict):
                raise ValueError("manifest.json must be a JSON object")
            manifest = SkillManifest(**manifest_data)
        except Exception as exc:
            logger.warning("Failed to parse manifest.json in %s: %s", version_dir, exc)
            placeholder = SkillManifest(
                id=skill_id, name=skill_id, version=version, description=f"Corrupted manifest: {exc}"
            )
            return self._broken_bundle(placeholder, f"Corrupted manifest.json: {exc}")

        if not skill_md_path.exists():
            return self._broken_bundle(manifest, "Missing SKILL.md file")

        try:
            instructions = skill_md_path.read_text(encoding="utf-8")
        except Exception as exc:
            return self._broken_bundle(manifest, f"Cannot read SKILL.md: {exc}")

        actual_hash = hashlib.sha256(instructions.encode("utf-8")).hexdigest()
        prov_data = read_json_file(provenance_path) if provenance_path.exists() else None
        try:
            provenance = (
                SkillProvenance(**prov_data)
                if isinstance(prov_data, dict)
                else SkillProvenance(source_url="local", skill_sha256=actual_hash)
            )
        except Exception:
            provenance = SkillProvenance(source_url="local", skill_sha256=actual_hash)

        is_valid = True
        validation_error = None
        if provenance.skill_sha256 and provenance.skill_sha256 != actual_hash:
            is_valid = False
            validation_error = (
                f"SHA-256 hash mismatch: expected {provenance.skill_sha256[:10]}..., "
                f"computed {actual_hash[:10]}..."
            )

        return SkillBundle(
            manifest=manifest,
            provenance=provenance,
            instructions=instructions,
            is_enabled=True,
            is_active_version=True,
            is_valid=is_valid,
            validation_error=validation_error,
        )

    def scan_all(self) -> tuple[dict[str, dict[str, SkillBundle]], dict[tuple[str, str], Path], dict[str, Path]]:
        bundles: dict[str, dict[str, SkillBundle]] = {}
        md_paths: dict[tuple[str, str], Path] = {}
        skill_dirs: dict[str, Path] = {}

        for root_dir in [self.base_dir, *self.extra_dirs]:
            if not root_dir.exists():
                continue
            for skill_dir in root_dir.iterdir():
                if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                    continue
                skill_id = skill_dir.name
                if not ID_REGEX.match(skill_id):
                    continue

                version_bundles = bundles.get(skill_id, {})
                for version_dir in skill_dir.iterdir():
                    if not version_dir.is_dir() or version_dir.name.startswith("."):
                        continue
                    version = version_dir.name
                    if not VERSION_REGEX.match(version):
                        continue
                    bundle = self.load_bundle_from_disk(skill_id, version, version_dir)
                    if bundle and version not in version_bundles:
                        version_bundles[version] = bundle
                        md_paths[(skill_id, version)] = version_dir / "SKILL.md"
                        skill_dirs.setdefault(skill_id, skill_dir)

                flat_skill_md = skill_dir / "SKILL.md"
                if not version_bundles and flat_skill_md.is_file():
                    bundle = self.load_flat_skill_from_dir(skill_id, skill_dir, flat_skill_md)
                    if bundle:
                        ver = bundle.manifest.version
                        version_bundles[ver] = bundle
                        md_paths[(skill_id, ver)] = flat_skill_md
                        skill_dirs.setdefault(skill_id, skill_dir)

                if version_bundles:
                    bundles[skill_id] = version_bundles
                elif skill_id in bundles and not bundles[skill_id]:
                    bundles.pop(skill_id, None)

        return bundles, md_paths, skill_dirs

    def write_bundle(self, manifest: SkillManifest, instructions: str, provenance: SkillProvenance) -> None:
        target_dir = self.base_dir / manifest.id / manifest.version
        target_dir.mkdir(parents=True, exist_ok=True)
        write_json_atomic(target_dir / "manifest.json", manifest.model_dump(mode="json"))
        (target_dir / "SKILL.md").write_text(instructions, encoding="utf-8")
        write_json_atomic(target_dir / "provenance.json", provenance.model_dump(mode="json"))

    def is_allowed_root(self, candidate: Path) -> bool:
        resolved = candidate.resolve()
        return any(resolved.is_relative_to(root.resolve()) for root in [self.base_dir, *self.extra_dirs])

    def delete_bundle_files(self, skill_dir: Path, version: Optional[str]) -> Optional[str]:
        """Delete version directory (or whole skill_dir). Returns remaining highest SemVer if any."""
        if not self.is_allowed_root(skill_dir):
            return None

        if version:
            target_ver_dir = skill_dir / version
            if target_ver_dir.exists():
                shutil.rmtree(target_ver_dir, ignore_errors=True)
            else:
                # Flat <skill_id>/SKILL.md skill live directly inside skill_dir
                flat_md = skill_dir / "SKILL.md"
                if flat_md.exists():
                    shutil.rmtree(skill_dir, ignore_errors=True)
                    return None

            remaining_vers = [
                d.name for d in skill_dir.iterdir()
                if d.is_dir() and not d.name.startswith(".") and VERSION_REGEX.match(d.name)
            ] if skill_dir.exists() else []
            if not remaining_vers:
                shutil.rmtree(skill_dir, ignore_errors=True)
                return None
            return highest_semver(remaining_vers)

        if skill_dir.exists():
            shutil.rmtree(skill_dir, ignore_errors=True)
        return None
