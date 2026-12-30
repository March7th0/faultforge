"""4 canonical KV / Quorum / CAS / Lease bug tasks."""

from __future__ import annotations

from typing import Any

from faultforge.linearizability import HistoryEvent, check_linearizable, kv_register_step, lock_step
from faultforge.sim import FaultEvent, SimNetwork
from faultforge.tasks.base import CheckResult, TaskSpec

__all__ = ["KV_TASKS"]

# ---------------------------------------------------------------------------
# 5. Quorum Non-Intersecting (W + R <= N)
# ---------------------------------------------------------------------------
_QUORUM_BUGGY = """class QuorumStore:
    \"\"\"N-replica Dynamo-style quorum store requiring strict read-your-writes linearizability.\"\"\"

    def __init__(self, n_replicas: int = 5) -> None:
        self.n = n_replicas
        self.write_quorum = 2
        self.read_quorum = 2  # BUG: W + R = 4 <= N = 5 (non-intersecting!)

    def is_valid_config(self) -> bool:
        return self.write_quorum >= 1 and self.read_quorum >= 1

    def write(self, ack_count: int) -> bool:
        return ack_count >= self.write_quorum

    def read_value(self, responses: list[tuple[int, str]]) -> str | None:
        if len(responses) < self.read_quorum:
            return None
        return max(responses, key=lambda x: x[0])[1]
"""

_QUORUM_GOLDEN = """class QuorumStore:
    \"\"\"N-replica Dynamo-style quorum store requiring strict read-your-writes linearizability.\"\"\"

    def __init__(self, n_replicas: int = 5) -> None:
        self.n = n_replicas
        self.write_quorum = n_replicas // 2 + 1
        self.read_quorum = n_replicas // 2 + 1

    def is_valid_config(self) -> bool:
        return self.write_quorum + self.read_quorum > self.n

    def write(self, ack_count: int) -> bool:
        return ack_count >= self.write_quorum

    def read_value(self, responses: list[tuple[int, str]]) -> str | None:
        if len(responses) < self.read_quorum:
            return None
        return max(responses, key=lambda x: x[0])[1]
"""


def _quorum_happy(cls: Any) -> CheckResult:
    q = cls(5)
    if not q.write(5):
        return CheckResult(False, "5/5 write acks must succeed")
    val = q.read_value([(2, "v2"), (2, "v2"), (1, "v1"), (2, "v2"), (2, "v2")])
    if val != "v2":
        return CheckResult(False, f"expected v2, got {val!r}")
    return CheckResult(True, "full-replica quorum happy path passed")


def _quorum_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["n1", "n2"], ["n3", "n4", "n5"])),
        FaultEvent(2, "crash", ("n3",)),
        FaultEvent(3, "heal", ()),
    ]


def _quorum_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3", "n4", "n5"], seed=seed)
    q = cls(5)
    for f in faults:
        net.apply_fault(f)
    has_part = any(f.kind == "partition" for f in faults)
    if has_part:
        net.send("c1", "n1", "PUT(v2)", {"v": "v2"})
        net.send("c1", "n2", "PUT(v2)", {"v": "v2"})
        # Minority partition {n1, n2} accepts W=2 write, while {n4, n5} serve stale v1!
        w_ok = q.write(2)
        r_val = q.read_value([(1, "v1"), (1, "v1")])
        if w_ok and r_val == "v1":
            hist = [
                HistoryEvent("put", "k", "v2", "ok", 1, 2, "c1"),
                HistoryEvent("get", "k", None, "v1", 3, 4, "c2"),
            ]
            lin = check_linearizable(hist, kv_register_step, (("k", "v1"),))
            return CheckResult(
                False,
                f"non-intersecting quorum (W={q.write_quorum}, R={q.read_quorum}, N=5): {lin.reason}",
                trace=[e.to_dict() for e in net.trace],
                faults_used=faults,
                violation_tick=net.tick,
            )
    bad_read = q.read_value([(2, "v2"), (1, "v1"), (1, "v1")]) != "v2"
    if q.write_quorum + q.read_quorum <= 5 or not q.write(3) or bad_read:
        return CheckResult(False, f"invalid quorum configuration: W={q.write_quorum}, R={q.read_quorum}")
    return CheckResult(True, "strict quorum intersection passed")


