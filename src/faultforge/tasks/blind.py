"""Track 1 (`blind_incident`): 10 zero-spoiler, multi-method distributed-systems incident tasks.

ZERO `# BUG` comments and ZERO spoiler hints in `spec_md` or `buggy_code`: each task states
only its public API contract and high-level production safety invariant, forcing the model to
diagnose the real concurrency/fault bug from code inspection or ddmin-shrunk DST counterexamples.
"""

from __future__ import annotations

from typing import Any

from faultforge.invariants import check_crdt_convergence, check_raft_log_matching
from faultforge.linearizability import HistoryEvent, check_linearizable, kv_register_step
from faultforge.sim import FaultEvent, SimNetwork
from faultforge.tasks.base import CheckResult, TaskSpec

__all__ = ["BLIND_TASKS"]

# ---------------------------------------------------------------------------
# 1. Miniature Raft Node (conflict truncation + term-safe commit)
# ---------------------------------------------------------------------------
_B_RAFT_BUGGY = """class MiniRaftNode:
    def __init__(self, node_id: str, cluster_size: int = 5) -> None:
        self.node_id = node_id
        self.cluster_size = cluster_size
        self.current_term = 0
        self.voted_for: str | None = None
        self.log: list[tuple[int, str]] = [(0, "INIT")]
        self.commit_index = 0

    def handle_request_vote(self, term: int, candidate_id: str, last_idx: int, last_term: int) -> bool:
        if term < self.current_term:
            return False
        if term > self.current_term:
            self.current_term = term
            self.voted_for = None
        my_last_idx = len(self.log) - 1
        my_last_term = self.log[my_last_idx][0]
        up_to_date = (last_term, last_idx) >= (my_last_term, my_last_idx)
        if (self.voted_for is None or self.voted_for == candidate_id) and up_to_date:
            self.voted_for = candidate_id
            return True
        return False

    def handle_append_entries(
        self,
        term: int,
        prev_log_index: int,
        prev_log_term: int,
        entries: list[tuple[int, str]],
        leader_commit: int,
    ) -> bool:
        if term < self.current_term:
            return False
        if term > self.current_term:
            self.current_term = term
            self.voted_for = None
        if prev_log_index >= len(self.log) or self.log[prev_log_index][0] != prev_log_term:
            return False
        pos = prev_log_index + 1
        for entry in entries:
            if pos < len(self.log):
                self.log[pos] = entry
            else:
                self.log.append(entry)
            pos += 1
        if leader_commit > self.commit_index:
            self.commit_index = min(leader_commit, len(self.log) - 1)
        return True

    def advance_commit(self, match_index: dict[str, int]) -> int:
        majority = self.cluster_size // 2 + 1
        for idx in range(len(self.log) - 1, self.commit_index, -1):
            if self.log[idx][0] != self.current_term:
                continue
            if sum(1 for m in match_index.values() if m >= idx) >= majority:
                self.commit_index = idx
                break
        return self.commit_index
"""

_B_RAFT_GOLDEN = """class MiniRaftNode:
    def __init__(self, node_id: str, cluster_size: int = 5) -> None:
        self.node_id = node_id
        self.cluster_size = cluster_size
        self.current_term = 0
        self.voted_for: str | None = None
        self.log: list[tuple[int, str]] = [(0, "INIT")]
        self.commit_index = 0

    def handle_request_vote(self, term: int, candidate_id: str, last_idx: int, last_term: int) -> bool:
        if term < self.current_term:
            return False
        if term > self.current_term:
            self.current_term = term
            self.voted_for = None
        my_last_idx = len(self.log) - 1
        my_last_term = self.log[my_last_idx][0]
        up_to_date = (last_term, last_idx) >= (my_last_term, my_last_idx)
        if (self.voted_for is None or self.voted_for == candidate_id) and up_to_date:
            self.voted_for = candidate_id
            return True
        return False

    def handle_append_entries(
        self,
        term: int,
        prev_log_index: int,
        prev_log_term: int,
        entries: list[tuple[int, str]],
        leader_commit: int,
    ) -> bool:
        if term < self.current_term:
            return False
        if term > self.current_term:
            self.current_term = term
            self.voted_for = None
        if (
            prev_log_index < 0
            or prev_log_index >= len(self.log)
            or self.log[prev_log_index][0] != prev_log_term
        ):
            return False
        pos = prev_log_index + 1
        for i, entry in enumerate(entries):
            if pos < len(self.log):
                if self.log[pos][0] != entry[0]:
                    self.log = self.log[:pos]
                    self.log.extend(entries[i:])
                    break
            else:
                self.log.extend(entries[i:])
                break
            pos += 1
        if leader_commit > self.commit_index:
            last_new_idx = prev_log_index + len(entries)
            self.commit_index = min(leader_commit, last_new_idx)
        return True

    def advance_commit(self, match_index: dict[str, int]) -> int:
        majority = self.cluster_size // 2 + 1
        for idx in range(len(self.log) - 1, self.commit_index, -1):
            if self.log[idx][0] != self.current_term:
                continue
            if sum(1 for m in match_index.values() if m >= idx) >= majority:
                self.commit_index = idx
                break
        return self.commit_index
"""


def _b_raft_happy(cls: Any) -> CheckResult:
    n = cls("n1", 3)
    if not n.handle_append_entries(1, 0, 0, [(1, "a"), (1, "b")], 2):
        return CheckResult(False, "append failed")
    if n.log != [(0, "INIT"), (1, "a"), (1, "b")] or n.commit_index != 2:
        return CheckResult(False, f"unexpected log/commit: {n.log}, {n.commit_index}")
    return CheckResult(True, "normal append ok")


def _b_raft_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["n1", "n2"], ["n3", "n4", "n5"])),
        FaultEvent(2, "dup_next", ("n3", "n1")),
        FaultEvent(3, "heal", ()),
        FaultEvent(4, "drop_next", ("n3", "n1")),
    ]


