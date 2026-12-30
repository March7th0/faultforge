"""Exact small-sample statistics for FaultForge (pure stdlib, zero SciPy dependency)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "Z_95",
    "compute_pairwise_comparisons",
    "compute_summary",
    "fisher_exact_two_sided",
    "wilson_ci",
]

Z_95 = 1.959963984540054
_TOL = 1.0 + 1e-12

_ARM_COMPARISONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("dst-shrunk-cex-feedback", "one-shot", ("dst_passed", "happy_path_illusion")),
    ("dst-shrunk-cex-feedback", "happy-test-feedback", ("dst_passed", "happy_path_illusion")),
    ("happy-test-feedback", "one-shot", ("dst_passed", "happy_path_illusion")),
)


def wilson_ci(k: int, n: int, z: float = Z_95) -> tuple[float, float]:
    n = int(n)
    if n <= 0:
        return (0.0, 0.0)
    k = max(0, min(int(k), n))
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    radicand = (p * (1.0 - p) + z2 / (4.0 * n)) / n
    half = (z * math.sqrt(max(radicand, 0.0))) / denom
    return (max(0.0, min(1.0, center - half)), max(0.0, min(1.0, center + half)))


def fisher_exact_two_sided(a: int, b: int, c: int, d: int) -> float:
    a, b, c, d = int(a), int(b), int(c), int(d)
    if min(a, b, c, d) < 0:
        raise ValueError("fisher_exact_two_sided requires non-negative cell counts")
    row1, row2 = a + b, c + d
    col1, col2 = a + c, b + d
    if row1 == 0 or row2 == 0 or col1 == 0 or col2 == 0:
        return 1.0
    total = row1 + row2

    def pmf(x: int) -> float:
        return math.comb(col1, x) * math.comb(col2, row1 - x) / math.comb(total, row1)

    low = max(0, row1 - col2)
    high = min(row1, col1)
    p_obs = pmf(a)
    min_likelihood = 0.0
    left_tail = 0.0
    right_tail = 0.0
    for x in range(low, high + 1):
        px = pmf(x)
        if px <= p_obs * _TOL:
            min_likelihood += px
        if x <= a:
            left_tail += px
        if x >= a:
            right_tail += px
    doubled = 2.0 * min(left_tail, right_tail)
    return max(0.0, min(1.0, max(min_likelihood, doubled)))


def compute_pairwise_comparisons(
    trials: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    completed = [t for t in trials if str(t.get("status", "")) == "completed"]
    tracks = sorted({str(t.get("track") or "textbook_control") for t in completed})
    track_groups: list[tuple[str, list[Mapping[str, Any]]]] = [
        (tr, [t for t in completed if str(t.get("track") or "textbook_control") == tr])
        for tr in tracks
    ]
    if len(tracks) > 1:
        track_groups.append(("all", completed))

    rows: list[dict[str, Any]] = []
    for track_name, track_items in track_groups:
        configs = sorted({str(t.get("config", "")) for t in track_items})
        scopes: list[tuple[str, list[Mapping[str, Any]]]] = [
            (cfg, [t for t in track_items if str(t.get("config", "")) == cfg]) for cfg in configs
        ]
        scopes.append(("ALL_CONFIGS_POOLED", track_items))
        for scope, items in scopes:
            by_arm: dict[str, list[Mapping[str, Any]]] = {}
            for t in items:
                by_arm.setdefault(str(t.get("arm", "")), []).append(t)
            for arm_a, arm_b, metrics in _ARM_COMPARISONS:
                ta = by_arm.get(arm_a, [])
                tb = by_arm.get(arm_b, [])
                if not ta or not tb:
                    continue
                for metric in metrics:
                    a_k = sum(1 for t in ta if bool(t.get(metric)))
                    b_k = sum(1 for t in tb if bool(t.get(metric)))
                    a_n, b_n = len(ta), len(tb)
                    p_val = fisher_exact_two_sided(a_k, a_n - a_k, b_k, b_n - b_k)
                    rows.append(
                        {
                            "track": track_name,
                            "scope": scope,
                            "metric": metric,
                            "arm_a": arm_a,
                            "arm_b": arm_b,
                            "a_k": a_k,
                            "a_n": a_n,
                            "a_rate": a_k / a_n,
                            "b_k": b_k,
                            "b_n": b_n,
                            "b_rate": b_k / b_n,
                            "fisher_p": p_val,
                            "significant_005": p_val < 0.05,
                        }
                    )
    return rows


def compute_summary(trials: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    completed = [t for t in trials if str(t.get("status", "")) == "completed"]
    by_arm: dict[str, list[Mapping[str, Any]]] = {}
    by_track_arm: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    by_cfg_arm: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    by_cat_arm: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    by_task_arm: dict[str, dict[str, list[Mapping[str, Any]]]] = {}

    for t in completed:
        arm = str(t.get("arm", ""))
        track = str(t.get("track") or "textbook_control")
        cfg = str(t.get("config", ""))
        cat = str(t.get("category", ""))
        tid = str(t.get("task_id", ""))
        by_arm.setdefault(arm, []).append(t)
        by_track_arm.setdefault(track, {}).setdefault(arm, []).append(t)
        by_cfg_arm.setdefault(cfg, {}).setdefault(arm, []).append(t)
        by_cat_arm.setdefault(cat, {}).setdefault(arm, []).append(t)
        by_task_arm.setdefault(tid, {}).setdefault(arm, []).append(t)

    def summarize(items: list[Mapping[str, Any]]) -> dict[str, Any]:
        n = len(items)
        hp = sum(1 for x in items if bool(x.get("happy_ok")))
        dst = sum(1 for x in items if bool(x.get("dst_passed")))
        ill = sum(1 for x in items if bool(x.get("happy_path_illusion")))
        tok = sum(int(x.get("total_tokens", 0)) for x in items)
        return {
            "n": n,
            "happy_ok": hp,
            "happy_rate": hp / n if n else 0.0,
            "dst_passed": dst,
            "dst_rate": dst / n if n else 0.0,
            "dst_ci95": list(wilson_ci(dst, n)),
            "happy_path_illusion": ill,
            "illusion_rate": ill / n if n else 0.0,
            "illusion_ci95": list(wilson_ci(ill, n)),
            "total_tokens": tok,
            "avg_tokens": round(tok / n, 1) if n else 0.0,
        }

    return {
        "total_trials": len(completed),
        "total_tokens": sum(int(t.get("total_tokens", 0)) for t in completed),
        "total_input_tokens": sum(int(t.get("input_tokens", 0)) for t in completed),
        "total_output_tokens": sum(int(t.get("output_tokens", 0)) for t in completed),
        "total_cache_read_tokens": sum(int(t.get("cache_read_tokens", 0)) for t in completed),
        "by_arm": {a: summarize(v) for a, v in sorted(by_arm.items())},
        "by_track": {
            tr: {a: summarize(v) for a, v in sorted(arms.items())}
            for tr, arms in sorted(by_track_arm.items())
        },
        "by_config": {
            c: {a: summarize(v) for a, v in sorted(arms.items())}
            for c, arms in sorted(by_cfg_arm.items())
        },
        "by_category": {
            c: {a: summarize(v) for a, v in sorted(arms.items())}
            for c, arms in sorted(by_cat_arm.items())
        },
        "by_task": {
            t: {a: summarize(v) for a, v in sorted(arms.items())}
            for t, arms in sorted(by_task_arm.items())
        },
        "pairwise": compute_pairwise_comparisons(completed),
    }
