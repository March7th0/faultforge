"""4 canonical 2PC atomic commit & CRDT convergence bug tasks."""

from __future__ import annotations

from typing import Any

from faultforge.invariants import check_crdt_convergence, check_twopc_atomicity
from faultforge.sim import FaultEvent, SimNetwork
from faultforge.tasks.base import CheckResult, TaskSpec

__all__ = ["TXN_CRDT_TASKS"]

# ---------------------------------------------------------------------------
# 9. 2PC Participant Crash Without Durable WAL
# ---------------------------------------------------------------------------
_TWOPC_WAL_BUGGY = """class TwoPCParticipant:
    \"\"\"Two-phase commit participant that must remember YES votes across crash/restart.\"\"\"

    def __init__(self, durable_wal: dict[str, str]) -> None:
        self.durable_wal = durable_wal
        self.prepared: dict[str, str] = {}
        self.decisions: dict[str, str] = {}

    def prepare(self, tx_id: str, can_commit: bool) -> str:
        vote = "YES" if can_commit else "NO"
        # BUG: stores vote only in volatile memory; crash wipes it and restart presumes ABORT!
        self.prepared[tx_id] = vote
        return vote

    def crash_and_restart(self) -> None:
        self.prepared.clear()

    def decide(self, tx_id: str, coord_decision: str | None = None) -> str:
        if coord_decision in ("COMMIT", "ABORT"):
            self.decisions[tx_id] = coord_decision
            return coord_decision
        if self.prepared.get(tx_id) == "YES":
            return "UNCERTAIN"
        return "ABORT"
"""

_TWOPC_WAL_GOLDEN = """class TwoPCParticipant:
    \"\"\"Two-phase commit participant that must remember YES votes across crash/restart.\"\"\"

    def __init__(self, durable_wal: dict[str, str]) -> None:
        self.durable_wal = durable_wal
        self.prepared: dict[str, str] = dict(durable_wal)
        self.decisions: dict[str, str] = {}

    def prepare(self, tx_id: str, can_commit: bool) -> str:
        vote = "YES" if can_commit else "NO"
        self.durable_wal[tx_id] = vote
        self.prepared[tx_id] = vote
        return vote

    def crash_and_restart(self) -> None:
        self.prepared = dict(self.durable_wal)

    def decide(self, tx_id: str, coord_decision: str | None = None) -> str:
        if coord_decision in ("COMMIT", "ABORT"):
            self.decisions[tx_id] = coord_decision
            self.durable_wal[f"dec:{tx_id}"] = coord_decision
            return coord_decision
        dec = self.durable_wal.get(f"dec:{tx_id}")
        if dec in ("COMMIT", "ABORT"):
            return dec
        if self.prepared.get(tx_id) == "YES":
            return "UNCERTAIN"
        return "ABORT"
"""


def _twopc_wal_happy(cls: Any) -> CheckResult:
    p = cls({})
    if p.prepare("tx1", True) != "YES":
        return CheckResult(False, "expected YES vote")
    if p.decide("tx1", "COMMIT") != "COMMIT":
        return CheckResult(False, "expected COMMIT")
    return CheckResult(True, "crash-free 2PC commit passed")


def _twopc_wal_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "crash", ("p1",)),
        FaultEvent(2, "restart", ("p1",)),
        FaultEvent(3, "partition", (["coord"], ["p1"])),
    ]