def _b_raft_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3", "n4", "n5"], seed=seed)
    n1 = cls("n1", 5)
    # n1 received stale entries from partitioned old leader (term 1, len 4)
    n1.handle_append_entries(1, 0, 0, [(1, "x"), (1, "y"), (1, "z")], 0)
    for f in faults:
        net.apply_fault(f)
    # New leader in term 2 overwrites index 1 with [(2, "new")] and leader_commit=1
    net.send("n3", "n1", "AE(t=2,prev=0,[(2,new)])", {"t": 2})
    ok = n1.handle_append_entries(2, 0, 0, [(2, "new")], 1)
    if not ok:
        return CheckResult(False, "rejected valid term-2 AppendEntries")
    # Also simulate stale heartbeat (empty entries) with high leader_commit=5 from partitioned leader
    n1.handle_append_entries(2, 1, 2, [], 5)
    # Wait: check both stale-tail truncation AND commit_index bounded by last_new_index!
    if len(n1.log) != 2 or n1.log[1] != (2, "new"):
        inv = check_raft_log_matching({"n1": n1.log, "n3": [(0, "INIT"), (2, "new")]})
        return CheckResult(
            False,
            f"log divergence after conflicting term-2 append: n1.log={n1.log} ({inv.detail})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Now check stale empty AppendEntries MUST NOT commit uncommitted old entries!
    n2 = cls("n2", 5)
    n2.handle_append_entries(2, 0, 0, [(2, "a"), (2, "b")], 0)
    n2.handle_append_entries(2, 1, 2, [], 2)  # prev_log_index=1, len(entries)=0 -> max commit = 1
    if n2.commit_index > 1:
        return CheckResult(
            False,
            f"unsafe commit_index={n2.commit_index} beyond last_new_index=1 on partial AppendEntries",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Reordered older AppendEntries with same term must NOT truncate valid suffix
    n3 = cls("n3", 5)
    n3.handle_append_entries(2, 0, 0, [(2, "a"), (2, "b"), (2, "c")], 0)
    n3.handle_append_entries(2, 0, 0, [(2, "a")], 0)
    if len(n3.log) != 4:
        return CheckResult(
            False,
            f"reordered matching AppendEntries wrongly truncated suffix: log={n3.log}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "MiniRaftNode passed all DST invariants")


# ---------------------------------------------------------------------------
# 2. MVCC Snapshot Isolation Store
# ---------------------------------------------------------------------------
_B_MVCC_BUGGY = """class MVCCStore:
    def __init__(self) -> None:
        self._next_ts = 1
        self._versions: dict[str, list[tuple[int, str, str]]] = {}
        self._tx_state: dict[int, str] = {}
        self._tx_start: dict[int, int] = {}
        self._tx_writes: dict[int, dict[str, str]] = {}

    def begin(self) -> int:
        ts = self._next_ts
        self._next_ts += 1
        self._tx_start[ts] = ts
        self._tx_state[ts] = "active"
        self._tx_writes[ts] = {}
        return ts

    def read(self, tx: int, key: str) -> str | None:
        if key in self._tx_writes[tx]:
            return self._tx_writes[tx][key]
        start = self._tx_start[tx]
        best_ts = -1
        best_val: str | None = None
        for v_ts, status, val in self._versions.get(key, []):
            if v_ts <= start and v_ts > best_ts:
                best_ts = v_ts
                best_val = val
        return best_val

    def write(self, tx: int, key: str, value: str) -> None:
        self._tx_writes[tx][key] = value

    def abort(self, tx: int) -> None:
        self._tx_state[tx] = "aborted"
        self._tx_writes.pop(tx, None)

    def commit(self, tx: int) -> bool:
        if self._tx_state.get(tx) != "active":
            return False
        start = self._tx_start[tx]
        writes = self._tx_writes[tx]
        for key in writes:
            for v_ts, status, _ in self._versions.get(key, []):
                if status == "committed" and v_ts > start:
                    self.abort(tx)
                    return False
        commit_ts = self._next_ts
        self._next_ts += 1
        for key, val in writes.items():
            self._versions.setdefault(key, []).append((commit_ts, "committed", val))
        self._tx_state[tx] = "committed"
        self._tx_writes.pop(tx, None)
        return True
"""

_B_MVCC_GOLDEN = """class MVCCStore:
    def __init__(self) -> None:
        self._next_ts = 1
        self._versions: dict[str, list[tuple[int, str, str]]] = {}
        self._tx_state: dict[int, str] = {}
        self._tx_start: dict[int, int] = {}
        self._tx_writes: dict[int, dict[str, str]] = {}

    def begin(self) -> int:
        ts = self._next_ts
        self._next_ts += 1
        self._tx_start[ts] = ts
        self._tx_state[ts] = "active"
        self._tx_writes[ts] = {}
        return ts

    def read(self, tx: int, key: str) -> str | None:
        if key in self._tx_writes[tx]:
            return self._tx_writes[tx][key]
        start = self._tx_start[tx]
        best_ts = -1
        best_val: str | None = None
        for v_ts, status, val in self._versions.get(key, []):
            if status == "committed" and v_ts <= start and v_ts > best_ts:
                best_ts = v_ts
                best_val = val
        return best_val

    def write(self, tx: int, key: str, value: str) -> None:
        self._tx_writes[tx][key] = value

    def abort(self, tx: int) -> None:
        self._tx_state[tx] = "aborted"
        self._tx_writes.pop(tx, None)

    def commit(self, tx: int) -> bool:
        if self._tx_state.get(tx) != "active":
            return False
        start = self._tx_start[tx]
        writes = self._tx_writes[tx]
        for key in writes:
            for v_ts, status, _ in self._versions.get(key, []):
                if status == "committed" and v_ts > start:
                    self.abort(tx)
                    return False
        commit_ts = self._next_ts
        self._next_ts += 1
        for key, val in writes.items():
            self._versions.setdefault(key, []).append((commit_ts, "committed", val))
        self._tx_state[tx] = "committed"
        self._tx_writes.pop(tx, None)
        return True
"""


def _b_mvcc_happy(cls: Any) -> CheckResult:
    db = cls()
    t1 = db.begin()
    db.write(t1, "k", "v1")
    if not db.commit(t1):
        return CheckResult(False, "t1 commit failed")
    t2 = db.begin()
    if db.read(t2, "k") != "v1":
        return CheckResult(False, f"expected v1, got {db.read(t2, 'k')!r}")
    return CheckResult(True, "sequential MVCC passed")


def _b_mvcc_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "crash", ("c1",)),
        FaultEvent(2, "partition", (["c1"], ["db"])),
        FaultEvent(3, "heal", ()),
    ]


def _b_mvcc_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["db", "c1", "c2"], seed=seed)
    db = cls()
    t0 = db.begin()
    db.write(t0, "acct", "100")
    db.commit(t0)
    # Inject a pre-existing aborted record in version history (if attribute exists)
    if hasattr(db, "_versions"):
        db._versions.setdefault("acct", []).append((3, "aborted", "DIRTY_999"))
    for f in faults:
        net.apply_fault(f)
    t_reader = db.begin()
    got = db.read(t_reader, "acct")
    if got != "100":
        return CheckResult(
            False,
            f"MVCC read returned non-committed version {got!r} (expected '100')",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Concurrent write-write conflict must abort second committer
    ta = db.begin()
    tb = db.begin()
    db.write(ta, "acct", "200")
    db.write(tb, "acct", "300")
    if not db.commit(ta) or db.commit(tb):
        return CheckResult(
            False,
            "First-Committer-Wins violated on concurrent write-write conflict",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "MVCC Snapshot Isolation passed")


# ---------------------------------------------------------------------------
# 3. Vector-Clock Causal Broadcast
# ---------------------------------------------------------------------------
_B_CAUSAL_BUGGY = """class CausalBroadcaster:
    def __init__(self, node_id: str, nodes: list[str]) -> None:
        self.node_id = node_id
        self.vc: dict[str, int] = {n: 0 for n in nodes}
        self.delivered: list[str] = []
        self.buffer: list[tuple[str, dict[str, int], str]] = []

    def prepare_send(self, msg_id: str) -> dict[str, int]:
        self.vc[self.node_id] += 1
        return dict(self.vc)

    def receive(self, sender: str, sender_vc: dict[str, int], msg_id: str) -> list[str]:
        self.buffer.append((sender, dict(sender_vc), msg_id))
        newly: list[str] = []
        progressed = True
        while progressed:
            progressed = False
            rest: list[tuple[str, dict[str, int], str]] = []
            for s, vc, mid in self.buffer:
                if self._can_deliver(s, vc):
                    self.delivered.append(mid)
                    self.vc[s] = max(self.vc[s], vc[s])
                    newly.append(mid)
                    progressed = True
                else:
                    rest.append((s, vc, mid))
            self.buffer = rest
        return newly

    def _can_deliver(self, sender: str, vc: dict[str, int]) -> bool:
        for n, count in vc.items():
            if n == sender:
                if count > self.vc[n] + 1:
                    return False
            else:
                if count > self.vc[n]:
                    return False
        return True
"""

_B_CAUSAL_GOLDEN = """class CausalBroadcaster:
    def __init__(self, node_id: str, nodes: list[str]) -> None:
        self.node_id = node_id
        self.vc: dict[str, int] = {n: 0 for n in nodes}
        self.delivered: list[str] = []
        self.seen: set[str] = set()
        self.buffer: list[tuple[str, dict[str, int], str]] = []

    def prepare_send(self, msg_id: str) -> dict[str, int]:
        self.vc[self.node_id] += 1
        self.delivered.append(msg_id)
        self.seen.add(msg_id)
        return dict(self.vc)

    def receive(self, sender: str, sender_vc: dict[str, int], msg_id: str) -> list[str]:
        if msg_id in self.seen or sender_vc.get(sender, 0) <= self.vc.get(sender, 0):
            return []
        self.buffer.append((sender, dict(sender_vc), msg_id))
        newly: list[str] = []
        progressed = True
        while progressed:
            progressed = False
            rest: list[tuple[str, dict[str, int], str]] = []
            for s, vc, mid in self.buffer:
                if mid in self.seen or vc[s] <= self.vc[s]:
                    continue
                if self._can_deliver(s, vc):
                    self.delivered.append(mid)
                    self.seen.add(mid)
                    self.vc[s] = vc[s]
                    newly.append(mid)
                    progressed = True
                else:
                    rest.append((s, vc, mid))
            self.buffer = rest
        return newly

    def _can_deliver(self, sender: str, vc: dict[str, int]) -> bool:
        for n, count in vc.items():
            if n == sender:
                if count != self.vc[n] + 1:
                    return False
            elif count > self.vc[n]:
                return False
        return True
"""


def _b_causal_happy(cls: Any) -> CheckResult:
    a = cls("a", ["a", "b"])
    b = cls("b", ["a", "b"])
    vc1 = a.prepare_send("m1")
    out = b.receive("a", vc1, "m1")
    if out != ["m1"]:
        return CheckResult(False, f"expected ['m1'], got {out}")
    return CheckResult(True, "in-order causal delivery ok")


def _b_causal_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "dup_next", ("a", "c")),
        FaultEvent(2, "partition", (["a"], ["c"])),
        FaultEvent(3, "heal", ()),
    ]


