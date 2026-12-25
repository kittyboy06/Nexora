"""Task dispatcher bridging schedule triggers into standard AgentTasks with capacity guards."""

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Any, Optional

from backend.app.agent.state_manager import ACTIVE_STATES
from backend.app.agent.task_manager import TaskManager
from backend.app.core.config import get_settings
from backend.app.core.exceptions import TaskRunnerBusyException
from backend.app.models.agent import TaskStatus
from backend.app.scheduler.clock import Clock
from backend.app.scheduler.models import (
    ConcurrencyPolicy,
    RunStatus,
    Schedule,
    ScheduleRun,
    ScheduleStatus,
    TriggerType,
    compute_template_hash,
)
from backend.app.scheduler.recurrence import RecurrenceEngine
from backend.app.scheduler.store import ScheduleStore

logger = logging.getLogger("nexora.scheduler.dispatcher")

_TERMINAL_TASK_TO_RUN = {
    TaskStatus.COMPLETED: (RunStatus.COMPLETED, None),
    TaskStatus.CANCELLED: (RunStatus.FAILED, "Task was cancelled."),
    TaskStatus.FAILED: (RunStatus.FAILED, "Task failed."),
    TaskStatus.REJECTED: (RunStatus.FAILED, "Task step rejected by operator."),
    TaskStatus.EXPIRED: (RunStatus.EXPIRED_APPROVAL, "Operator approval expired after timeout."),
    TaskStatus.INTERRUPTED: (RunStatus.INTERRUPTED, "Task was interrupted by restart."),
}