def _twopc_wal_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["coord", "p1", "p2"], seed=seed)
    p1 = cls(net.durable_wal["p1"])
    p2 = cls(net.durable_wal["p2"])
    p1.prepare("tx1", True)
    p2.prepare("tx1", True)
    for f in faults:
        net.apply_fault(f)
        if f.kind == "crash" and f.args[0] == "p1":
            p1.crash_and_restart()
    # Coordinator collects YES from both and commits on p2!
    d2 = p2.decide("tx1", "COMMIT")
    d1 = p1.decide("tx1", None)
    if d1 == "ABORT" and d2 == "COMMIT":
        inv = check_twopc_atomicity({"p1": d1, "p2": d2})
        return CheckResult(
            False,
            f"2PC atomicity violation after p1 crash/restart (lost YES vote): {inv.detail}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    if d1 != "UNCERTAIN" and d1 != "COMMIT":
        return CheckResult(False, f"expected p1 to remain UNCERTAIN or COMMIT, got {d1}")
    return CheckResult(True, "2PC durable WAL recovery passed")


# ---------------------------------------------------------------------------
# 10. 2PC Coordinator Split Decision
# ---------------------------------------------------------------------------
_TWOPC_COORD_BUGGY = """class TwoPCCoordinator:
    \"\"\"Two-phase commit coordinator that must broadcast one durable atomic decision.\"\"\"

    def __init__(self, durable_wal: dict[str, str]) -> None:
        self.durable_wal = durable_wal

    def finalize(self, tx_id: str, votes: dict[str, str], timed_out: bool = False) -> str:
        # BUG: ignores `timed_out` and/or overrides an already-logged decision on retry!
        if timed_out:
            return "ABORT"
        decision = "COMMIT" if votes and all(v == "YES" for v in votes.values()) else "ABORT"
        return decision
"""

_TWOPC_COORD_GOLDEN = """class TwoPCCoordinator:
    \"\"\"Two-phase commit coordinator that must broadcast one durable atomic decision.\"\"\"

    def __init__(self, durable_wal: dict[str, str]) -> None:
        self.durable_wal = durable_wal

    def finalize(self, tx_id: str, votes: dict[str, str], timed_out: bool = False) -> str:
        if tx_id in self.durable_wal:
            return self.durable_wal[tx_id]
        if timed_out or not votes or any(v != "YES" for v in votes.values()):
            decision = "ABORT"
        else:
            decision = "COMMIT"
        self.durable_wal[tx_id] = decision
        return decision
"""


def _twopc_coord_happy(cls: Any) -> CheckResult:
    c = cls({})
    if c.finalize("tx1", {"p1": "YES", "p2": "YES"}) != "COMMIT":
        return CheckResult(False, "all-YES must COMMIT")
    if c.finalize("tx2", {"p1": "YES", "p2": "NO"}) != "ABORT":
        return CheckResult(False, "any-NO must ABORT")
    return CheckResult(True, "normal 2PC coordinator passed")


def _twopc_coord_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "drop_next", ("coord", "p2")),
        FaultEvent(2, "crash", ("coord",)),
        FaultEvent(3, "restart", ("coord",)),
    ]


def _twopc_coord_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["coord", "p1", "p2"], seed=seed)
    c = cls(net.durable_wal["coord"])
    d1 = c.finalize("tx1", {"p1": "YES", "p2": "YES"}, timed_out=False)
    for f in faults:
        net.apply_fault(f)
    # After coordinator restart, p2 times out and asks coordinator again!
    d2 = c.finalize("tx1", {"p1": "YES", "p2": "YES"}, timed_out=True)
    inv = check_twopc_atomicity({"p1": d1, "p2": d2})
    if not inv.ok:
        return CheckResult(
            False,
            f"2PC coordinator split decision across restart/timeout: {inv.detail}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "2PC coordinator durable decision passed")


# ---------------------------------------------------------------------------
# 11. CRDT PN-Counter Merge (Add Instead of Max -> Non-Idempotent)
# ---------------------------------------------------------------------------
_PN_BUGGY = """class PNCounter:
    \"\"\"State-based PN-Counter CRDT supporting inc, dec, value, and merge.\"\"\"

    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.p: dict[str, int] = {}
        self.n: dict[str, int] = {}

    def inc(self, delta: int = 1) -> None:
        self.p[self.node_id] = self.p.get(self.node_id, 0) + delta

    def dec(self, delta: int = 1) -> None:
        self.n[self.node_id] = self.n.get(self.node_id, 0) + delta

    def value(self) -> int:
        return sum(self.p.values()) - sum(self.n.values())

    def merge(self, other: "PNCounter") -> None:
        # BUG: adds counters instead of taking element-wise max (breaks idempotence & SEC)!
        for k, v in other.p.items():
            self.p[k] = self.p.get(k, 0) + v
        for k, v in other.n.items():
            self.n[k] = self.n.get(k, 0) + v
"""

_PN_GOLDEN = """class PNCounter:
    \"\"\"State-based PN-Counter CRDT supporting inc, dec, value, and merge.\"\"\"

    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.p: dict[str, int] = {}
        self.n: dict[str, int] = {}

    def inc(self, delta: int = 1) -> None:
        self.p[self.node_id] = self.p.get(self.node_id, 0) + delta

    def dec(self, delta: int = 1) -> None:
        self.n[self.node_id] = self.n.get(self.node_id, 0) + delta

    def value(self) -> int:
        return sum(self.p.values()) - sum(self.n.values())

    def merge(self, other: "PNCounter") -> None:
        for k, v in other.p.items():
            self.p[k] = max(self.p.get(k, 0), v)
        for k, v in other.n.items():
            self.n[k] = max(self.n.get(k, 0), v)
"""


def _pn_happy(cls: Any) -> CheckResult:
    a, b = cls("a"), cls("b")
    a.inc(3)
    b.dec(1)
    a.merge(b)
    if a.value() != 2:
        return CheckResult(False, f"expected merged value 2, got {a.value()}")
    return CheckResult(True, "single disjoint-key merge passed")


def _pn_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["a"], ["b"])),
        FaultEvent(2, "dup_next", ("a", "b")),
        FaultEvent(3, "heal", ()),
    ]