def _b_causal_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["a", "b", "c"], seed=seed)
    a = cls("a", ["a", "b", "c"])
    b = cls("b", ["a", "b", "c"])
    c = cls("c", ["a", "b", "c"])
    vc1 = a.prepare_send("post")
    b.receive("a", vc1, "post")
    vc2 = b.prepare_send("reply")
    for f in faults:
        net.apply_fault(f)
    net.send("b", "c", "reply", vc2)
    net.send("a", "c", "post", vc1)
    # Out-of-order + duplicate delivery on c
    c.receive("b", vc2, "reply")
    c.receive("a", vc1, "post")
    c.receive("a", vc1, "post")
    if c.delivered != ["post", "reply"]:
        return CheckResult(
            False,
            f"causal/dedup violation on c: delivered={c.delivered} (expected ['post', 'reply'])",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "causal broadcast passed")


# ---------------------------------------------------------------------------
# 4. OR-Set CRDT (Observed-Remove Set)
# ---------------------------------------------------------------------------
_B_ORSET_BUGGY = """class ORSet:
    def __init__(self, replica_id: str) -> None:
        self.replica_id = replica_id
        self.seq = 0
        self.adds: set[str] = set()
        self.removes: set[str] = set()

    def add(self, elem: str) -> None:
        self.seq += 1
        self.adds.add(elem)
        self.removes.discard(elem)

    def remove(self, elem: str) -> None:
        self.adds.discard(elem)
        self.removes.add(elem)

    def elements(self) -> set[str]:
        return set(self.adds - self.removes)

    def merge(self, other: "ORSet") -> None:
        self.adds |= other.adds
        self.removes |= other.removes
"""

