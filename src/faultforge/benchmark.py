"""Benchmark harness for FaultForge: 3 arms × 3 native configs × 12 tasks × 3 repeats = 324 trials.

Configs (strict zero-fallback native M Plan):
  - `minimax-m3.1-flash` (`minimax/MiniMax-M3.1-Flash`)
  - `minimax-m4-low` (`minimax/MiniMax-M4`, `--effort low`)
  - `minimax-m4-high` (`minimax/MiniMax-M4`, `--effort high`)

Arms:
  - `one-shot`: 1 turn, no feedback
  - `happy-test-feedback`: up to 3 turns, receives happy-path test result ONLY (no DST CEX)
  - `dst-shrunk-cex-feedback`: up to 3 turns, receives ddmin-shrunk fault schedule + invariant witness!
"""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from faultforge.runner import McodeExecRunner, TurnResult, extract_python_code
from faultforge.stats import compute_summary
from faultforge.tasks import ALL_TASKS, TaskSpec, VerifyResult, verify_task_code

__all__ = ["ARMS", "CONFIGS", "ModelConfig", "run_benchmark"]


@dataclass(frozen=True)
class ModelConfig:
    name: str
    model: str
    effort: str | None = None


CONFIGS: tuple[ModelConfig, ...] = (
    ModelConfig("minimax-m3.1-flash", "minimax/MiniMax-M3.1-Flash", None),
    ModelConfig("minimax-m4-low", "minimax/MiniMax-M4", "low"),
    ModelConfig("minimax-m4-high", "minimax/MiniMax-M4", "high"),
)

ARMS: tuple[str, ...] = (
    "one-shot",
    "happy-test-feedback",
    "dst-shrunk-cex-feedback",
)

_INITIAL_PROMPT = """You are fixing a subtle distributed-systems bug in Python.

## Task: {title_en} (`{task_id}`)
{spec_md}

## Buggy Implementation (`{class_name}`)
```python
{buggy_code}
```

## Rules
1. Output ONE self-contained ```python code block implementing the fixed `{class_name}` class.
2. Keep the exact class name, method signatures, and attribute conventions.
3. Preserve healthy happy-path behavior AND satisfy safety/liveness under partitions, crashes/restarts, duplicates, reordering, and clock skew.
4. Pure Python stdlib only. Do not invoke shell commands or edit workspace files.
"""

_HAPPY_FEEDBACK_PROMPT = """Your previous `{class_name}` implementation was checked against the basic happy-path test suite.

- Happy-path status: `{happy_status}`
- Happy-path detail: {happy_reason}

Please double-check edge cases and failure modes (network partitions, crashes/restarts, duplicate messages, clock skew, concurrent tie-breaks) and output an improved complete ```python block for `{class_name}`.
"""

_DST_FEEDBACK_PROMPT = """Your previous `{class_name}` implementation **FAILED** deterministic simulation testing (DST)!

- Happy-path status: `{happy_status}` (note: happy-path tests often miss distributed safety bugs!)
- DST status: `FAIL` (seed={seed})
- Violation: {dst_reason}
- Minimal `ddmin`-shrunk fault schedule ({shrunk_n} of {orig_n} events):
{shrunk_events}

Please fix the root distributed-systems invariant bug and output ONE complete ```python block for `{class_name}`.
"""


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _format_faults(faults: list[dict[str, Any]]) -> str:
    if not faults:
        return "  (no fault events)"
    return "\n".join(
        f"  {i + 1}. t={f['tick']} `{f['kind']}`({', '.join(repr(a) for a in f['args'])})"
        for i, f in enumerate(faults)
    )