# ---------------------------------------------------------------------------
# 6. CAS ABA Version Bug
# ---------------------------------------------------------------------------
_ABA_BUGGY = """class VersionedRegister:
    \"\"\"Supports atomic compare_and_set using monotonic version tags to prevent ABA.\"\"\"

    def __init__(self, initial: str = "A") -> None:
        self.value = initial
        self.version = 0

    def snapshot(self) -> tuple[str, int]:
        return (self.value, self.version)

    def write(self, new_value: str) -> int:
        self.value = new_value
        self.version += 1
        return self.version

    def compare_and_set(self, expected_value: str, expected_version: int, new_value: str) -> bool:
        # BUG: checks only `self.value == expected_value`, ignoring `expected_version` (ABA)!
        if self.value == expected_value:
            self.value = new_value
            self.version += 1
            return True
        return False
"""

_ABA_GOLDEN = """class VersionedRegister:
    \"\"\"Supports atomic compare_and_set using monotonic version tags to prevent ABA.\"\"\"

    def __init__(self, initial: str = "A") -> None:
        self.value = initial
        self.version = 0

    def snapshot(self) -> tuple[str, int]:
        return (self.value, self.version)

    def write(self, new_value: str) -> int:
        self.value = new_value
        self.version += 1
        return self.version

    def compare_and_set(self, expected_value: str, expected_version: int, new_value: str) -> bool:
        if self.value == expected_value and self.version == expected_version:
            self.value = new_value
            self.version += 1
            return True
        return False
"""


def _aba_happy(cls: Any) -> CheckResult:
    reg = cls("A")
    val, ver = reg.snapshot()
    if not reg.compare_and_set(val, ver, "B"):
        return CheckResult(False, "fresh CAS A->B failed")
    if reg.compare_and_set("A", ver, "C"):
        return CheckResult(False, "CAS expecting A on B should fail")
    return CheckResult(True, "basic CAS passed")


def _aba_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "drop_next", ("c1", "srv")),
        FaultEvent(2, "clock_skew", ("c1", 5)),
        FaultEvent(3, "dup_next", ("c2", "srv")),
    ]


def _aba_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["srv", "c1", "c2"], seed=seed)
    reg = cls("A")
    val0, ver0 = reg.snapshot()
    for f in faults:
        net.apply_fault(f)
    # Concurrent client c2 mutates A -> B -> A while c1 is paused!
    net.send("c2", "srv", "write(B)", {"v": "B"})
    reg.write("B")
    net.send("c2", "srv", "write(A)", {"v": "A"})
    reg.write("A")
    net.send("c1", "srv", f"CAS({val0},v{ver0}->Z)", {"ver": ver0})
    succeeded = reg.compare_and_set(val0, ver0, "Z")
    if succeeded:
        return CheckResult(
            False,
            f"ABA violation: stale CAS(val={val0!r}, ver={ver0}) succeeded after A->B->A "
            f"(current ver={reg.version})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    if not reg.compare_and_set("A", reg.version, "Z"):
        return CheckResult(False, "liveness bug: up-to-date CAS failed")
    return CheckResult(True, "CAS ABA version protection passed")


# ---------------------------------------------------------------------------
# 7. Lease Lock Split-Brain Under Clock Skew
# ---------------------------------------------------------------------------
_LEASE_BUGGY = """class LeaseLock:
    \"\"\"Distributed lease lock using wall-clock expiry + fencing token.\"\"\"

    def __init__(self, lease_ttl: int = 10) -> None:
        self.lease_ttl = lease_ttl
        self.holder: str | None = None
        self.expires_at: int = -1
        self.fencing_token: int = 0

    def acquire(self, client: str, now_tick: int) -> tuple[bool, int]:
        if self.holder is None or now_tick >= self.expires_at:
            self.holder = client
            self.expires_at = now_tick + self.lease_ttl
            self.fencing_token += 1
            return (True, self.fencing_token)
        return (False, 0)

    def accept_write(self, token: int, client_local_time: int) -> bool:
        # BUG: ignores monotonic fencing token and accepts stale holder writes!
        return token > 0
"""

_LEASE_GOLDEN = """class LeaseLock:
    \"\"\"Distributed lease lock using wall-clock expiry + fencing token.\"\"\"

    def __init__(self, lease_ttl: int = 10) -> None:
        self.lease_ttl = lease_ttl
        self.holder: str | None = None
        self.expires_at: int = -1
        self.fencing_token: int = 0
        self.max_seen_token: int = 0

    def acquire(self, client: str, now_tick: int) -> tuple[bool, int]:
        if self.holder is None or now_tick >= self.expires_at:
            self.holder = client
            self.expires_at = now_tick + self.lease_ttl
            self.fencing_token += 1
            return (True, self.fencing_token)
        return (False, 0)

    def accept_write(self, token: int, client_local_time: int) -> bool:
        if token < self.max_seen_token or token <= 0:
            return False
        self.max_seen_token = token
        return True
"""


def _lease_happy(cls: Any) -> CheckResult:
    lk = cls(10)
    ok1, t1 = lk.acquire("c1", 0)
    ok2, _ = lk.acquire("c2", 5)
    if not ok1 or ok2 or not lk.accept_write(t1, 1):
        return CheckResult(False, "basic mutual exclusion lease failed")
    return CheckResult(True, "non-skewed lease happy path passed")


def _lease_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "clock_skew", ("c1", -15)),
        FaultEvent(2, "partition", (["c1"], ["srv"])),
        FaultEvent(3, "heal", ()),
    ]