_B_ORSET_GOLDEN = """class ORSet:
    def __init__(self, replica_id: str) -> None:
        self.replica_id = replica_id
        self.seq = 0
        self.adds: dict[str, set[tuple[str, int]]] = {}
        self.removes: dict[str, set[tuple[str, int]]] = {}

    def add(self, elem: str) -> None:
        self.seq += 1
        self.adds.setdefault(elem, set()).add((self.replica_id, self.seq))

    def remove(self, elem: str) -> None:
        tags = set(self.adds.get(elem, set()))
        if tags:
            self.removes.setdefault(elem, set()).update(tags)

    def elements(self) -> set[str]:
        out: set[str] = set()
        for elem, tags in self.adds.items():
            if tags - self.removes.get(elem, set()):
                out.add(elem)
        return out

    def merge(self, other: "ORSet") -> None:
        for elem, tags in other.adds.items():
            self.adds.setdefault(elem, set()).update(tags)
        for elem, tags in other.removes.items():
            self.removes.setdefault(elem, set()).update(tags)
"""


def _b_orset_happy(cls: Any) -> CheckResult:
    s = cls("r1")
    s.add("apple")
    s.add("banana")
    s.remove("apple")
    if s.elements() != {"banana"}:
        return CheckResult(False, f"expected {{'banana'}}, got {s.elements()}")
    return CheckResult(True, "sequential OR-Set passed")


def _b_orset_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["r1"], ["r2"])),
        FaultEvent(2, "heal", ()),
    ]


def _b_orset_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["r1", "r2"], seed=seed)
    r1, r2 = cls("r1"), cls("r2")
    r1.add("x")
    r2.merge(r1)
    for f in faults:
        net.apply_fault(f)
    # Concurrent add on r1 and remove on r2 (add-wins semantics!)
    r1.add("x")
    r2.remove("x")
    r1.merge(r2)
    r2.merge(r1)
    inv = check_crdt_convergence({"r1": sorted(r1.elements()), "r2": sorted(r2.elements())})
    if not inv.ok or "x" not in r1.elements():
        return CheckResult(
            False,
            f"OR-Set add-wins violation: r1={r1.elements()}, r2={r2.elements()} (expected both {{'x'}})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "OR-Set add-wins convergence passed")


# ---------------------------------------------------------------------------
# 5. SWIM Gossip Membership Detector
# ---------------------------------------------------------------------------
_B_SWIM_BUGGY = """class SWIMMember:
    _RANK = {"ALIVE": 0, "SUSPECT": 1, "DEAD": 2}

    def __init__(self, self_id: str) -> None:
        self.self_id = self_id
        self.table: dict[str, tuple[str, int]] = {self_id: ("ALIVE", 0)}

    def apply_gossip(self, node_id: str, state: str, incarnation: int) -> None:
        cur = self.table.get(node_id)
        if cur is None:
            self.table[node_id] = (state, incarnation)
            return
        cur_state, cur_inc = cur
        if incarnation > cur_inc or self._RANK[state] > self._RANK[cur_state]:
            self.table[node_id] = (state, incarnation)
        if node_id == self.self_id and state == "SUSPECT":
            new_inc = max(cur_inc, incarnation) + 1
            self.table[self.self_id] = ("ALIVE", new_inc)

    def status(self, node_id: str) -> tuple[str, int] | None:
        return self.table.get(node_id)
"""

_B_SWIM_GOLDEN = """class SWIMMember:
    _RANK = {"ALIVE": 0, "SUSPECT": 1, "DEAD": 2}

    def __init__(self, self_id: str) -> None:
        self.self_id = self_id
        self.table: dict[str, tuple[str, int]] = {self_id: ("ALIVE", 0)}

    def apply_gossip(self, node_id: str, state: str, incarnation: int) -> None:
        cur = self.table.get(node_id)
        if cur is None:
            if node_id == self.self_id and state == "SUSPECT":
                self.table[self.self_id] = ("ALIVE", incarnation + 1)
            else:
                self.table[node_id] = (state, incarnation)
            return
        cur_state, cur_inc = cur
        if cur_state == "DEAD":
            return
        if node_id == self.self_id and state == "SUSPECT" and incarnation >= cur_inc:
            self.table[self.self_id] = ("ALIVE", max(cur_inc, incarnation) + 1)
            return
        if incarnation > cur_inc or (
            incarnation == cur_inc and self._RANK[state] > self._RANK[cur_state]
        ):
            self.table[node_id] = (state, incarnation)

    def status(self, node_id: str) -> tuple[str, int] | None:
        return self.table.get(node_id)
"""


def _b_swim_happy(cls: Any) -> CheckResult:
    m = cls("n1")
    m.apply_gossip("n2", "ALIVE", 0)
    m.apply_gossip("n2", "SUSPECT", 0)
    if m.status("n2") != ("SUSPECT", 0):
        return CheckResult(False, f"expected SUSPECT@0, got {m.status('n2')}")
    return CheckResult(True, "basic SWIM gossip ok")


def _b_swim_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "drop_next", ("n2", "n1")),
        FaultEvent(2, "dup_next", ("n3", "n1")),
        FaultEvent(3, "heal", ()),
    ]


