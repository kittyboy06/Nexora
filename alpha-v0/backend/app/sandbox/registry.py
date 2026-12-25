"""Versioned Catalog and Lifecycle Registry for Approved Generated Tools."""

import hashlib
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import sanitize_identifier_segment
from backend.app.sandbox.models import (
    GeneratedToolManifest,
    GeneratedToolProposal,
    GeneratedToolRecord,
    SandboxRunResult,
    SandboxRunStatus,
)


class GeneratedToolRegistry:
    """Manages persistent, versioned storage, promotion, rollback, and enablement of generated tools."""

    def __init__(self, catalog_dir: Optional[Path] = None) -> None:
        self.catalog_dir = (catalog_dir or Path("data/tools/generated")).resolve()
        self.catalog_dir.mkdir(parents=True, exist_ok=True)

    def _tool_dir(self, tool_name: str) -> Path:
        return self.catalog_dir / sanitize_identifier_segment(tool_name, label="tool_name")

    def _version_dir(self, tool_name: str, version: str) -> Path:
        return self._tool_dir(tool_name) / sanitize_identifier_segment(version, label="version")

    def _meta_path(self, tool_name: str) -> Path:
        return self._tool_dir(tool_name) / "meta.json"

    def _read_meta(self, tool_name: str) -> dict[str, Any]:
        data = read_json_file(self._meta_path(tool_name))
        if isinstance(data, dict):
            return data
        return {"active_version": "1.0.0", "is_enabled": True}

    def _write_meta(self, tool_name: str, meta: dict[str, Any]) -> None:
        write_json_atomic(self._meta_path(tool_name), meta)

    def promote(
        self,
        proposal: GeneratedToolProposal,
        evidence: SandboxRunResult,
        reviewer: str = "operator",
        version: Optional[str] = None,
    ) -> GeneratedToolRecord:
        """Promote a validated proposal with proven sandbox trial evidence to the versioned catalog."""
        if evidence.status not in (SandboxRunStatus.TESTS_PASSED, SandboxRunStatus.EXECUTION_SUCCESS):
            raise ValueError(
                f"Cannot promote tool '{proposal.name}': trial run status was '{evidence.status.value}', expected TESTS_PASSED"
            )

        current_sha256 = hashlib.sha256(proposal.code.encode("utf-8")).hexdigest()
        if evidence.source_sha256 != current_sha256:
            raise ValueError(
                f"Source code hash mismatch: trial evidence hash ({evidence.source_sha256[:8]}) does not match proposal ({current_sha256[:8]})"
            )

        tool_dir = self._tool_dir(proposal.name)
        tool_dir.mkdir(parents=True, exist_ok=True)

        meta = self._read_meta(proposal.name)
        target_version = sanitize_identifier_segment(
            version or str(meta.get("active_version", "1.0.0")),
            label="version",
        )
        version_dir = self._version_dir(proposal.name, target_version)

        if version_dir.exists() and not version:
            parts = target_version.split(".")
            if len(parts) == 3 and parts[-1].isdigit():
                parts[-1] = str(int(parts[-1]) + 1)
                target_version = ".".join(parts)
                version_dir = self._version_dir(proposal.name, target_version)

        version_dir.mkdir(parents=True, exist_ok=True)
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        (version_dir / "tool.py").write_text(proposal.code, encoding="utf-8")
        manifest = GeneratedToolManifest(
            name=proposal.name,
            version=target_version,
            description=proposal.description,
            input_schema=proposal.input_schema,
            output_schema=proposal.output_schema,
            test_cases=proposal.test_cases,
            source_sha256=current_sha256,
            created_at=now_iso,
        )
        write_json_atomic(version_dir / "manifest.json", manifest.model_dump())

        audit_history = [
            {
                "action": "PROMOTE",
                "version": target_version,
                "reviewer": reviewer,
                "evidence_run_id": evidence.run_id,
                "source_sha256": current_sha256,
                "timestamp": now_iso,
            }
        ]
        write_json_atomic(version_dir / "audit.json", audit_history)

        meta["active_version"] = target_version
        meta["is_enabled"] = True
        self._write_meta(proposal.name, meta)

        return GeneratedToolRecord(
            manifest=manifest,
            code=proposal.code,
            is_enabled=True,
            audit_history=audit_history,
        )

    def get_tool(self, tool_name: str, version: Optional[str] = None) -> Optional[GeneratedToolRecord]:
        """Fetch a generated tool record by name and version (or active version)."""
        tool_dir = self._tool_dir(tool_name)
        if not tool_dir.exists():
            return None

        meta = self._read_meta(tool_name)
        target_version = version or str(meta.get("active_version", "1.0.0"))
        version_dir = self._version_dir(tool_name, target_version)
        manifest_file = version_dir / "manifest.json"
        code_file = version_dir / "tool.py"
        if not manifest_file.exists() or not code_file.exists():
            return None

        manifest_data = read_json_file(manifest_file)
        if not isinstance(manifest_data, dict):
            return None
        try:
            manifest = GeneratedToolManifest.model_validate(manifest_data)
            code = code_file.read_text(encoding="utf-8")
            raw_audit = read_json_file(version_dir / "audit.json", default=[])
            audit_history = raw_audit if isinstance(raw_audit, list) else []
            return GeneratedToolRecord(
                manifest=manifest,
                code=code,
                is_enabled=bool(meta.get("is_enabled", True)),
                audit_history=audit_history,
            )
        except Exception:
            return None

    def list_tools(self) -> list[GeneratedToolRecord]:
        """List all registered generated tools with their currently active version."""
        if not self.catalog_dir.exists():
            return []
        records: list[GeneratedToolRecord] = []
        for tool_path in self.catalog_dir.iterdir():
            if tool_path.is_dir():
                tool_rec = self.get_tool(tool_path.name)
                if tool_rec:
                    records.append(tool_rec)
        return sorted(records, key=lambda r: r.manifest.name)

    def list_versions(self, tool_name: str) -> list[str]:
        """List all available versions for a given tool name."""
        tool_dir = self._tool_dir(tool_name)
        if not tool_dir.exists():
            return []
        return sorted(
            v_path.name
            for v_path in tool_dir.iterdir()
            if v_path.is_dir() and (v_path / "manifest.json").exists()
        )

    def set_enabled(self, tool_name: str, is_enabled: bool) -> bool:
        """Enable or disable an existing generated tool."""
        if not self._tool_dir(tool_name).exists():
            return False
        meta = self._read_meta(tool_name)
        meta["is_enabled"] = is_enabled
        self._write_meta(tool_name, meta)
        return True

    def rollback(self, tool_name: str, target_version: str) -> bool:
        """Roll back the active version of a generated tool to an earlier version."""
        version_dir = self._version_dir(tool_name, target_version)
        if not version_dir.exists() or not (version_dir / "manifest.json").exists():
            return False

        meta = self._read_meta(tool_name)
        old_version = meta.get("active_version")
        meta["active_version"] = target_version
        self._write_meta(tool_name, meta)

        audit_file = version_dir / "audit.json"
        raw_audit = read_json_file(audit_file, default=[])
        audit_history = list(raw_audit) if isinstance(raw_audit, list) else []
        audit_history.append(
            {
                "action": "ROLLBACK",
                "from_version": old_version,
                "to_version": target_version,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
        write_json_atomic(audit_file, audit_history)
        return True

    def delete_tool(self, tool_name: str) -> bool:
        """Completely remove a generated tool and all its versions from the catalog."""
        tool_dir = self._tool_dir(tool_name)
        if tool_dir.exists():
            shutil.rmtree(tool_dir, ignore_errors=True)
            return True
        return False
