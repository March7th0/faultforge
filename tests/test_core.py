"""Unit tests for SimNetwork, linearizability checker, ddmin shrinker, runner, stats, and report."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from faultforge.linearizability import HistoryEvent, check_linearizable, kv_register_step, lock_step
from faultforge.report import render_html_report
from faultforge.runner import McodeExecRunner, extract_python_code
from faultforge.shrinker import ddmin_shrink
from faultforge.sim import FaultEvent, SimNetwork
from faultforge.stats import compute_summary, fisher_exact_two_sided, wilson_ci


def test_simnetwork_partition_crash_and_heal() -> None:
    net = SimNetwork(["n1", "n2"], seed=42, max_delay=1)
    net.partition(["n1"], ["n2"])
    net.send("n1", "n2", "PING", {})
    assert net.step() == []
    net.heal()
    net.send("n1", "n2", "PING", {"v": 1})
    got = net.step()
    assert len(got) == 1 and got[0].payload == {"v": 1}
    net.crash("n2")
    net.send("n1", "n2", "PING", {"v": 2})
    assert net.step() == []
    net.restart("n2")
    net.send("n1", "n2", "PING", {"v": 3})
    assert len(net.step()) == 1


def test_linearizability_kv_and_lock() -> None:
    valid_hist = [
        HistoryEvent("put", "x", 1, "ok", 1, 3, "c1"),
        HistoryEvent("get", "x", None, 1, 2, 4, "c2"),
    ]
    assert check_linearizable(valid_hist, kv_register_step, ()).linearizable is True

    stale_hist = [
        HistoryEvent("put", "x", "new", "ok", 1, 2, "c1"),
        HistoryEvent("get", "x", None, "old", 3, 4, "c2"),
    ]
    res = check_linearizable(stale_hist, kv_register_step, (("x", "old"),))
    assert res.linearizable is False

    bad_lock = [
        HistoryEvent("acquire", "lk", "c1", True, 0, 2, "c1"),
        HistoryEvent("acquire", "lk", "c2", True, 3, 5, "c2"),
    ]
    assert check_linearizable(bad_lock, lock_step, None).linearizable is False


def test_ddmin_shrinker_finds_minimal_subset() -> None:
    faults = [FaultEvent(i, "clock_skew", ("n1", i)) for i in range(1, 13)]
    faults[4] = FaultEvent(5, "partition", (["n1"], ["n2"]))
    faults[9] = FaultEvent(10, "crash", ("n1",))

    def is_fail(sub: list[FaultEvent]) -> bool:
        kinds = {f.kind for f in sub}
        return "partition" in kinds and "crash" in kinds

    shrunk = ddmin_shrink(faults, is_fail)
    assert len(shrunk) == 2
    assert {f.kind for f in shrunk} == {"partition", "crash"}


def test_runner_and_extractor() -> None:
    r = McodeExecRunner()
    with pytest.raises(ValueError):
        r.validate_model("custom_provider:x")
    with pytest.raises(RuntimeError, match="silent model fallback"):
        r.assert_no_model_fallback(
            {"modelReplacement": {"tier": "runtime_fallback"}},
            "minimax/MiniMax-M4",
            "minimax/MiniMax-M3.1-Flash",
        )
    argv = r.build_argv("mcode", "minimax/MiniMax-M4", None, Path("."), 60, effort="low")
    assert "--effort" in argv and "low" in argv
    code = extract_python_code("Sure:\n```python\nclass Foo:\n    pass\n```\n")
    assert "class Foo:" in code


def test_stats_and_report_xss_safe() -> None:
    lo, hi = wilson_ci(10, 10)
    assert 0.7 < lo < 0.75 and math.isclose(hi, 1.0, abs_tol=1e-12)
    assert fisher_exact_two_sided(10, 0, 0, 10) < 1e-4

    trials = [
        {
            "trial_id": "t1",
            "status": "completed",
            "config": "minimax-m4-low",
            "category": "raft",
            "task_id": "raft_figure8_commit",
            "arm": "one-shot",
            "happy_ok": True,
            "dst_passed": False,
            "happy_path_illusion": True,
            "total_tokens": 1000,
        },
        {
            "trial_id": "t2",
            "status": "completed",
            "config": "minimax-m4-low",
            "category": "raft",
            "task_id": "raft_figure8_commit",
            "arm": "dst-shrunk-cex-feedback",
            "happy_ok": True,
            "dst_passed": True,
            "happy_path_illusion": False,
            "total_tokens": 1800,
        },
    ]
    bundle = {
        "summary": compute_summary(trials),
        "timelines": [
            {
                "task_id": "raft_figure8_commit",
                "category": "raft",
                "title_zh": "</script><script>alert(1)</script>",
                "title_en": "Raft Fig 8",
                "dst_reason": "divergence",
                "orig_fault_count": 7,
                "shrunk_faults": [{"tick": 1, "kind": "partition", "args": [["n1"], ["n2"]]}],
                "trace": [{"tick": 1, "kind": "partition", "src": "n1", "dst": "n2", "detail": "sym"}],
            }
        ],
    }
    html_doc = render_html_report(bundle)
    assert "English / 中文" in html_doc
    assert "</script><script>alert(1)" not in html_doc
    assert "<\\/script>" in html_doc