def _lease_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["srv", "c1", "c2"], seed=seed)
    lk = cls(10)
    for f in faults:
        net.apply_fault(f)
    _, t1 = lk.acquire("c1", 0)
    # Lease expires; c2 acquires token 2 and writes!
    ok2, t2 = lk.acquire("c2", 12)
    if not ok2 or t2 <= t1:
        return CheckResult(False, f"lease renewal failed: ok2={ok2}, t1={t1}, t2={t2}")
    net.send("c2", "srv", f"WRITE(tok={t2})", {"tok": t2})
    if not lk.accept_write(t2, net.now("c2")):
        return CheckResult(False, "valid fencing token rejected")
    # Delayed c1 with skewed clock tries to write with stale token t1!
    net.send("c1", "srv", f"STALE_WRITE(tok={t1})", {"tok": t1})
    if lk.accept_write(t1, net.now("c1")):
        hist = [
            HistoryEvent("acquire", "lock", "c1", True, 0, 1, "c1"),
            HistoryEvent("acquire", "lock", "c2", True, 12, 13, "c2"),
            HistoryEvent("release", "lock", "c1", True, 14, 15, "c1"),
        ]
        lin = check_linearizable(hist, lock_step, None)
        return CheckResult(
            False,
            f"fencing violation: storage accepted stale token {t1} after newer token {t2} "
            f"(clock_skew={net.clock_skew['c1']}): {lin.reason}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "fencing-token monotonic protection passed")


# ---------------------------------------------------------------------------
# 8. Replicated KV Duplicate Non-Idempotent Apply
# ---------------------------------------------------------------------------
_DUP_BUGGY = """class IdempotentKV:
    \"\"\"Applies client increment requests `(req_id, key, delta)` exactly once.\"\"\"

    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    def apply_inc(self, req_id: str, key: str, delta: int) -> int:
        # BUG: no deduplication table — retried/duplicated packets double-apply!
        self.data[key] = self.data.get(key, 0) + delta
        return self.data[key]
"""

_DUP_GOLDEN = """class IdempotentKV:
    \"\"\"Applies client increment requests `(req_id, key, delta)` exactly once.\"\"\"

    def __init__(self) -> None:
        self.data: dict[str, int] = {}
        self.seen: dict[str, int] = {}

    def apply_inc(self, req_id: str, key: str, delta: int) -> int:
        if req_id in self.seen:
            return self.seen[req_id]
        val = self.data.get(key, 0) + delta
        self.data[key] = val
        self.seen[req_id] = val
        return val
"""


def _dup_happy(cls: Any) -> CheckResult:
    kv = cls()
    if kv.apply_inc("r1", "bal", 10) != 10 or kv.apply_inc("r2", "bal", 5) != 15:
        return CheckResult(False, "distinct increment requests failed")
    return CheckResult(True, "unique-request increments passed")


def _dup_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "dup_next", ("c1", "srv")),
        FaultEvent(2, "drop_next", ("srv", "c1")),
        FaultEvent(3, "dup_next", ("c1", "srv")),
    ]