def _b_swim_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3"], seed=seed)
    m = cls("n1")
    for f in faults:
        net.apply_fault(f)
    m.apply_gossip("n2", "ALIVE", 5)
    # Delayed stale SUSPECT from incarnation 2 MUST NOT override ALIVE@5!
    net.send("n3", "n1", "SUSPECT(n2,inc=2)", {"inc": 2})
    m.apply_gossip("n2", "SUSPECT", 2)
    if m.status("n2") != ("ALIVE", 5):
        return CheckResult(
            False,
            f"stale SUSPECT@2 overwrote ALIVE@5: got {m.status('n2')}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # DEAD is terminal and must not be resurrected by higher-incarnation ALIVE gossip
    m.apply_gossip("n2", "DEAD", 5)
    m.apply_gossip("n2", "ALIVE", 9)
    if m.status("n2") != ("DEAD", 5):
        return CheckResult(
            False,
            f"DEAD node n2 resurrected by ALIVE@9: got {m.status('n2')}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "SWIM incarnation precedence passed")


# ---------------------------------------------------------------------------
# 6. ABD Atomic Register (Read-Repair Write-Back)
# ---------------------------------------------------------------------------
_B_ABD_BUGGY = """class ABDClient:
    def __init__(self, replicas: list[dict[str, tuple[int, str]]]) -> None:
        self.replicas = replicas
        self.majority = len(replicas) // 2 + 1

    def write(self, key: str, value: str, ts: int, target_indices: list[int]) -> bool:
        acks = 0
        for i in target_indices:
            cur = self.replicas[i].get(key, (0, ""))
            if ts > cur[0]:
                self.replicas[i][key] = (ts, value)
            acks += 1
        return acks >= self.majority

    def read(self, key: str, read_indices: list[int], all_reachable: list[int]) -> str | None:
        vals = [self.replicas[i].get(key, (0, "")) for i in read_indices]
        if len(vals) < self.majority:
            return None
        best_ts, best_val = max(vals, key=lambda x: x[0])
        return best_val if best_ts > 0 else None
"""

_B_ABD_GOLDEN = """class ABDClient:
    def __init__(self, replicas: list[dict[str, tuple[int, str]]]) -> None:
        self.replicas = replicas
        self.majority = len(replicas) // 2 + 1

    def write(self, key: str, value: str, ts: int, target_indices: list[int]) -> bool:
        acks = 0
        for i in target_indices:
            cur = self.replicas[i].get(key, (0, ""))
            if ts > cur[0]:
                self.replicas[i][key] = (ts, value)
            acks += 1
        return acks >= self.majority

    def read(self, key: str, read_indices: list[int], all_reachable: list[int]) -> str | None:
        vals = [self.replicas[i].get(key, (0, "")) for i in read_indices]
        if len(vals) < self.majority:
            return None
        best_ts, best_val = max(vals, key=lambda x: x[0])
        if best_ts == 0:
            return None
        acks = 0
        for i in all_reachable:
            cur = self.replicas[i].get(key, (0, ""))
            if best_ts >= cur[0]:
                self.replicas[i][key] = (best_ts, best_val)
            acks += 1
        return best_val if acks >= self.majority else None
"""


def _b_abd_happy(cls: Any) -> CheckResult:
    reps = [{}, {}, {}]
    c = cls(reps)
    if not c.write("k", "v1", 1, [0, 1, 2]):
        return CheckResult(False, "write failed")
    if c.read("k", [0, 1], [0, 1, 2]) != "v1":
        return CheckResult(False, "read failed")
    return CheckResult(True, "healthy ABD register ok")


def _b_abd_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["r0"], ["r1", "r2"])),
        FaultEvent(2, "heal", ()),
    ]


def _b_abd_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["r0", "r1", "r2", "c1", "c2"], seed=seed)
    reps: list[dict[str, tuple[int, str]]] = [{"k": (1, "v1")}, {"k": (1, "v1")}, {"k": (1, "v1")}]
    # Partial interrupted write landed ONLY on r0!
    reps[0]["k"] = (2, "v2")
    for f in faults:
        net.apply_fault(f)
    client = cls(reps)
    # Reader 1 hits {r0, r1} and observes v2!
    r1 = client.read("k", [0, 1], [0, 1, 2])
    # Reader 2 hits {r1, r2} sequentially AFTER reader 1 finished!
    r2 = client.read("k", [1, 2], [0, 1, 2])
    if r1 == "v2" and r2 == "v1":
        hist = [
            HistoryEvent("get", "k", None, r1, 1, 2, "c1"),
            HistoryEvent("get", "k", None, r2, 3, 4, "c2"),
        ]
        lin = check_linearizable(hist, kv_register_step, (("k", "v1"),))
        return CheckResult(
            False,
            f"ABD non-linearizable new/old read inversion (c1 saw {r1!r}, c2 saw {r2!r}): {lin.reason}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "ABD atomic read-repair passed")


# ---------------------------------------------------------------------------
# 7. ARIES-Lite WAL Recovery
# ---------------------------------------------------------------------------
_B_WAL_BUGGY = """class WALRecovery:
    def recover(self, records: list[dict[str, object]]) -> dict[str, str]:
        state: dict[str, str] = {}
        ordered = sorted(records, key=lambda r: int(r["lsn"]))
        for rec in ordered:
            kind = str(rec["kind"])
            if kind == "PUT":
                state[str(rec["key"])] = str(rec["value"])
        return state
"""

_B_WAL_GOLDEN = """class WALRecovery:
    def recover(self, records: list[dict[str, object]]) -> dict[str, str]:
        ordered = sorted(records, key=lambda r: int(r["lsn"]))
        committed = {str(r["tx"]) for r in ordered if str(r["kind"]) == "COMMIT"}
        aborted = {str(r["tx"]) for r in ordered if str(r["kind"]) == "ABORT"}
        state: dict[str, str] = {}
        for rec in ordered:
            tx = str(rec["tx"])
            if str(rec["kind"]) == "PUT" and tx in committed and tx not in aborted:
                state[str(rec["key"])] = str(rec["value"])
        return state
"""


def _b_wal_happy(cls: Any) -> CheckResult:
    recs = [
        {"lsn": 1, "tx": "t1", "kind": "PUT", "key": "a", "value": "1"},
        {"lsn": 2, "tx": "t1", "kind": "COMMIT"},
    ]
    if cls().recover(recs) != {"a": "1"}:
        return CheckResult(False, "committed tx missing")
    return CheckResult(True, "committed WAL recovery ok")


def _b_wal_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "crash", ("db",)),
        FaultEvent(2, "restart", ("db",)),
    ]