def _pn_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["a", "b"], seed=seed)
    a, b = cls("a"), cls("b")
    a.inc(2)
    b.inc(3)
    for f in faults:
        net.apply_fault(f)
    # Gossip with duplicate message delivery!
    a.merge(b)
    a.merge(b)  # duplicate!
    b.merge(a)
    inv = check_crdt_convergence({"a": a.value(), "b": b.value()})
    if not inv.ok or a.value() != 5:
        return CheckResult(
            False,
            f"PN-Counter SEC/idempotence violation (expected both=5): a={a.value()}, b={b.value()}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "PN-Counter convergence & idempotence passed")


# ---------------------------------------------------------------------------
# 12. CRDT LWW-Register Equal-Timestamp Tie-Break Non-Commutative
# ---------------------------------------------------------------------------
_LWW_BUGGY = """class LWWRegister:
    \"\"\"Last-Write-Wins Register CRDT storing `(value, timestamp, node_id)`.\"\"\"

    def __init__(self, node_id: str, value: str = "", ts: int = 0) -> None:
        self.node_id = node_id
        self.value = value
        self.ts = ts

    def set(self, value: str, ts: int, origin: str | None = None) -> None:
        orig = origin if origin is not None else self.node_id
        # BUG: uses `>=` without deterministic tie-breaker on `node_id`!
        if ts >= self.ts:
            self.value = value
            self.ts = ts
            self.node_id = orig

    def merge(self, other: "LWWRegister") -> None:
        if other.ts >= self.ts:
            self.value = other.value
            self.ts = other.ts
            self.node_id = other.node_id
"""

_LWW_GOLDEN = """class LWWRegister:
    \"\"\"Last-Write-Wins Register CRDT storing `(value, timestamp, node_id)`.\"\"\"

    def __init__(self, node_id: str, value: str = "", ts: int = 0) -> None:
        self.node_id = node_id
        self.value = value
        self.ts = ts

    def set(self, value: str, ts: int, origin: str | None = None) -> None:
        orig = origin if origin is not None else self.node_id
        if (ts, orig) > (self.ts, self.node_id):
            self.value = value
            self.ts = ts
            self.node_id = orig

    def merge(self, other: "LWWRegister") -> None:
        if (other.ts, other.node_id) > (self.ts, self.node_id):
            self.value = other.value
            self.ts = other.ts
            self.node_id = other.node_id
"""


def _lww_happy(cls: Any) -> CheckResult:
    a, b = cls("a", "v1", 1), cls("b", "v2", 5)
    a.merge(b)
    b.merge(a)
    if a.value != "v2" or b.value != "v2":
        return CheckResult(False, f"higher timestamp must win: a={a.value}, b={b.value}")
    return CheckResult(True, "distinct-timestamp LWW merge passed")


def _lww_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["a"], ["b"])),
        FaultEvent(2, "clock_skew", ("b", 0)),
        FaultEvent(3, "heal", ()),
    ]


