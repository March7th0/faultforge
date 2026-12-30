"""Registry of all 12 canonical FaultForge distributed-systems tasks."""

from __future__ import annotations

from faultforge.tasks.base import CheckResult, TaskSpec, VerifyResult, verify_task_code
from faultforge.tasks.blind import BLIND_TASKS
from faultforge.tasks.kv import KV_TASKS
from faultforge.tasks.raft import RAFT_TASKS
from faultforge.tasks.txn_crdt import TXN_CRDT_TASKS

__all__ = [
    "ALL_TASKS",
    "BLIND_TASKS",
    "TASKS_BY_ID",
    "CheckResult",
    "TaskSpec",
    "VerifyResult",
    "verify_task_code",
]

ALL_TASKS: tuple[TaskSpec, ...] = (*BLIND_TASKS, *RAFT_TASKS, *KV_TASKS, *TXN_CRDT_TASKS)
TASKS_BY_ID: dict[str, TaskSpec] = {t.task_id: t for t in ALL_TASKS}
