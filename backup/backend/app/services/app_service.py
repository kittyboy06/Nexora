"""Windows Application Control & Process Supervisor Service facade."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.core.config import Settings
from backend.app.services.windows_catalog import ProcessSupervisor, WindowsAppCatalog


class AppService:
    """Facade combining Windows app discovery and process lifecycle supervision."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.catalog = WindowsAppCatalog()
        self.supervisor = ProcessSupervisor(settings)

    @property
    def protected_process_names(self) -> set[str]:
        return self.supervisor.protected_process_names

    @property
    def _launched_pids(self) -> set[int]:
        return self.supervisor._launched_pids

    @property
    def launched_pids(self) -> set[int]:
        """Set of PIDs launched directly by NEXORA."""
        return self.supervisor.launched_pids

    @staticmethod
    def _sanitize_executable_path(raw_path: Any) -> str | None:
        return WindowsAppCatalog.sanitize_executable_path(raw_path)

    def list_installed_apps(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discover installed desktop applications across Windows Registry, App Paths, and Start Menu."""
        return self.catalog.list_installed_apps(force_refresh=force_refresh)

    def find_app(self, query: str) -> list[dict[str, Any]]:
        """Search catalog by application name, publisher, or executable path."""
        return self.catalog.find_app(query)

    def resolve_executable(self, target: str) -> Path:
        """Resolve an application name, alias, or path to a validated .exe Path."""
        return self.catalog.resolve_executable(target)

    def launch_app(self, app_name_or_path: str, arguments: list[str] | None = None) -> dict[str, Any]:
        """Launch a desktop application asynchronously without blocking NEXORA."""
        exe_path = self.catalog.resolve_executable(app_name_or_path)
        return self.supervisor.launch(exe_path, arguments=arguments)

    def get_running_processes(
        self, include_system: bool = False, limit: int | None = 100
    ) -> list[dict[str, Any]]:
        """List active processes, filtering out protected Windows system processes by default."""
        return self.supervisor.get_running_processes(include_system=include_system, limit=limit)

    def get_process_details(self, pid: int) -> dict[str, Any]:
        """Fetch detailed performance and runtime metrics for a specific process PID."""
        return self.supervisor.get_process_details(pid)

    def close_app(self, pid: int, force: bool = False) -> dict[str, Any]:
        """Terminate a running process, protecting critical Windows system processes."""
        return self.supervisor.close_app(pid, force=force)
