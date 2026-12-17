"""Manages single-tenant active agent task execution and FIFO queue draining."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import BackgroundTasks

from backend.app.agent.orchestrator import AgentOrchestrator
from backend.app.agent.state_manager import StateManager
from backend.app.core.exceptions import (
    ApprovalInvalidatedException,
    TaskRunnerBusyException,
)
from backend.app.models.agent import AgentTask, TaskStatus
from backend.app.permissions.manager import PermissionManager

logger = logging.getLogger("nexora.task_manager")

_TERMINAL_STATES = (TaskStatus.CANCELLED, TaskStatus.COMPLETED, TaskStatus.FAILED)


class TaskManager:
    """Manages active task lifecycle and concurrency bounds (max 1 active task)."""

    def __init__(
        self,
        state_manager: StateManager,
        orchestrator: AgentOrchestrator,
        permissions: PermissionManager,
    ):
        self.state_manager = state_manager
        self.orchestrator = orchestrator
        self.permissions = permissions
        self._task_lock = asyncio.Lock()
        self._active_task_id: str | None = None
        self._running_task: asyncio.Task[Any] | None = None
        self._pending_queue: list[str] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    @property
    def is_busy(self) -> bool:
        """Whether a task is currently executing."""
        return self._task_lock.locked()

    @property
    def active_task_id(self) -> str | None:
        return self._active_task_id

    @property
    def queued_task_ids(self) -> list[str]:
        return list(self._pending_queue)

    def get_queue_position(self, task_id: str) -> int:
        """Return 1-based queue position if task is waiting, else 0."""
        try:
            return self._pending_queue.index(task_id) + 1
        except ValueError:
            return 0

    def _spawn_tracked(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def _wait_for_lock_release(self, timeout: float = 0.5) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout
        while self._task_lock.locked() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.02)
        return not self._task_lock.locked()

    async def _execute_with_lock(self, task_id: str, pre_authorized_step_id: int | None = None) -> None:
        """Background wrapper acquiring the single-task execution lock."""
        async with self._task_lock:
            self._active_task_id = task_id
            self._running_task = asyncio.current_task()
            logger.info("Acquired task execution lock for %s", task_id)
            try:
                await self.orchestrator.run_task(task_id, pre_authorized_step_id=pre_authorized_step_id)
            except asyncio.CancelledError:
                logger.info("Task %s background execution was cancelled.", task_id)
                try:
                    current = await self.state_manager.get_task(task_id)
                    if current.status not in _TERMINAL_STATES:
                        await self.state_manager.transition_state(
                            task_id,
                            TaskStatus.CANCELLED,
                            error_message="Cancelled by user.",
                        )
                except Exception:
                    pass
                raise
            except Exception as exc:
                logger.exception("Unexpected exception in background orchestrator for %s: %s", task_id, exc)
                try:
                    current = await self.state_manager.get_task(task_id)
                    if current.status not in _TERMINAL_STATES:
                        await self.state_manager.transition_state(
                            task_id,
                            TaskStatus.FAILED,
                            error_message=f"Unhandled engine error: {exc}",
                        )
                except Exception:
                    pass
            finally:
                self._active_task_id = None
                self._running_task = None
                logger.info("Released task execution lock for %s", task_id)
                if self._pending_queue:
                    self._spawn_tracked(self._drain_next_queued())

    async def _drain_next_queued(self) -> None:
        """Start the next non-cancelled queued task after the current lock is released."""
        await asyncio.sleep(0)
        while self._pending_queue and not self._task_lock.locked():
            next_id = self._pending_queue.pop(0)
            try:
                next_task = await self.state_manager.get_task(next_id)
                if next_task.status == TaskStatus.CANCELLED:
                    continue
            except Exception:
                continue
            logger.info("Dispatching queued task %s (%d remaining in queue)", next_id, len(self._pending_queue))
            await self._execute_with_lock(next_id)
            return

    async def _reclaim_if_terminal_locked(self) -> None:
        if not self._task_lock.locked():
            return
        if self._active_task_id:
            try:
                active = await self.state_manager.get_task(self._active_task_id)
                if active.status in _TERMINAL_STATES:
                    logger.warning(
                        "Lock held for terminal task %s (%s). Cancelling runner to release cleanly...",
                        self._active_task_id,
                        active.status,
                    )
                    if self._running_task and not self._running_task.done():
                        self._running_task.cancel()
                    await self._wait_for_lock_release(timeout=0.5)
            except Exception as exc:
                logger.warning("Error checking active task terminal status: %s", exc)
        elif self._running_task is None or self._running_task.done():
            await self._wait_for_lock_release(timeout=0.1)

    async def create_and_start_task(
        self,
        prompt: str,
        background_tasks: BackgroundTasks,
        model_profile_id: str | None = None,
        queue_if_busy: bool = False,
    ) -> AgentTask:
        """Create a new task and dispatch background execution (or enqueue if queue_if_busy=True)."""
        await self._reclaim_if_terminal_locked()

        if self._task_lock.locked():
            if not queue_if_busy:
                logger.warning("Rejecting task creation: TaskManager is currently running task %s", self._active_task_id)
                raise TaskRunnerBusyException(
                    message=f"Agent capacity busy (task {self._active_task_id} is running). Try again once it completes."
                )

            task = await self.state_manager.create_task(prompt, model_profile_id=model_profile_id)
            self._pending_queue.append(task.task_id)
            pos = len(self._pending_queue)
            active_desc = self._active_task_id or "current task"
            if self._active_task_id:
                try:
                    active_task = await self.state_manager.get_task(self._active_task_id)
                    active_desc = f'"{active_task.prompt[:60]}" ({self._active_task_id})'
                except Exception:
                    pass
            await self.state_manager.update_live_thinking(
                task.task_id,
                f'Queued at position #{pos}.\nWaiting for active task: {active_desc}\nNext up: "{prompt[:80]}"',
                persist=False,
            )
            logger.info("Queued task %s at position #%d behind %s", task.task_id, pos, self._active_task_id)
            return task

        task = await self.state_manager.create_task(prompt, model_profile_id=model_profile_id)
        background_tasks.add_task(self._execute_with_lock, task.task_id)
        return task

    async def submit_approval(
        self,
        task_id: str,
        approval_id: str,
        approved: bool,
        background_tasks: BackgroundTasks,
    ) -> AgentTask:
        """Process human approval decision and resume execution if approved."""
        task = await self.state_manager.get_task(task_id)
        if task.status != TaskStatus.WAITING_APPROVAL or not task.pending_approval:
            raise ApprovalInvalidatedException("Task is not currently waiting for approval.")

        step_id = task.pending_approval.step_id
        step = next((s for s in task.plan.steps if s.step_id == step_id), None) if task.plan else None
        if not step:
            raise ApprovalInvalidatedException(f"Step {step_id} associated with approval not found in plan.")

        if await self.state_manager.check_approval_expired(task_id):
            raise ApprovalInvalidatedException("Approval window of 10 minutes has expired.")

        self.permissions.verify_decision(task, step, approval_id, approved)

        if not approved:
            await self.state_manager.clear_pending_approval(task_id)
            await self.state_manager.transition_state(task_id, TaskStatus.REJECTED, error_message="User rejected tool execution.")
            return await self.state_manager.transition_state(task_id, TaskStatus.FAILED, error_message="Step rejected by user.")

        await self.state_manager.clear_pending_approval(task_id)
        task = await self.state_manager.transition_state(task_id, TaskStatus.APPROVED)
        background_tasks.add_task(self._execute_with_lock, task_id, step_id)
        return task

    async def cancel_task(self, task_id: str) -> AgentTask:
        """Cancel a task if it is active or queued."""
        if task_id in self._pending_queue:
            self._pending_queue.remove(task_id)
        try:
            task = await self.state_manager.transition_state(task_id, TaskStatus.CANCELLED, error_message="Cancelled by user.")
        except Exception:
            task = await self.state_manager.get_task(task_id)

        if self._active_task_id == task_id and self._running_task and not self._running_task.done():
            logger.info("Immediately cancelling running background asyncio task for %s", task_id)
            self._running_task.cancel()
            await self._wait_for_lock_release(timeout=0.5)

        return task
