"""CRUD Store and repository for Durable Memory and Audit Trails."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time
from typing import Any, Optional
import uuid

from backend.app.memory.database import MemoryDatabase
from backend.app.memory.models import (
    MemoryAuditEntry,
    MemoryCategory,
    MemoryProposal,
    MemoryRecord,
    MemoryStatus,
    MemoryUpdateRequest,
    SensitivityLevel,
)
from backend.app.memory.security import MemorySecurityException, MemorySecurityGate


class DurableMemoryStore:
    """Manages transactional CRUD operations, status transitions, and audit records."""

    def __init__(self, database: MemoryDatabase) -> None:
        self.db = database

    @staticmethod
    def _now_iso() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @staticmethod
    def _insert_audit(
        conn: sqlite3.Connection,
        memory_id: str,
        action: str,
        actor: str,
        task_id: Optional[str],
        details: dict[str, Any],
        timestamp: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO memory_audit (memory_id, action, actor, task_id, details, timestamp)
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (memory_id, action, actor, task_id, json.dumps(details), timestamp),
        )

    def create_record(
        self,
        proposal: MemoryProposal,
        auto_approve: bool = False,
        actor: str = "agent",
    ) -> MemoryRecord:
        """Screen and persist a proposed memory record."""
        has_secret_k, msg_k = MemorySecurityGate.contains_secret(proposal.key)
        has_secret_v, msg_v = MemorySecurityGate.contains_secret(proposal.value)
        if has_secret_k or has_secret_v:
            err = msg_k or msg_v
            self.record_audit(
                memory_id="pending_rejected",
                action="REJECT_SECRET",
                actor=actor,
                task_id=proposal.provenance_task_id,
                details={"error": err, "key": proposal.key},
            )
            raise MemorySecurityException(f"Memory proposal rejected: {err}")

        status = MemoryStatus.PENDING_APPROVAL
        if auto_approve:
            status = MemoryStatus.ACTIVE
        elif (
            proposal.category == MemoryCategory.USER_PREFERENCE
            and proposal.sensitivity == SensitivityLevel.LOW
        ):
            status = MemoryStatus.ACTIVE

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        expires_at_iso: Optional[str] = None
        if proposal.ttl_days:
            expires_at_iso = (now_dt + timedelta(days=proposal.ttl_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        elif proposal.category == MemoryCategory.PROJECT_FACT:
            expires_at_iso = (now_dt + timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")

        mem_id = f"mem_{uuid.uuid4().hex[:12]}"
        version_hash = MemorySecurityGate.compute_version_hash(
            key=proposal.key,
            value=proposal.value,
            sensitivity=proposal.sensitivity,
        )

        record = MemoryRecord(
            id=mem_id,
            key=proposal.key.strip(),
            category=proposal.category,
            value=proposal.value.strip(),
            sensitivity=proposal.sensitivity,
            status=status,
            provenance_task_id=proposal.provenance_task_id,
            provenance_reason=proposal.provenance_reason,
            created_at=now_iso,
            updated_at=now_iso,
            expires_at=expires_at_iso,
            version_hash=version_hash,
        )

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO durable_memory (
                    id, key, category, value, sensitivity, status,
                    provenance_task_id, provenance_reason,
                    created_at, updated_at, expires_at, version_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    record.id, record.key, record.category.value, record.value,
                    record.sensitivity.value, record.status.value,
                    record.provenance_task_id, record.provenance_reason,
                    record.created_at, record.updated_at, record.expires_at, record.version_hash,
                ),
            )
            audit_action = "APPROVE" if status == MemoryStatus.ACTIVE else "PROPOSE"
            self._insert_audit(
                conn,
                record.id,
                audit_action,
                actor,
                record.provenance_task_id,
                {"key": record.key, "status": record.status.value},
                now_iso,
            )

        return record

    def get_record(self, memory_id: str) -> Optional[MemoryRecord]:
        """Fetch a specific memory record by ID."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM durable_memory WHERE id = ?;", (memory_id,)).fetchone()
            return self._row_to_record(row) if row else None

    def get_record_by_key(self, key: str) -> Optional[MemoryRecord]:
        """Fetch memory record by exact key."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM durable_memory WHERE key = ?;", (key,)).fetchone()
            return self._row_to_record(row) if row else None

    def list_records(
        self,
        category: Optional[MemoryCategory] = None,
        status: Optional[MemoryStatus] = None,
        include_expired: bool = False,
        limit: int = 100,
    ) -> list[MemoryRecord]:
        """List memory records with optional filters."""
        query = "SELECT * FROM durable_memory WHERE 1=1"
        params: list[Any] = []
        if category:
            query += " AND category = ?"
            params.append(category.value)
        if status:
            query += " AND status = ?"
            params.append(status.value)
        if not include_expired:
            query += " AND (expires_at IS NULL OR expires_at > ?)"
            params.append(self._now_iso())

        query += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            return [self._row_to_record(row) for row in conn.execute(query, params).fetchall()]

    def approve_proposal(self, memory_id: str, reviewer: str = "operator") -> Optional[MemoryRecord]:
        """Atomically promote a PENDING_APPROVAL record to ACTIVE status."""
        now_iso = self._now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM durable_memory WHERE id = ?;", (memory_id,)).fetchone()
            if not row:
                return None
            rec = self._row_to_record(row)
            conn.execute(
                "UPDATE durable_memory SET status = ?, updated_at = ? WHERE id = ?;",
                (MemoryStatus.ACTIVE.value, now_iso, memory_id),
            )
            self._insert_audit(
                conn,
                memory_id,
                "APPROVE",
                reviewer,
                rec.provenance_task_id,
                {"previous_status": rec.status.value, "new_status": MemoryStatus.ACTIVE.value},
                now_iso,
            )
            return rec.model_copy(update={"status": MemoryStatus.ACTIVE, "updated_at": now_iso})

    def update_record(
        self,
        memory_id: str,
        updates: MemoryUpdateRequest,
        actor: str = "operator",
    ) -> Optional[MemoryRecord]:
        """Atomically update an existing memory record's value or attributes."""
        if updates.value is not None:
            has_secret, err = MemorySecurityGate.contains_secret(updates.value)
            if has_secret:
                raise MemorySecurityException(f"Update rejected: {err}")

        now_iso = self._now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM durable_memory WHERE id = ?;", (memory_id,)).fetchone()
            if not row:
                return None
            rec = self._row_to_record(row)

            new_val = updates.value if updates.value is not None else rec.value
            new_cat = updates.category if updates.category is not None else rec.category
            new_sens = updates.sensitivity if updates.sensitivity is not None else rec.sensitivity
            new_exp = updates.expires_at if updates.expires_at is not None else rec.expires_at
            new_hash = MemorySecurityGate.compute_version_hash(rec.key, new_val, new_sens)

            conn.execute(
                """
                UPDATE durable_memory SET
                    value = ?, category = ?, sensitivity = ?, expires_at = ?,
                    version_hash = ?, updated_at = ?
                WHERE id = ?;
                """,
                (new_val, new_cat.value, new_sens.value, new_exp, new_hash, now_iso, memory_id),
            )
            self._insert_audit(
                conn,
                memory_id,
                "UPDATE",
                actor,
                rec.provenance_task_id,
                {"reason": updates.reason or "Record modified"},
                now_iso,
            )
            return rec.model_copy(
                update={
                    "value": new_val,
                    "category": new_cat,
                    "sensitivity": new_sens,
                    "expires_at": new_exp,
                    "version_hash": new_hash,
                    "updated_at": now_iso,
                }
            )

    def revoke_record(self, memory_id: str, actor: str = "operator", reason: str = "") -> bool:
        """Atomically revoke/soft-delete a record."""
        now_iso = self._now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT provenance_task_id FROM durable_memory WHERE id = ?;", (memory_id,)).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE durable_memory SET status = ?, updated_at = ? WHERE id = ?;",
                (MemoryStatus.REVOKED.value, now_iso, memory_id),
            )
            self._insert_audit(
                conn,
                memory_id,
                "REVOKE",
                actor,
                row["provenance_task_id"],
                {"reason": reason},
                now_iso,
            )
            return True

    def delete_record(self, memory_id: str, actor: str = "operator") -> bool:
        """Atomically delete a record and write an audit log entry."""
        now_iso = self._now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT key, provenance_task_id FROM durable_memory WHERE id = ?;", (memory_id,)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM durable_memory WHERE id = ?;", (memory_id,))
            self._insert_audit(
                conn,
                memory_id,
                "DELETE",
                actor,
                row["provenance_task_id"],
                {"key": row["key"]},
                now_iso,
            )
            return True

    def record_audit(
        self,
        memory_id: str,
        action: str,
        actor: str,
        task_id: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        """Append an audit event."""
        now_iso = self._now_iso()
        with self.db.transaction() as conn:
            self._insert_audit(conn, memory_id, action, actor, task_id, details or {}, now_iso)

    def list_audit_entries(self, memory_id: Optional[str] = None, limit: int = 100) -> list[MemoryAuditEntry]:
        """Fetch audit timeline entries."""
        query = "SELECT * FROM memory_audit WHERE 1=1"
        params: list[Any] = []
        if memory_id:
            query += " AND memory_id = ?"
            params.append(memory_id)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            return [
                MemoryAuditEntry(
                    id=row["id"],
                    memory_id=row["memory_id"],
                    action=row["action"],
                    actor=row["actor"],
                    task_id=row["task_id"],
                    details=row["details"],
                    timestamp=row["timestamp"],
                )
                for row in conn.execute(query, params).fetchall()
            ]

    @staticmethod
    def _row_to_record(row: Any) -> MemoryRecord:
        return MemoryRecord(
            id=row["id"],
            key=row["key"],
            category=MemoryCategory(row["category"]),
            value=row["value"],
            sensitivity=SensitivityLevel(row["sensitivity"]),
            status=MemoryStatus(row["status"]),
            provenance_task_id=row["provenance_task_id"],
            provenance_reason=row["provenance_reason"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            version_hash=row["version_hash"],
        )