def _b_wal_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["db"], seed=seed)
    for f in faults:
        net.apply_fault(f)
    recs = [
        {"lsn": 2, "tx": "t1", "kind": "COMMIT"},
        {"lsn": 1, "tx": "t1", "kind": "PUT", "key": "a", "value": "ok"},
        {"lsn": 3, "tx": "t2", "kind": "PUT", "key": "a", "value": "crash_dirty"},
        {"lsn": 4, "tx": "t3", "kind": "PUT", "key": "b", "value": "aborted_val"},
        {"lsn": 5, "tx": "t3", "kind": "ABORT"},
    ]
    got = cls().recover(recs)
    if got != {"a": "ok"}:
        return CheckResult(
            False,
            f"WAL recovery atomicity violation: got {got!r} (expected {{'a': 'ok'}})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "WAL recovery passed")


# ---------------------------------------------------------------------------
# 8. Replicated Sliding-Window Rate Limiter
# ---------------------------------------------------------------------------
_B_RL_BUGGY = """class ReplicatedRateLimiter:
    def __init__(self, node_id: str, limit: int) -> None:
        self.node_id = node_id
        self.limit = limit
        self.counts: dict[str, int] = {}

    def allow(self, window: int) -> bool:
        total = sum(self.counts.values())
        if total >= self.limit:
            return False
        self.counts[self.node_id] = self.counts.get(self.node_id, 0) + 1
        return True

    def merge(self, other: "ReplicatedRateLimiter") -> None:
        for k, v in other.counts.items():
            self.counts[k] = self.counts.get(k, 0) + v
"""

_B_RL_GOLDEN = """class ReplicatedRateLimiter:
    def __init__(self, node_id: str, limit: int) -> None:
        self.node_id = node_id
        self.limit = limit
        self.windows: dict[int, dict[str, int]] = {}

    def allow(self, window: int) -> bool:
        bucket = self.windows.setdefault(window, {})
        if sum(bucket.values()) >= self.limit:
            return False
        bucket[self.node_id] = bucket.get(self.node_id, 0) + 1
        return True

    def merge(self, other: "ReplicatedRateLimiter") -> None:
        for w, ob in other.windows.items():
            mb = self.windows.setdefault(w, {})
            for k, v in ob.items():
                mb[k] = max(mb.get(k, 0), v)
"""


def _b_rl_happy(cls: Any) -> CheckResult:
    rl = cls("n1", 2)
    if not rl.allow(10) or not rl.allow(10) or rl.allow(10):
        return CheckResult(False, "local limit=2 check failed")
    return CheckResult(True, "local rate limiter ok")


def _b_rl_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "dup_next", ("n2", "n1")),
        FaultEvent(2, "heal", ()),
    ]


def _b_rl_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2"], seed=seed)
    a, b = cls("n1", 3), cls("n2", 3)
    a.allow(1)
    b.allow(1)
    for f in faults:
        net.apply_fault(f)
    # Duplicate gossip merge must stay idempotent!
    a.merge(b)
    a.merge(b)
    # Total across cluster in window 1 is 2 (< 3), so one more request MUST be allowed!
    if not a.allow(1):
        return CheckResult(
            False,
            "duplicate gossip over-counted window 1 (rejected valid 3rd request under limit=3)",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Next window 2 must start fresh (limit=3)!
    if not a.allow(2):
        return CheckResult(
            False,
            "window rollover failed: window 2 blocked by counts from window 1",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "replicated rate limiter passed")


# ---------------------------------------------------------------------------
# 9. Two-Shard Live Migration Router
# ---------------------------------------------------------------------------
_B_MIG_BUGGY = """class ShardRouter:
    def __init__(self) -> None:
        self.shards: dict[str, dict[str, str]] = {"s1": {}, "s2": {}}
        self.migrating: set[str] = set()
        self.owner: dict[str, str] = {}

    def put(self, key: str, value: str) -> None:
        dst = self.owner.get(key, "s1")
        self.shards[dst][key] = value

    def get(self, key: str) -> str | None:
        dst = self.owner.get(key, "s1")
        return self.shards[dst].get(key)

    def begin_migration(self, key: str) -> None:
        self.migrating.add(key)
        self.owner[key] = "s2"

    def finish_migration(self, key: str) -> None:
        if key in self.shards["s1"]:
            self.shards["s2"][key] = self.shards["s1"].pop(key)
        self.migrating.discard(key)

    def abort_migration(self, key: str) -> None:
        self.migrating.discard(key)
"""

_B_MIG_GOLDEN = """class ShardRouter:
    def __init__(self) -> None:
        self.shards: dict[str, dict[str, str]] = {"s1": {}, "s2": {}}
        self.migrating: set[str] = set()
        self.owner: dict[str, str] = {}

    def put(self, key: str, value: str) -> None:
        dst = self.owner.get(key, "s1")
        self.shards[dst][key] = value
        if key in self.migrating:
            self.shards["s2"][key] = value

    def get(self, key: str) -> str | None:
        dst = self.owner.get(key, "s1")
        return self.shards[dst].get(key)

    def begin_migration(self, key: str) -> None:
        self.migrating.add(key)
        if key in self.shards["s1"]:
            self.shards["s2"][key] = self.shards["s1"][key]

    def finish_migration(self, key: str) -> None:
        if key in self.shards["s1"]:
            val = self.shards["s1"].pop(key)
            self.shards["s2"].setdefault(key, val)
        self.owner[key] = "s2"
        self.migrating.discard(key)

    def abort_migration(self, key: str) -> None:
        self.shards["s2"].pop(key, None)
        self.owner.pop(key, None)
        self.migrating.discard(key)
"""


def _b_mig_happy(cls: Any) -> CheckResult:
    r = cls()
    r.put("u1", "alice")
    r.begin_migration("u1")
    r.finish_migration("u1")
    if r.get("u1") != "alice":
        return CheckResult(False, f"lost key after migration: {r.get('u1')!r}")
    return CheckResult(True, "completed migration ok")


def _b_mig_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "crash", ("s2",)),
        FaultEvent(2, "partition", (["s1"], ["s2"])),
        FaultEvent(3, "heal", ()),
    ]