class TaskDispatcher:
    """Dispatches scheduled executions to TaskManager with capacity & drift guards."""

    def __init__(self, store: ScheduleStore, task_manager: TaskManager, clock: Clock):
        self.store = store
        self.task_manager = task_manager
        self.clock = clock
        self._monitor_tasks: set[asyncio.Task[Any]] = set()
        self._dispatch_lock = asyncio.Lock()

    def _spawn_monitor(self, run_id: str, task_id: str) -> None:
        task = asyncio.create_task(self._monitor_execution(run_id, task_id))
        self._monitor_tasks.add(task)
        task.add_done_callback(self._monitor_tasks.discard)

    async def shutdown(self) -> None:
        """Cancel and await any background execution monitors cleanly on shutdown."""
        pending = list(self._monitor_tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._monitor_tasks.clear()

    def _record_non_dispatched_run(
        self,
        schedule_id: str,
        scheduled_for: datetime,
        now: datetime,
        status: RunStatus,
        error_message: str,
    ) -> Optional[ScheduleRun]:
        run = self.store.acquire_run_lease(
            schedule_id=schedule_id,
            scheduled_for=scheduled_for,
            clock_now=now,
            initial_status=status,
        )
        if run:
            run = self.store.update_run(
                run_id=run.run_id,
                status=status,
                finished_at=now,
                error_message=error_message,
            )
        return run

    def _advance_schedule(self, schedule: Schedule, scheduled_for: datetime, now: datetime) -> None:
        """Advance schedule's last_run_at and next_run_at."""
        schedule.last_run_at = scheduled_for
        schedule.updated_at = now
        if schedule.trigger_type == TriggerType.ONE_SHOT:
            schedule.status = ScheduleStatus.COMPLETED
            schedule.next_run_at = None
        else:
            schedule.next_run_at = RecurrenceEngine.calculate_next_run(
                trigger_type=schedule.trigger_type,
                trigger_expression=schedule.trigger_expression,
                timezone_str=schedule.timezone,
                reference_utc=now,
                last_run_at=scheduled_for,
            )
        self.store.update_schedule(schedule)

    async def dispatch_due_schedule(
        self, schedule: Schedule, scheduled_for: datetime
    ) -> Optional[ScheduleRun]:
        """Evaluate and dispatch a due schedule tick with drift, capacity, and lease guards."""
        async with self._dispatch_lock:
            now = self.clock.now_utc()

            current_hash = compute_template_hash(schedule.prompt_template, schedule.model_profile_id)
            if current_hash != schedule.template_hash:
                logger.warning("Template drift detected for schedule '%s' (%s). Pausing.", schedule.name, schedule.id)
                schedule.status = ScheduleStatus.PAUSED_INVALIDATED
                schedule.updated_at = now
                self.store.update_schedule(schedule)
                return self._record_non_dispatched_run(
                    schedule.id,
                    scheduled_for,
                    now,
                    RunStatus.SKIPPED,
                    "Template or model profile drift detected. Schedule paused for safety review.",
                )

            if self.task_manager.is_busy:
                if schedule.concurrency_policy == ConcurrencyPolicy.SKIP_BUSY:
                    logger.info("Capacity busy. Skipping tick for schedule '%s' per SKIP_BUSY.", schedule.name)
                    run = self._record_non_dispatched_run(
                        schedule.id,
                        scheduled_for,
                        now,
                        RunStatus.BLOCKED_BUSY,
                        "Execution skipped: agent task runner is busy.",
                    )
                    self._advance_schedule(schedule, scheduled_for, now)
                    return run

                if schedule.concurrency_policy == ConcurrencyPolicy.RETRY_GRACE:
                    grace_delta = timedelta(seconds=schedule.retry_grace_seconds)
                    if now > (scheduled_for + grace_delta):
                        logger.warning(
                            "Grace window (%ss) expired for schedule '%s'. Marking BLOCKED_BUSY.",
                            schedule.retry_grace_seconds,
                            schedule.name,
                        )
                        run = self._record_non_dispatched_run(
                            schedule.id,
                            scheduled_for,
                            now,
                            RunStatus.BLOCKED_BUSY,
                            f"Agent capacity busy: retry grace window ({schedule.retry_grace_seconds}s) expired.",
                        )
                        self._advance_schedule(schedule, scheduled_for, now)
                        return run
                    logger.info("Capacity busy for '%s'. Retrying within grace window.", schedule.name)
                    return None

            run = self.store.acquire_run_lease(
                schedule_id=schedule.id,
                scheduled_for=scheduled_for,
                clock_now=now,
                initial_status=RunStatus.DISPATCHED,
            )
            if run is None:
                return None

            try:
                task = await self.task_manager.state_manager.create_task(
                    prompt=schedule.prompt_template,
                    model_profile_id=schedule.model_profile_id,
                )
                self.store.update_run(run_id=run.run_id, status=RunStatus.DISPATCHED, task_id=task.task_id)
                run.task_id = task.task_id
            except Exception as exc:
                logger.exception("Failed to create agent task for schedule '%s': %s", schedule.name, exc)
                self.store.update_run(
                    run_id=run.run_id,
                    status=RunStatus.FAILED,
                    finished_at=now,
                    error_message=f"Failed to create agent task: {exc}",
                )
                self._advance_schedule(schedule, scheduled_for, now)
                return run

            self._advance_schedule(schedule, scheduled_for, now)
            self._spawn_monitor(run.run_id, task.task_id)
            await asyncio.sleep(0)
            return run

    async def trigger_manual_run(self, schedule_id: str) -> ScheduleRun:
        """Trigger an out-of-band immediate manual run of an existing schedule."""
        async with self._dispatch_lock:
            schedule = self.store.get_schedule(schedule_id)
            if not schedule:
                raise ValueError(f"Schedule '{schedule_id}' not found.")

            if self.task_manager.is_busy:
                raise TaskRunnerBusyException(
                    message=f"Agent capacity is currently busy. Cannot trigger '{schedule.name}' right now."
                )

            now = self.clock.now_utc()
            run = self.store.acquire_run_lease(
                schedule_id=schedule.id,
                scheduled_for=now,
                clock_now=now,
                initial_status=RunStatus.DISPATCHED,
            )
            if not run:
                raise RuntimeError("Failed to acquire run lease for manual trigger.")

            task = await self.task_manager.state_manager.create_task(
                prompt=schedule.prompt_template,
                model_profile_id=schedule.model_profile_id,
            )
            self.store.update_run(run_id=run.run_id, status=RunStatus.DISPATCHED, task_id=task.task_id)
            run.task_id = task.task_id

            schedule.last_run_at = now
            schedule.updated_at = now
            self.store.update_schedule(schedule)

            self._spawn_monitor(run.run_id, task.task_id)
            await asyncio.sleep(0)
            return run

    async def _monitor_execution(self, run_id: str, task_id: str) -> None:
        """Monitor task until a terminal status (across approvals/resumptions) and finalize ScheduleRun."""
        approval_timeout_seconds = getattr(get_settings(), "APPROVAL_EXPIRATION_SECONDS", 600.0)
        try:
            await self.task_manager._execute_with_lock(task_id)

            task = await self.task_manager.state_manager.get_task(task_id)
            while task and task.status in ACTIVE_STATES:
                if task.status == TaskStatus.WAITING_APPROVAL and task.pending_approval:
                    now_utc = self.clock.now_utc()
                    is_expired = bool(
                        (task.pending_approval.expires_at and now_utc >= task.pending_approval.expires_at)
                        or (
                            task.pending_approval.created_at
                            and (now_utc - task.pending_approval.created_at).total_seconds() >= approval_timeout_seconds
                        )
                    )
                    if is_expired:
                        logger.warning("Approval for task %s expired. Cancelling task.", task_id)
                        await self.task_manager.state_manager.transition_state(
                            task_id,
                            TaskStatus.CANCELLED,
                            error_message="Operator approval expired after timeout.",
                        )
                        self.store.update_run(
                            run_id=run_id,
                            status=RunStatus.EXPIRED_APPROVAL,
                            finished_at=now_utc,
                            error_message="Operator approval expired after timeout.",
                        )
                        return
                await asyncio.sleep(0.05)
                task = await self.task_manager.state_manager.get_task(task_id)

            now = self.clock.now_utc()
            if task and task.status in _TERMINAL_TASK_TO_RUN:
                run_status, default_err = _TERMINAL_TASK_TO_RUN[task.status]
                err_msg = None if run_status == RunStatus.COMPLETED else (task.error_message or default_err)
                self.store.update_run(
                    run_id=run_id,
                    status=run_status,
                    finished_at=now,
                    error_message=err_msg,
                )
        except asyncio.CancelledError:
            logger.info("Monitoring task for run %s was cancelled.", run_id)
        except Exception as exc:
            logger.exception("Error while monitoring task execution for run %s: %s", run_id, exc)
            self.store.update_run(
                run_id=run_id,
                status=RunStatus.FAILED,
                finished_at=self.clock.now_utc(),
                error_message=str(exc),
            )
