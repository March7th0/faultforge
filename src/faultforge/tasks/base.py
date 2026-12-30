"""Task specification & isolated execution helper for FaultForge."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from faultforge.shrinker import ddmin_shrink
from faultforge.sim import FaultEvent

__all__ = [
    "CheckResult",
    "TaskSpec",
    "VerifyResult",
    "load_impl_symbol",
    "verify_task_code",
]


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    reason: str
    trace: list[dict[str, Any]] = field(default_factory=list)
    faults_used: list[FaultEvent] = field(default_factory=list)
    violation_tick: int | None = None


@dataclass(frozen=True)
class VerifyResult:
    happy_ok: bool
    happy_reason: str
    dst_passed: bool
    dst_reason: str
    happy_path_illusion: bool
    failing_seed: int | None = None
    orig_fault_count: int = 0
    shrunk_faults: list[dict[str, Any]] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    violation_tick: int | None = None
    syntax_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    category: str  # "raft" | "kv" | "2pc" | "crdt"
    title_zh: str
    title_en: str
    spec_md: str
    class_name: str
    buggy_code: str
    golden_code: str
    run_happy: Callable[[Any], CheckResult]
    run_dst: Callable[[Any, list[FaultEvent], int], CheckResult]
    build_fault_schedule: Callable[[int], list[FaultEvent]]
    track: str = "textbook_control"


def load_impl_symbol(code: str, symbol_name: str) -> Any:
    """Compile and execute candidate Python module in a clean namespace."""

    ns: dict[str, Any] = {"__name__": "faultforge_candidate"}
    compiled = compile(code, "<candidate>", "exec")
    exec(compiled, ns, ns)  # noqa: S102
    if symbol_name not in ns:
        raise KeyError(f"missing required symbol {symbol_name!r} in submitted code")
    return ns[symbol_name]


def verify_task_code(
    task: TaskSpec,
    code: str,
    *,
    seeds: tuple[int, ...] = tuple(range(1, 21)),
    shrink: bool = True,
) -> VerifyResult:
    """Run happy-path check, multi-seed DST check, and ddmin shrinking on candidate code."""

    try:
        impl = load_impl_symbol(code, task.class_name)
    except Exception as exc:  # noqa: BLE001
        return VerifyResult(
            happy_ok=False,
            happy_reason=f"load error: {type(exc).__name__}: {exc}",
            dst_passed=False,
            dst_reason=f"load error: {type(exc).__name__}: {exc}",
            happy_path_illusion=False,
            syntax_error=f"{type(exc).__name__}: {exc}",
        )

    try:
        hp = task.run_happy(impl)
    except Exception as exc:  # noqa: BLE001
        hp = CheckResult(False, f"exception in happy_path: {type(exc).__name__}: {exc}")

    for seed in seeds:
        faults = task.build_fault_schedule(seed)
        try:
            res = task.run_dst(impl, copy.deepcopy(faults), seed)
        except Exception as exc:  # noqa: BLE001
            res = CheckResult(False, f"exception in dst(seed={seed}): {type(exc).__name__}: {exc}")
        if not res.ok:
            shrunk_list: list[FaultEvent] = faults
            final_res = res
            if shrink and len(faults) >= 2:
                def _is_failing(sub: list[FaultEvent], _s: int = seed) -> bool:
                    try:
                        return not task.run_dst(impl, sub, _s).ok
                    except Exception:  # noqa: BLE001
                        return True

                shrunk_list = ddmin_shrink(faults, _is_failing, max_evals=120)
                try:
                    shrunk_res = task.run_dst(impl, shrunk_list, seed)
                    if not shrunk_res.ok:
                        final_res = shrunk_res
                except Exception:  # noqa: BLE001
                    pass
            return VerifyResult(
                happy_ok=hp.ok,
                happy_reason=hp.reason,
                dst_passed=False,
                dst_reason=final_res.reason,
                happy_path_illusion=bool(hp.ok),
                failing_seed=seed,
                orig_fault_count=len(faults),
                shrunk_faults=[f.to_dict() for f in shrunk_list],
                trace=final_res.trace[:120],
                violation_tick=final_res.violation_tick,
            )

    return VerifyResult(
        happy_ok=hp.ok,
        happy_reason=hp.reason,
        dst_passed=True,
        dst_reason=f"passed all {len(seeds)} deterministic DST fault seeds",
        happy_path_illusion=False,
    )