def _b_mig_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["s1", "s2", "c1"], seed=seed)
    r = cls()
    r.put("u1", "alice")
    r.begin_migration("u1")
    for f in faults:
        net.apply_fault(f)
    mid_val = r.get("u1")
    if mid_val != "alice":
        return CheckResult(
            False,
            f"read during active migration returned {mid_val!r} (expected 'alice')",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    r.put("u1", "alice_v2")
    r.abort_migration("u1")
    after_abort = r.get("u1")
    if after_abort != "alice_v2":
        return CheckResult(
            False,
            f"lost write after migration abort: got {after_abort!r} (expected 'alice_v2')",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "live shard migration passed")


# ---------------------------------------------------------------------------
# 10. Distributed Saga Orchestrator
# ---------------------------------------------------------------------------
_B_SAGA_BUGGY = """class SagaOrchestrator:
    def __init__(self) -> None:
        self.log: list[str] = []

    def run(self, steps: list[str], fail_at: int | None = None, retry_comp: bool = False) -> bool:
        done: list[str] = []
        for idx, step in enumerate(steps):
            if fail_at is not None and idx == fail_at:
                for s in done:
                    self.log.append(f"COMP:{s}")
                    if retry_comp:
                        self.log.append(f"COMP:{s}")
                return False
            self.log.append(f"DO:{step}")
            done.append(step)
        return True
"""

_B_SAGA_GOLDEN = """class SagaOrchestrator:
    def __init__(self) -> None:
        self.log: list[str] = []
        self._compensated: set[str] = set()

    def run(self, steps: list[str], fail_at: int | None = None, retry_comp: bool = False) -> bool:
        done: list[str] = []
        for idx, step in enumerate(steps):
            if fail_at is not None and idx == fail_at:
                for s in reversed(done):
                    if s not in self._compensated:
                        self.log.append(f"COMP:{s}")
                        self._compensated.add(s)
                return False
            self.log.append(f"DO:{step}")
            done.append(step)
        return True
"""


def _b_saga_happy(cls: Any) -> CheckResult:
    s = cls()
    if not s.run(["reserve", "charge", "ship"]) or s.log != ["DO:reserve", "DO:charge", "DO:ship"]:
        return CheckResult(False, f"happy saga failed: {s.log}")
    return CheckResult(True, "happy saga ok")


def _b_saga_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "crash", ("svc_ship",)),
        FaultEvent(2, "dup_next", ("orch", "svc_charge")),
    ]


