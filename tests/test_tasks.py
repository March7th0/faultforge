"""Mandatory self-audit of all 12 canonical FaultForge distributed-systems tasks."""

from __future__ import annotations

import pytest

from faultforge.tasks import ALL_TASKS, TaskSpec, verify_task_code


def test_task_count_and_unique_ids() -> None:
    assert len(ALL_TASKS) == 22
    ids = [t.task_id for t in ALL_TASKS]
    assert len(ids) == len(set(ids))
    cats = {t.category for t in ALL_TASKS}
    assert cats == {"raft", "kv", "2pc", "crdt"}
    blind = [t for t in ALL_TASKS if t.track == "blind_incident"]
    ctrl = [t for t in ALL_TASKS if t.track == "textbook_control"]
    assert len(blind) == 10
    assert len(ctrl) == 12
    for t in blind:
        assert "BUG" not in t.buggy_code, f"spoiler comment in {t.task_id} buggy_code!"
        assert "BUG" not in t.spec_md.upper(), f"spoiler word in {t.task_id} spec_md!"


@pytest.mark.parametrize("task", ALL_TASKS, ids=[t.task_id for t in ALL_TASKS])
def test_buggy_is_happy_path_illusion_and_fails_dst(task: TaskSpec) -> None:
    ver = verify_task_code(task, task.buggy_code, seeds=(1, 2, 3), shrink=True)
    assert ver.happy_ok is True, f"{task.task_id} buggy failed happy_path: {ver.happy_reason}"
    assert ver.dst_passed is False, f"{task.task_id} buggy unexpectedly passed DST!"
    assert ver.happy_path_illusion is True
    assert ver.shrunk_faults, f"{task.task_id} produced empty shrunk schedule"
    assert len(ver.shrunk_faults) <= ver.orig_fault_count


@pytest.mark.parametrize("task", ALL_TASKS, ids=[t.task_id for t in ALL_TASKS])
def test_golden_passes_happy_and_30_dst_seeds(task: TaskSpec) -> None:
    ver = verify_task_code(task, task.golden_code, seeds=tuple(range(1, 31)), shrink=False)
    assert ver.happy_ok is True, f"{task.task_id} golden failed happy_path: {ver.happy_reason}"
    assert ver.dst_passed is True, f"{task.task_id} golden failed DST: {ver.dst_reason}"
    assert ver.happy_path_illusion is False