def _run_one_trial(
    cfg: ModelConfig,
    task: TaskSpec,
    arm: str,
    repeat: int,
    raw_dir: Path,
    prompt_cwd: Path,
    runner: McodeExecRunner,
    worker_sem: threading.Semaphore,
    *,
    llm_timeout_s: int = 180,
) -> dict[str, Any]:
    max_turns = 1 if arm == "one-shot" else 3
    trial_id = f"{cfg.name}__{task.task_id}__{arm}__r{repeat}"

    session_id: str | None = None
    total_in = 0
    total_out = 0
    total_cache = 0
    total_tok = 0
    total_dur_ms = 0.0
    turns_log: list[dict[str, Any]] = []
    last_ver: VerifyResult | None = None
    last_code = ""

    for turn_idx in range(1, max_turns + 1):
        if turn_idx == 1:
            prompt = _INITIAL_PROMPT.format(
                title_en=task.title_en,
                task_id=task.task_id,
                spec_md=task.spec_md,
                class_name=task.class_name,
                buggy_code=task.buggy_code.strip(),
            )
            use_session: str | None = None
        elif arm == "happy-test-feedback":
            assert last_ver is not None
            prompt = _HAPPY_FEEDBACK_PROMPT.format(
                class_name=task.class_name,
                happy_status="PASS" if last_ver.happy_ok else "FAIL",
                happy_reason=last_ver.happy_reason,
            )
            use_session = session_id
        else:
            assert last_ver is not None
            prompt = _DST_FEEDBACK_PROMPT.format(
                class_name=task.class_name,
                happy_status="PASS" if last_ver.happy_ok else "FAIL",
                seed=last_ver.failing_seed,
                dst_reason=last_ver.dst_reason,
                shrunk_n=len(last_ver.shrunk_faults),
                orig_n=last_ver.orig_fault_count,
                shrunk_events=_format_faults(last_ver.shrunk_faults),
            )
            use_session = session_id

        turn_res: TurnResult = runner.run_turn(
            prompt=prompt,
            model=cfg.model,
            session_id=use_session,
            cwd=prompt_cwd,
            timeout_s=llm_timeout_s,
            effort=cfg.effort,
        )
        total_in += turn_res.input_tokens
        total_out += turn_res.output_tokens
        total_cache += turn_res.cache_read_tokens
        total_tok += turn_res.total_tokens
        total_dur_ms += turn_res.duration_ms
        session_id = turn_res.session_id or session_id

        code = extract_python_code(turn_res.raw_output)
        last_code = code
        with worker_sem:
            ver = verify_task_code(task, code, seeds=tuple(range(1, 21)), shrink=(arm == "dst-shrunk-cex-feedback"))
        last_ver = ver

        turns_log.append(
            {
                "turn": turn_idx,
                "model": cfg.model,
                "effort": cfg.effort,
                "actual_model": turn_res.actual_model,
                "provider_kind": turn_res.provider_kind,
                "input_tokens": turn_res.input_tokens,
                "output_tokens": turn_res.output_tokens,
                "cache_read_tokens": turn_res.cache_read_tokens,
                "total_tokens": turn_res.total_tokens,
                "llm_duration_ms": turn_res.duration_ms,
                "happy_ok": ver.happy_ok,
                "dst_passed": ver.dst_passed,
                "happy_path_illusion": ver.happy_path_illusion,
                "dst_reason": ver.dst_reason[:400],
                "orig_fault_count": ver.orig_fault_count,
                "shrunk_fault_count": len(ver.shrunk_faults),
            }
        )

        if arm == "happy-test-feedback" and ver.happy_ok:
            break
        if arm == "dst-shrunk-cex-feedback" and ver.dst_passed and ver.happy_ok:
            break

    assert last_ver is not None
    record: dict[str, Any] = {
        "trial_id": trial_id,
        "status": "completed",
        "config": cfg.name,
        "model": cfg.model,
        "effort": cfg.effort,
        "task_id": task.task_id,
        "category": task.category,
        "track": task.track,
        "arm": arm,
        "repeat": repeat,
        "happy_ok": last_ver.happy_ok,
        "dst_passed": last_ver.dst_passed,
        "happy_path_illusion": last_ver.happy_path_illusion,
        "dst_reason": last_ver.dst_reason[:400],
        "orig_fault_count": last_ver.orig_fault_count,
        "shrunk_fault_count": len(last_ver.shrunk_faults),
        "turns_used": len(turns_log),
        "input_tokens": total_in,
        "output_tokens": total_out,
        "cache_read_tokens": total_cache,
        "total_tokens": total_tok,
        "duration_ms": round(total_dur_ms, 3),
        "turn_models": [t["model"] for t in turns_log],
        "turn_actual_models": [t["actual_model"] for t in turns_log],
        "final_code_len": len(last_code),
        "turns": turns_log,
    }
    _atomic_write_json(raw_dir / f"{trial_id}.json", record)
    return record