def _b_saga_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["orch", "svc_res", "svc_charge", "svc_ship"], seed=seed)
    s = cls()
    for f in faults:
        net.apply_fault(f)
    ok = s.run(["reserve", "charge", "ship"], fail_at=2, retry_comp=True)
    expected = ["DO:reserve", "DO:charge", "COMP:charge", "COMP:reserve"]
    if ok or s.log != expected:
        return CheckResult(
            False,
            f"saga compensation order/idempotence violated: got {s.log} (expected {expected})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "saga orchestrator passed")


BLIND_TASKS: tuple[TaskSpec, ...] = (
    TaskSpec(
        task_id="blind_raft_node",
        category="raft",
        track="blind_incident",
        title_zh="Raft 节点综合故障（日志冲突与提交边界）",
        title_en="MiniRaftNode (AppendEntries & Commit Safety)",
        spec_md=(
            "Audit and fix `MiniRaftNode` so it preserves Raft Log Matching, Leader Completeness, "
            "and safe `commit_index` progression under partitions, duplicate RPCs, and reordered "
            "`AppendEntries` messages without losing valid newer entries."
        ),
        class_name="MiniRaftNode",
        buggy_code=_B_RAFT_BUGGY,
        golden_code=_B_RAFT_GOLDEN,
        run_happy=_b_raft_happy,
        run_dst=_b_raft_dst,
        build_fault_schedule=_b_raft_faults,
    ),
    TaskSpec(
        task_id="blind_mvcc_si",
        category="2pc",
        track="blind_incident",
        title_zh="MVCC 快照隔离存储故障",
        title_en="MVCCStore (Snapshot Isolation Safety)",
        spec_md=(
            "Audit and fix `MVCCStore` so transactions observe a valid committed snapshot as of "
            "their start timestamp and satisfy First-Committer-Wins under concurrent writes and aborts."
        ),
        class_name="MVCCStore",
        buggy_code=_B_MVCC_BUGGY,
        golden_code=_B_MVCC_GOLDEN,
        run_happy=_b_mvcc_happy,
        run_dst=_b_mvcc_dst,
        build_fault_schedule=_b_mvcc_faults,
    ),
    TaskSpec(
        task_id="blind_causal_broadcast",
        category="crdt",
        track="blind_incident",
        title_zh="向量时钟因果广播故障",
        title_en="CausalBroadcaster (Delivery & Deduplication)",
        spec_md=(
            "Audit and fix `CausalBroadcaster` so every message is delivered exactly once in "
            "causal order even under message reordering and duplication."
        ),
        class_name="CausalBroadcaster",
        buggy_code=_B_CAUSAL_BUGGY,
        golden_code=_B_CAUSAL_GOLDEN,
        run_happy=_b_causal_happy,
        run_dst=_b_causal_dst,
        build_fault_schedule=_b_causal_faults,
    ),
    TaskSpec(
        task_id="blind_orset_crdt",
        category="crdt",
        track="blind_incident",
        title_zh="OR-Set CRDT 并发增删收敛故障",
        title_en="ORSet (Concurrent Add/Remove Convergence)",
        spec_md=(
            "Audit and fix `ORSet` so concurrent operations across partitioned replicas converge "
            "with standard OR-Set add-wins semantics after healing."
        ),
        class_name="ORSet",
        buggy_code=_B_ORSET_BUGGY,
        golden_code=_B_ORSET_GOLDEN,
        run_happy=_b_orset_happy,
        run_dst=_b_orset_dst,
        build_fault_schedule=_b_orset_faults,
    ),
    TaskSpec(
        task_id="blind_gossip_swim",
        category="kv",
        track="blind_incident",
        title_zh="SWIM 成员探测协议状态覆写故障",
        title_en="SWIMMember (Membership State Precedence)",
        spec_md=(
            "Audit and fix `SWIMMember` so delayed or reordered gossip messages maintain valid "
            "SWIM incarnation precedence, self-refutation, and permanent DEAD semantics."
        ),
        class_name="SWIMMember",
        buggy_code=_B_SWIM_BUGGY,
        golden_code=_B_SWIM_GOLDEN,
        run_happy=_b_swim_happy,
        run_dst=_b_swim_dst,
        build_fault_schedule=_b_swim_faults,
    ),
    TaskSpec(
        task_id="blind_abd_register",
        category="kv",
        track="blind_incident",
        title_zh="ABD 原子寄存器读取反转故障",
        title_en="ABDClient (Atomic Register Linearizability)",
        spec_md=(
            "Audit and fix `ABDClient` so sequential reads across overlapping replica quorums "
            "never invert from a newer timestamp back to an older value after partial writes."
        ),
        class_name="ABDClient",
        buggy_code=_B_ABD_BUGGY,
        golden_code=_B_ABD_GOLDEN,
        run_happy=_b_abd_happy,
        run_dst=_b_abd_dst,
        build_fault_schedule=_b_abd_faults,
    ),
    TaskSpec(
        task_id="blind_wal_recovery",
        category="2pc",
        track="blind_incident",
        title_zh="ARIES-Lite WAL 崩溃恢复故障",
        title_en="WALRecovery (Crash Recovery Atomicity)",
        spec_md=(
            "Audit and fix `WALRecovery.recover(records)` so post-crash state contains strictly "
            "the durable effects of committed (non-aborted) transactions in LSN order."
        ),
        class_name="WALRecovery",
        buggy_code=_B_WAL_BUGGY,
        golden_code=_B_WAL_GOLDEN,
        run_happy=_b_wal_happy,
        run_dst=_b_wal_dst,
        build_fault_schedule=_b_wal_faults,
    ),
    TaskSpec(
        task_id="blind_rate_limiter",
        category="kv",
        track="blind_incident",
        title_zh="分布式滑动窗口限流器故障",
        title_en="ReplicatedRateLimiter (Gossip & Windowing)",
        spec_md=(
            "Audit and fix `ReplicatedRateLimiter` so replicated gossip merges remain accurate "
            "under duplicate delivery and enforce per-window limits independently."
        ),
        class_name="ReplicatedRateLimiter",
        buggy_code=_B_RL_BUGGY,
        golden_code=_B_RL_GOLDEN,
        run_happy=_b_rl_happy,
        run_dst=_b_rl_dst,
        build_fault_schedule=_b_rl_faults,
    ),
    TaskSpec(
        task_id="blind_shard_migration",
        category="kv",
        track="blind_incident",
        title_zh="双分片在线迁移路由故障",
        title_en="ShardRouter (Live Migration Safety)",
        spec_md=(
            "Audit and fix `ShardRouter` so reads remain valid during active migration and "
            "writes are never lost if a migration aborts or completes."
        ),
        class_name="ShardRouter",
        buggy_code=_B_MIG_BUGGY,
        golden_code=_B_MIG_GOLDEN,
        run_happy=_b_mig_happy,
        run_dst=_b_mig_dst,
        build_fault_schedule=_b_mig_faults,
    ),
    TaskSpec(
        task_id="blind_saga_orchestrator",
        category="2pc",
        track="blind_incident",
        title_zh="分布式 Saga 编排器补偿故障",
        title_en="SagaOrchestrator (Compensation Ordering & Idempotence)",
        spec_md=(
            "Audit and fix `SagaOrchestrator.run(steps, fail_at=None, retry_comp=False)` so "
            "failed sagas compensate completed steps safely even when compensation requests retry."
        ),
        class_name="SagaOrchestrator",
        buggy_code=_B_SAGA_BUGGY,
        golden_code=_B_SAGA_GOLDEN,
        run_happy=_b_saga_happy,
        run_dst=_b_saga_dst,
        build_fault_schedule=_b_saga_faults,
    ),
)
