"""Online backup, integrity checks, and disaster recovery rollback for Memory."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
import time
from typing import Optional

from backend.app.memory.database import MemoryDatabase
from backend.app.memory.models import MemoryBackupInfo

logger = logging.getLogger("nexora.memory.backup")
_SQLITE_MAGIC = b"SQLite format 3\x00"


class MemoryBackupService:
    """Manages zero-downtime online SQLite backups and verifiable rollbacks."""

    def __init__(
        self,
        database: MemoryDatabase,
        backup_dir: Optional[Path] = None,
    ) -> None:
        self.db = database
        self.backup_dir = (backup_dir or self.db.db_path.parent / "backups").resolve()
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def create_backup(self) -> MemoryBackupInfo:
        """Create a point-in-time snapshot backup using SQLite's online backup engine."""
        now_dt = datetime.now(timezone.utc)
        stamp = f"{now_dt.strftime('%Y%m%d_%H%M%S')}_{now_dt.microsecond // 1000:03d}"
        backup_file = self.backup_dir / f"nexora_memory_{stamp}.db"
        suffix = 1
        while backup_file.exists():
            backup_file = self.backup_dir / f"nexora_memory_{stamp}_{suffix}.db"
            suffix += 1

        source_conn = self.db.get_connection()
        dest_conn = sqlite3.connect(str(backup_file))
        try:
            source_conn.backup(dest_conn)
        finally:
            dest_conn.close()
            source_conn.close()

        is_valid = self._verify_file_integrity(backup_file)
        if not is_valid:
            backup_file.unlink(missing_ok=True)
            raise RuntimeError(f"Backup integrity check failed for {backup_file}")

        record_count = self._count_records(backup_file)
        file_size = backup_file.stat().st_size
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        logger.info("Created memory backup at %s (%d records, %d bytes)", backup_file, record_count, file_size)
        return MemoryBackupInfo(
            backup_path=str(backup_file),
            record_count=record_count,
            file_size_bytes=file_size,
            created_at=now_iso,
            is_valid=is_valid,
        )

    def list_backups(self, verify: bool = False) -> list[MemoryBackupInfo]:
        """List existing backups ordered newest first (with optional full integrity verification)."""
        if not self.backup_dir.exists():
            return []

        backups: list[MemoryBackupInfo] = []
        for p in sorted(self.backup_dir.glob("*.db"), key=lambda f: f.stat().st_mtime, reverse=True):
            is_valid = self._verify_file_integrity(p) if verify else self._has_sqlite_header(p)
            count = self._count_records(p) if is_valid else 0
            stat = p.stat()
            mtime_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
            backups.append(
                MemoryBackupInfo(
                    backup_path=str(p),
                    record_count=count,
                    file_size_bytes=stat.st_size,
                    created_at=mtime_iso,
                    is_valid=is_valid,
                )
            )
        return backups

    def restore_backup(self, backup_path: str) -> bool:
        """Atomically restore the database from a verified backup file."""
        source_path = Path(backup_path).resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Backup file not found: {source_path}")

        if not self._verify_file_integrity(source_path):
            raise ValueError(f"Cannot restore from corrupt backup: {source_path}")

        backup_conn = sqlite3.connect(str(source_path))
        target_conn = self.db.get_connection()
        try:
            backup_conn.backup(target_conn)
        finally:
            target_conn.close()
            backup_conn.close()

        if not self.db.check_integrity():
            raise RuntimeError("Primary database integrity check failed after restore")

        logger.info("Successfully restored memory database from %s", source_path)
        return True

    @staticmethod
    def _has_sqlite_header(file_path: Path) -> bool:
        try:
            with file_path.open("rb") as fh:
                return fh.read(16) == _SQLITE_MAGIC
        except OSError:
            return False

    @staticmethod
    def _count_records(file_path: Path) -> int:
        conn = sqlite3.connect(str(file_path))
        try:
            row = conn.execute("SELECT COUNT(*) FROM durable_memory;").fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0
        finally:
            conn.close()

    @staticmethod
    def _verify_file_integrity(file_path: Path) -> bool:
        """Run PRAGMA integrity_check on a specific SQLite file."""
        if not file_path.exists():
            return False
        conn = sqlite3.connect(str(file_path))
        try:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            return bool(row and row[0] == "ok")
        except Exception:
            return False
        finally:
            conn.close()