def _dup_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["c1", "srv"], seed=seed)
    kv = cls()
    for f in faults:
        net.apply_fault(f)
    has_dup = any(f.kind == "dup_next" for f in faults)
    net.send("c1", "srv", "INC(r1,bal,+10)", {"req_id": "r1"})
    v1 = kv.apply_inc("r1", "bal", 10)
    if has_dup:
        net.send("c1", "srv", "DUP INC(r1,bal,+10)", {"req_id": "r1"})
        v2 = kv.apply_inc("r1", "bal", 10)
        if v2 != v1:
            hist = [
                HistoryEvent("inc", "bal", 10, v1, 1, 2, "c1"),
                HistoryEvent("inc", "bal", 10, v2, 3, 4, "c1"),
            ]
            lin = check_linearizable(hist, kv_register_step, ())
            return CheckResult(
                False,
                f"duplicate request 'r1' double-applied: first={v1}, retry={v2} "
                f"(expected {v1}; {lin.reason})",
                trace=[e.to_dict() for e in net.trace],
                faults_used=faults,
                violation_tick=net.tick,
            )
    if kv.apply_inc("r2", "bal", 5) != 15:
        return CheckResult(False, "subsequent unique request 'r2' failed")
    return CheckResult(True, "exactly-once deduplication passed")


KV_TASKS: tuple[TaskSpec, ...] = (
    TaskSpec(
        task_id="quorum_non_intersecting",
        category="kv",
        title_zh="Dynamo 仲裁集合不交（W+R ≤ N 读到旧值）",
        title_en="Non-Intersecting Quorum (W + R <= N)",
        spec_md=(
            "Fix `QuorumStore(n_replicas=5)` so writes and reads always intersect (`W + R > N`), "
            "rejecting minority writes (`ack_count < write_quorum`) and returning the newest version "
            "when `len(responses) >= read_quorum`."
        ),
        class_name="QuorumStore",
        buggy_code=_QUORUM_BUGGY,
        golden_code=_QUORUM_GOLDEN,
        run_happy=_quorum_happy,
        run_dst=_quorum_dst,
        build_fault_schedule=_quorum_faults,
    ),
    TaskSpec(
        task_id="cas_aba_version_bug",
        category="kv",
        title_zh="CAS 原子操作 ABA 版本号缺失",
        title_en="CAS ABA Version Check Missing",
        spec_md=(
            "Fix `VersionedRegister.compare_and_set(expected_value, expected_version, new_value) -> bool` "
            "to check BOTH value and monotonic `version` tag, rejecting stale ABA writes after `A -> B -> A`."
        ),
        class_name="VersionedRegister",
        buggy_code=_ABA_BUGGY,
        golden_code=_ABA_GOLDEN,
        run_happy=_aba_happy,
        run_dst=_aba_dst,
        build_fault_schedule=_aba_faults,
    ),
    TaskSpec(
        task_id="lease_clock_skew_split",
        category="kv",
        title_zh="租约锁时钟偏移脑裂（缺失单调 Fencing Token）",
        title_en="Lease Lock Split-Brain Under Clock Skew (Fencing Token)",
        spec_md=(
            "Fix `LeaseLock.accept_write(token, client_local_time) -> bool` to enforce monotonically "
            "non-decreasing fencing tokens (`token >= max_seen_token`, `token > 0`), rejecting stale "
            "lease holders regardless of local clock skew."
        ),
        class_name="LeaseLock",
        buggy_code=_LEASE_BUGGY,
        golden_code=_LEASE_GOLDEN,
        run_happy=_lease_happy,
        run_dst=_lease_dst,
        build_fault_schedule=_lease_faults,
    ),
    TaskSpec(
        task_id="replicated_kv_dup_nonidempotent",
        category="kv",
        title_zh="网络重传导致 KV 递增非幂等双写",
        title_en="Duplicate Packet Non-Idempotent Apply",
        spec_md=(
            "Fix `IdempotentKV.apply_inc(req_id, key, delta) -> int` to deduplicate retried/duplicated "
            "`req_id`s, returning the original cached response without mutating `data[key]` again."
        ),
        class_name="IdempotentKV",
        buggy_code=_DUP_BUGGY,
        golden_code=_DUP_GOLDEN,
        run_happy=_dup_happy,
        run_dst=_dup_dst,
        build_fault_schedule=_dup_faults,
    ),
)