def build_task_buggy_timelines() -> list[dict[str, Any]]:
    """Precompute canonical shrunk buggy timelines for the interactive SVG viewer."""

    items: list[dict[str, Any]] = []
    for task in ALL_TASKS:
        ver = verify_task_code(task, task.buggy_code, seeds=(1,), shrink=True)
        items.append(
            {
                "task_id": task.task_id,
                "category": task.category,
                "track": task.track,
                "title_zh": task.title_zh,
                "title_en": task.title_en,
                "dst_reason": ver.dst_reason,
                "orig_fault_count": ver.orig_fault_count,
                "shrunk_faults": ver.shrunk_faults,
                "violation_tick": ver.violation_tick,
                "trace": ver.trace,
            }
        )
    return items


def run_benchmark(
    results_dir: Path,
    *,
    configs: tuple[ModelConfig, ...] = CONFIGS,
    arms: tuple[str, ...] = ARMS,
    tasks: tuple[TaskSpec, ...] = ALL_TASKS,
    repeats: int = 3,
    llm_concurrency: int = 6,
    worker_concurrency: int = 4,
    resume: bool = True,
    llm_timeout_s: int = 180,
) -> dict[str, Any]:
    raw_dir = results_dir / "raw"
    prompt_cwd = results_dir / "tmp" / "mcode_cwd"
    raw_dir.mkdir(parents=True, exist_ok=True)
    prompt_cwd.mkdir(parents=True, exist_ok=True)

    runner = McodeExecRunner()
    worker_sem = threading.Semaphore(max(1, worker_concurrency))

    work: list[tuple[ModelConfig, TaskSpec, str, int]] = []
    cached: list[dict[str, Any]] = []
    for cfg in configs:
        for task in tasks:
            for arm in arms:
                for r in range(1, repeats + 1):
                    tid = f"{cfg.name}__{task.task_id}__{arm}__r{r}"
                    out_file = raw_dir / f"{tid}.json"
                    if resume and out_file.is_file():
                        try:
                            rec = json.loads(out_file.read_text(encoding="utf-8"))
                            if rec.get("status") == "completed" and rec.get("trial_id"):
                                rec.setdefault("track", task.track)
                                cached.append(rec)
                                continue
                        except (json.JSONDecodeError, OSError):
                            pass
                    work.append((cfg, task, arm, r))

    total_expected = len(cached) + len(work)
    print(
        f"[faultforge] total={total_expected} cached={len(cached)} pending={len(work)} "
        f"llm_conc={llm_concurrency} worker_conc={worker_concurrency}",
        flush=True,
    )

    records: list[dict[str, Any]] = list(cached)
    errors: list[str] = []
    done = len(cached)
    auth_abort = threading.Event()
    t0 = time.perf_counter()

    def _run_item(item: tuple[ModelConfig, TaskSpec, str, int]) -> dict[str, Any]:
        if auth_abort.is_set():
            raise RuntimeError("aborted due to earlier authentication failure")
        cfg, task, arm, r = item
        return _run_one_trial(
            cfg, task, arm, r, raw_dir, prompt_cwd, runner, worker_sem, llm_timeout_s=llm_timeout_s
        )

    if work:
        with ThreadPoolExecutor(max_workers=max(1, llm_concurrency)) as pool:
            futs = {pool.submit(_run_item, it): it for it in work}
            for fut in as_completed(futs):
                cfg, task, arm, r = futs[fut]
                try:
                    rec = fut.result()
                    records.append(rec)
                    done += 1
                    if done % 10 == 0 or done == total_expected or total_expected <= 6:
                        print(
                            f"[faultforge] {done}/{total_expected} "
                            f"({cfg.name} | {task.task_id} | {arm} r{r} -> "
                            f"dst={rec['dst_passed']} ill={rec['happy_path_illusion']} "
                            f"tok={rec['total_tokens']}) elapsed={time.perf_counter() - t0:.1f}s",
                            flush=True,
                        )
                except Exception as exc:  # noqa: BLE001
                    msg = f"{cfg.name}__{task.task_id}__{arm}__r{r}: {exc}"
                    errors.append(msg)
                    print(f"[faultforge][ERROR] {msg}", flush=True)
                    if "authentication required" in str(exc).lower():
                        auth_abort.set()

    records.sort(key=lambda r: str(r.get("trial_id", "")))
    summary = compute_summary(records)
    timelines = build_task_buggy_timelines()
    bundle = {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "expected_trials": total_expected,
        "completed_trials": len(records),
        "error_count": len(errors),
        "errors": errors[:25],
        "summary": summary,
        "timelines": timelines,
        "trials": [{k: v for k, v in r.items() if k != "turns"} for r in records],
    }
    _atomic_write_json(results_dir / "results.json", bundle)
    return bundle