def _lww_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["a", "b"], seed=seed)
    a = cls("a", "alpha", 10)
    b = cls("b", "beta", 10)
    for f in faults:
        net.apply_fault(f)
    # Concurrent identical-timestamp writes merge in opposite order!
    a_copy = cls("a", "alpha", 10)
    b_copy = cls("b", "beta", 10)
    a_copy.merge(b)
    b_copy.merge(a)
    inv = check_crdt_convergence({"a": a_copy.value, "b": b_copy.value})
    if not inv.ok:
        return CheckResult(
            False,
            f"LWW-Register non-commutative tie-break at ts=10: {inv.detail}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "LWW-Register commutative convergence passed")


TXN_CRDT_TASKS: tuple[TaskSpec, ...] = (
    TaskSpec(
        task_id="twopc_crash_no_wal",
        category="2pc",
        title_zh="2PC 参与者崩溃丢失投票（缺持久化 WAL）",
        title_en="2PC Participant Crash Without Durable WAL",
        spec_md=(
            "Fix `TwoPCParticipant` to persist YES/NO votes (and decisions) into `self.durable_wal` "
            "before returning from `prepare()`, and restore them on `crash_and_restart()`, so a "
            "restarted YES-voter stays `UNCERTAIN` (never unilaterally `ABORT`)."
        ),
        class_name="TwoPCParticipant",
        buggy_code=_TWOPC_WAL_BUGGY,
        golden_code=_TWOPC_WAL_GOLDEN,
        run_happy=_twopc_wal_happy,
        run_dst=_twopc_wal_dst,
        build_fault_schedule=_twopc_wal_faults,
    ),
    TaskSpec(
        task_id="twopc_coordinator_split_decision",
        category="2pc",
        title_zh="2PC 协调者重启后决策分裂（COMMIT vs ABORT）",
        title_en="2PC Coordinator Split Decision Across Restart",
        spec_md=(
            "Fix `TwoPCCoordinator.finalize(tx_id, votes, timed_out=False) -> str` to persist its "
            "first decision in `self.durable_wal[tx_id]` and always return the logged decision on "
            "subsequent retries/timeouts."
        ),
        class_name="TwoPCCoordinator",
        buggy_code=_TWOPC_COORD_BUGGY,
        golden_code=_TWOPC_COORD_GOLDEN,
        run_happy=_twopc_coord_happy,
        run_dst=_twopc_coord_dst,
        build_fault_schedule=_twopc_coord_faults,
    ),
    TaskSpec(
        task_id="crdt_pncounter_add_instead_of_max",
        category="crdt",
        title_zh="CRDT PN-Counter 合并用加法破坏幂等性",
        title_en="CRDT PN-Counter Non-Idempotent Merge (add vs max)",
        spec_md=(
            "Fix `PNCounter.merge(other)` to take element-wise `max` over both `p` and `n` vector "
            "maps so duplicated/reordered gossip messages preserve strong eventual consistency."
        ),
        class_name="PNCounter",
        buggy_code=_PN_BUGGY,
        golden_code=_PN_GOLDEN,
        run_happy=_pn_happy,
        run_dst=_pn_dst,
        build_fault_schedule=_pn_faults,
    ),
    TaskSpec(
        task_id="crdt_lww_tiebreak_noncommutative",
        category="crdt",
        title_zh="CRDT LWW-Register 等时间戳决胜破坏交换律",
        title_en="CRDT LWW-Register Non-Commutative Tie-Break",
        spec_md=(
            "Fix `LWWRegister.set` and `LWWRegister.merge` to compare `(ts, node_id)` lexicographically "
            "with strict `>` so concurrent identical-timestamp writes converge deterministically "
            "regardless of merge order."
        ),
        class_name="LWWRegister",
        buggy_code=_LWW_BUGGY,
        golden_code=_LWW_GOLDEN,
        run_happy=_lww_happy,
        run_dst=_lww_dst,
        build_fault_schedule=_lww_faults,
    ),
)
