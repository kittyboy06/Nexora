"""Local Skill Storage, Registry, and Lifecycle Manager."""

from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
from typing import Optional

from backend.app.core.config import get_settings
from backend.app.skills.models import (
    SkillBundle,
    SkillManifest,
    SkillPatchRequest,
    SkillProvenance,
    SkillSummary,
)
from backend.app.skills.storage import (
    ID_REGEX,
    VERSION_REGEX,
    SkillStorageRepository,
    highest_semver,
    semver_key,
)

logger = logging.getLogger("nexora.skills.manager")


class SkillManager:
    """Manages versioned skill bundles, local registry persistence, and cryptographic verification."""

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        extra_dirs: Optional[list[Path]] = None,
    ):
        self.base_dir = base_dir or get_settings().get_skills_data_dir()
        if extra_dirs is not None:
            self.extra_dirs = list(extra_dirs)
        elif base_dir is None:
            local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            appdata_skills = Path(local_app_data) / "Nexora" / "skills"
            self.extra_dirs = [appdata_skills] if appdata_skills.resolve() != self.base_dir.resolve() else []
        else:
            self.extra_dirs = []

        self._storage = SkillStorageRepository(self.base_dir, self.extra_dirs)
        self.registry_file = self._storage.registry_file
        self._bundles: dict[str, dict[str, SkillBundle]] = {}
        self._skill_md_paths: dict[tuple[str, str], Path] = {}
        self._skill_dirs: dict[str, Path] = {}
        self._registry_state: dict[str, dict] = {}
        self._storage.ensure_storage()
        self.reload()

    def _save_registry_state(self, state: dict[str, dict]) -> None:
        self._registry_state = state
        self._storage.save_registry_state(state)

    def _load_bundle_from_disk(self, skill_id: str, version: str, version_dir: Path) -> Optional[SkillBundle]:
        return self._storage.load_bundle_from_disk(skill_id, version, version_dir)

    def reload(self) -> None:
        """Scan base_dir and extra_dirs and reload all skill bundles into memory."""
        self._registry_state = self._storage.load_registry_state()
        self._bundles, self._skill_md_paths, self._skill_dirs = self._storage.scan_all()
        self._reconcile_registry()

    def _reconcile_registry(self) -> None:
        """Synchronize in-memory enabled and active_version flags with registry.json."""
        state = dict(self._registry_state)
        updated = False

        for skill_id, versions in self._bundles.items():
            if not versions:
                continue
            entry = state.get(skill_id)
            if not entry:
                entry = {"is_enabled": True, "active_version": highest_semver(versions.keys())}
                state[skill_id] = entry
                updated = True

            active_ver = entry.get("active_version")
            if active_ver not in versions:
                active_ver = highest_semver(versions.keys())
                entry["active_version"] = active_ver
                updated = True

            is_enabled = entry.get("is_enabled", True)
            for ver, bundle in versions.items():
                bundle.is_enabled = is_enabled
                bundle.is_active_version = ver == active_ver

        if updated:
            self._save_registry_state(state)

    def list_skills(self, enabled_only: bool = False, role: Optional[str] = None) -> list[SkillSummary]:
        """List active version of all installed skills, optionally filtered."""
        results: list[SkillSummary] = []
        for versions in self._bundles.values():
            for bundle in versions.values():
                if not bundle.is_active_version:
                    continue
                if enabled_only and not bundle.is_enabled:
                    continue
                if role and bundle.manifest.target_roles and role not in bundle.manifest.target_roles:
                    continue
                results.append(SkillSummary.from_bundle(bundle))
        return sorted(results, key=lambda s: s.id)

    def get_skill(self, skill_id: str, version: Optional[str] = None) -> Optional[SkillBundle]:
        """Retrieve a specific bundle by skill_id and optional version."""
        versions = self._bundles.get(skill_id)
        if not versions:
            return None
        if version:
            return versions.get(version)
        for bundle in versions.values():
            if bundle.is_active_version:
                return bundle
        return next(iter(versions.values()), None)

    def list_skill_versions(self, skill_id: str) -> list[SkillSummary]:
        """Return all installed versions for a given skill_id ordered newest-first."""
        versions = self._bundles.get(skill_id)
        if not versions:
            return []
        return [
            SkillSummary.from_bundle(versions[ver])
            for ver in sorted(versions.keys(), key=semver_key, reverse=True)
        ]

    def install_bundle(
        self,
        manifest: SkillManifest,
        instructions: str,
        provenance: Optional[SkillProvenance] = None,
        set_active: bool = True,
    ) -> SkillBundle:
        """Safely write a new skill bundle to disk and register it."""
        if not ID_REGEX.match(manifest.id):
            raise ValueError(f"Invalid skill id format: {manifest.id}")
        if not VERSION_REGEX.match(manifest.version):
            raise ValueError(f"Invalid skill version format: {manifest.version}")

        content_hash = hashlib.sha256(instructions.encode("utf-8")).hexdigest()
        if provenance is None:
            provenance = SkillProvenance(
                source_url="local",
                skill_sha256=content_hash,
                installed_at=datetime.now(timezone.utc).isoformat(),
            )
        else:
            provenance.skill_sha256 = content_hash

        self._storage.write_bundle(manifest, instructions, provenance)

        state = dict(self._registry_state)
        skill_entry = state.get(manifest.id, {"is_enabled": True, "active_version": manifest.version})
        if set_active:
            skill_entry["active_version"] = manifest.version
        state[manifest.id] = skill_entry
        self._save_registry_state(state)

        self.reload()
        installed = self.get_skill(manifest.id, manifest.version)
        if not installed:
            raise RuntimeError(f"Failed to reload installed skill {manifest.id} v{manifest.version}")
        return installed

    def patch_skill(self, skill_id: str, patch: SkillPatchRequest) -> Optional[SkillBundle]:
        """Update enabled state or active version."""
        if skill_id not in self._bundles:
            return None

        state = dict(self._registry_state)
        entry = state.get(skill_id, {})
        if patch.is_enabled is not None:
            entry["is_enabled"] = patch.is_enabled
        if patch.active_version is not None:
            if patch.active_version not in self._bundles[skill_id]:
                raise ValueError(f"Version {patch.active_version} is not installed for skill {skill_id}")
            entry["active_version"] = patch.active_version

        state[skill_id] = entry
        self._save_registry_state(state)
        self.reload()
        return self.get_skill(skill_id)

    def delete_skill(self, skill_id: str, version: Optional[str] = None) -> bool:
        """Delete a specific version bundle or the entire skill across base and extra dirs."""
        if skill_id not in self._bundles:
            return False

        skill_dir = self._skill_dirs.get(skill_id, self.base_dir / skill_id)
        remaining_top = self._storage.delete_bundle_files(skill_dir, version)

        state = dict(self._registry_state)
        if remaining_top is None:
            state.pop(skill_id, None)
        else:
            entry = state.get(skill_id, {})
            if entry.get("active_version") == version:
                entry["active_version"] = remaining_top
                state[skill_id] = entry
        self._save_registry_state(state)

        self.reload()
        return True

    def verify_integrity(self, skill_id: str, version: Optional[str] = None) -> tuple[bool, Optional[str]]:
        """Verify the cryptographic SHA-256 integrity of a skill on disk."""
        bundle = self.get_skill(skill_id, version)
        if not bundle:
            return False, f"Skill {skill_id} not found"

        skill_md_path = self._skill_md_paths.get(
            (bundle.manifest.id, bundle.manifest.version),
            self.base_dir / bundle.manifest.id / bundle.manifest.version / "SKILL.md",
        )
        if not skill_md_path.exists():
            return False, "SKILL.md missing on disk"

        try:
            content = skill_md_path.read_text(encoding="utf-8")
            computed_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if computed_hash != bundle.provenance.skill_sha256:
                return False, f"Hash mismatch: expected {bundle.provenance.skill_sha256}, got {computed_hash}"
            return True, None
        except Exception as exc:
            return False, f"Failed to read SKILL.md: {exc}"
