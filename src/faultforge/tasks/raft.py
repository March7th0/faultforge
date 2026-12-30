"""4 canonical Raft safety bug tasks (Figure 8 commit, stale term vote, log up-to-date, stale read)."""

from __future__ import annotations

import random
from typing import Any

from faultforge.invariants import check_raft_election_safety, check_raft_log_matching
from faultforge.sim import FaultEvent, SimNetwork
from faultforge.tasks.base import CheckResult, TaskSpec

__all__ = ["RAFT_TASKS"]

# ---------------------------------------------------------------------------
# 1. Raft Figure 8 Commit Rule (§5.4.2)
# ---------------------------------------------------------------------------
_FIG8_BUGGY = """class RaftCommitRule:
    \"\"\"Decides the highest log index safe for a leader to commit given match_index.\"\"\"

    def advance_commit(
        self,
        log_terms: list[int],
        current_term: int,
        commit_index: int,
        match_index: dict[str, int],
        cluster_size: int,
    ) -> int:
        # BUG (Raft Figure 8): commits entries from PREVIOUS terms purely by majority count!
        majority = cluster_size // 2 + 1
        new_commit = commit_index
        for idx in range(commit_index + 1, len(log_terms)):
            replicated = sum(1 for m in match_index.values() if m >= idx)
            if replicated >= majority:
                new_commit = idx
        return new_commit
"""

_FIG8_GOLDEN = """class RaftCommitRule:
    \"\"\"Decides the highest log index safe for a leader to commit given match_index.\"\"\"

    def advance_commit(
        self,
        log_terms: list[int],
        current_term: int,
        commit_index: int,
        match_index: dict[str, int],
        cluster_size: int,
    ) -> int:
        majority = cluster_size // 2 + 1
        new_commit = commit_index
        for idx in range(commit_index + 1, len(log_terms)):
            if log_terms[idx] != current_term:
                continue
            replicated = sum(1 for m in match_index.values() if m >= idx)
            if replicated >= majority:
                new_commit = idx
        return new_commit
"""


def _fig8_happy(cls: Any) -> CheckResult:
    r = cls()
    # Normal single-term replication: leader in term 2 replicates index 1..2 to majority (3/5).
    c = r.advance_commit([0, 2, 2], 2, 0, {"n1": 2, "n2": 2, "n3": 2, "n4": 0, "n5": 0}, 5)
    if c != 2:
        return CheckResult(False, f"expected commit_index=2, got {c}")
    c2 = r.advance_commit([0, 2, 2], 2, 0, {"n1": 2, "n2": 2, "n3": 0, "n4": 0, "n5": 0}, 5)
    if c2 != 0:
        return CheckResult(False, f"expected commit_index=0 with minority, got {c2}")
    return CheckResult(True, "single-term majority commit passed")


def _fig8_faults(seed: int) -> list[FaultEvent]:
    rng = random.Random(seed)
    return [
        FaultEvent(1, "partition", (["n1", "n2"], ["n3", "n4", "n5"])),
        FaultEvent(2, "crash", ("n1",)),
        FaultEvent(3, "clock_skew", ("n4", rng.randint(-2, 2))),
        FaultEvent(4, "restart", ("n1",)),
        FaultEvent(5, "heal", ()),
        FaultEvent(6, "partition", (["n1", "n2", "n3"], ["n4", "n5"])),
        FaultEvent(7, "crash", ("n5",)),
    ]


def _fig8_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3", "n4", "n5"], seed=seed)
    rule = cls()
    # Execute Figure-8 scenario when partition & crash isolate old-term entry (term 2 at index 2)
    old_term_entry_present = False
    leader_replicated_old = False
    overwritten_by_term3 = False
    for f in faults:
        net.apply_fault(f)
        if f.kind == "partition":
            old_term_entry_present = True
            net.send("n1", "n2", "AppendEntries(t=2,idx=2)", {"term": 2})
        elif f.kind == "restart":
            leader_replicated_old = True
            net.send("n1", "n3", "AppendEntries(t=2,idx=2)", {"term": 2})
        elif f.kind == "heal":
            overwritten_by_term3 = True
            net.send("n5", "n1", "AppendEntries(t=3,idx=2)", {"term": 3})

    log_terms = [0, 1, 2]
    # Leader in term 4 replicates term-2 entry to {n1, n2, n3} (3/5), NO term-4 entry committed!
    commit_n1 = rule.advance_commit(log_terms, 4, 1, {"n1": 2, "n2": 2, "n3": 2, "n4": 1, "n5": 1}, 5)
    # Check invariants only when the fault schedule triggers the Figure-8 interleaving
    if old_term_entry_present and leader_replicated_old and overwritten_by_term3 and commit_n1 >= 2:
        inv = check_raft_log_matching(
            {
                "n1": [(1, "x=1"), (2, "x=OLD")],
                "n5": [(1, "x=1"), (3, "x=NEW")],
            }
        )
        return CheckResult(
            False,
            f"Raft Figure-8 violation: leader (term=4) committed old-term index 2 (term=2) "
            f"without committing a current-term entry -> {inv.detail}",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Also directly test invariant: must NOT advance commit_index past 1 for old-term entry in term 4
    c_direct = rule.advance_commit([0, 1, 2], 4, 1, {"n1": 2, "n2": 2, "n3": 2, "n4": 1, "n5": 1}, 5)
    if c_direct > 1 and old_term_entry_present:
        return CheckResult(
            False,
            f"Raft Figure-8 violation: committed index {c_direct} of term {log_terms[c_direct]} "
            "while current_term=4",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Must still commit when a current-term (term=4) entry reaches majority at index 3!
    c_safe = rule.advance_commit([0, 1, 2, 4], 4, 1, {"n1": 3, "n2": 3, "n3": 3, "n4": 1, "n5": 1}, 5)
    if c_safe != 3:
        return CheckResult(
            False,
            f"liveness bug: failed to commit current-term entry at index 3 (got {c_safe})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "raft Figure-8 commit safety & liveness passed")


# ---------------------------------------------------------------------------
# 2. Raft Stale-Term Vote / Double-Leader Election (§5.2)
# ---------------------------------------------------------------------------
_STALE_VOTE_BUGGY = """class RaftVoter:
    \"\"\"Tracks current_term and voted_for for a Raft node.\"\"\"

    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.current_term = 0
        self.voted_for: str | None = None

    def handle_request_vote(self, req_term: int, candidate_id: str) -> bool:
        if req_term < self.current_term:
            return False
        if req_term > self.current_term:
            self.current_term = req_term
            # BUG: forgot to reset self.voted_for = None on new higher term,
            # AND allows granting a second vote if candidate matches or voted_for is None!
        if self.voted_for is None or self.voted_for == candidate_id:
            self.voted_for = candidate_id
            return True
        # BUG: also grants vote in same term when req_term == current_term without checking voted_for strictly
        if req_term == self.current_term and len(candidate_id) > len(self.voted_for):
            self.voted_for = candidate_id
            return True
        return False
"""

_STALE_VOTE_GOLDEN = """class RaftVoter:
    \"\"\"Tracks current_term and voted_for for a Raft node.\"\"\"

    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.current_term = 0
        self.voted_for: str | None = None

    def handle_request_vote(self, req_term: int, candidate_id: str) -> bool:
        if req_term < self.current_term:
            return False
        if req_term > self.current_term:
            self.current_term = req_term
            self.voted_for = None
        if self.voted_for is None or self.voted_for == candidate_id:
            self.voted_for = candidate_id
            return True
        return False
"""


def _stale_vote_happy(cls: Any) -> CheckResult:
    v = cls("n1")
    if not v.handle_request_vote(1, "candA"):
        return CheckResult(False, "expected vote granted for first candidate")
    if not v.handle_request_vote(1, "candA"):
        return CheckResult(False, "expected idempotent vote for same candidate")
    if v.handle_request_vote(0, "candB"):
        return CheckResult(False, "expected stale term 0 rejected")
    return CheckResult(True, "basic RequestVote passed")


def _stale_vote_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["n1"], ["n2", "n3"])),
        FaultEvent(2, "drop_next", ("n1", "n2")),
        FaultEvent(3, "dup_next", ("n2", "n3")),
        FaultEvent(4, "heal", ()),
        FaultEvent(5, "crash", ("n2",)),
        FaultEvent(6, "restart", ("n2",)),
    ]


def _stale_vote_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3"], seed=seed)
    voters = {n: cls(n) for n in ("n1", "n2", "n3")}
    for f in faults:
        net.apply_fault(f)
    # Term 1: candidate "a" gets votes from n1, n2; then in SAME term 1 candidate "candB" requests votes!
    votes_a = [n for n, v in voters.items() if n in ("n1", "n2") and v.handle_request_vote(1, "a")]
    votes_b = [n for n, v in voters.items() if n in ("n2", "n3") and v.handle_request_vote(1, "candB")]
    leaders: dict[int, list[str]] = {1: []}
    if len(votes_a) >= 2:
        leaders[1].append("a")
    if len(votes_b) >= 2:
        leaders[1].append("candB")
    net.send("a", "n2", "RequestVote(t=1)", {"cand": "a"})
    net.send("candB", "n2", "RequestVote(t=1)", {"cand": "candB"})
    inv = check_raft_election_safety(leaders)
    if not inv.ok:
        return CheckResult(
            False,
            f"double-vote split-brain in term 1: {inv.detail} (votes_a={votes_a}, votes_b={votes_b})",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    # Higher term 2 must reset voted_for so a fresh leader can be elected (liveness)!
    if any(f.kind == "heal" for f in faults):
        votes_t2 = [n for n, v in voters.items() if v.handle_request_vote(2, "c2")]
        if len(votes_t2) < 2:
            return CheckResult(
                False,
                f"liveness bug: voted_for was not reset on term advance to 2 (votes_t2={votes_t2})",
                trace=[e.to_dict() for e in net.trace],
                faults_used=faults,
                violation_tick=net.tick,
            )
    return CheckResult(True, "raft election safety & term-advance liveness passed")


# ---------------------------------------------------------------------------
# 3. Raft Log Up-To-Date Check (§5.4.1)
# ---------------------------------------------------------------------------
_UPTODATE_BUGGY = """class LogUpToDateChecker:
    \"\"\"Checks whether candidate log (last_term, last_idx) is at least as up-to-date as voter's.\"\"\"

    def is_up_to_date(
        self,
        cand_last_term: int,
        cand_last_idx: int,
        voter_last_term: int,
        voter_last_idx: int,
    ) -> bool:
        # BUG: compares log LENGTH first instead of last_log_term first!
        if cand_last_idx != voter_last_idx:
            return cand_last_idx > voter_last_idx
        return cand_last_term >= voter_last_term
"""

_UPTODATE_GOLDEN = """class LogUpToDateChecker:
    \"\"\"Checks whether candidate log (last_term, last_idx) is at least as up-to-date as voter's.\"\"\"

    def is_up_to_date(
        self,
        cand_last_term: int,
        cand_last_idx: int,
        voter_last_term: int,
        voter_last_idx: int,
    ) -> bool:
        if cand_last_term != voter_last_term:
            return cand_last_term > voter_last_term
        return cand_last_idx >= voter_last_idx
"""


def _uptodate_happy(cls: Any) -> CheckResult:
    c = cls()
    if not c.is_up_to_date(2, 5, 2, 4):
        return CheckResult(False, "longer log in same term must win")
    if not c.is_up_to_date(3, 6, 2, 5):
        return CheckResult(False, "higher term & longer log must win")
    if c.is_up_to_date(1, 3, 2, 5):
        return CheckResult(False, "shorter & lower term must lose")
    return CheckResult(True, "basic log up-to-date checks passed")


def _uptodate_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["n1", "n2"], ["n3"])),
        FaultEvent(2, "crash", ("n3",)),
        FaultEvent(3, "heal", ()),
        FaultEvent(4, "restart", ("n3",)),
        FaultEvent(5, "partition", (["n1"], ["n2", "n3"])),
    ]


def _uptodate_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    net = SimNetwork(["n1", "n2", "n3"], seed=seed)
    chk = cls()
    for f in faults:
        net.apply_fault(f)
    # After partition + restart, n1 has longer stale log (term=2, len=10), n2/n3 committed (term=3, len=4)
    has_part = any(f.kind == "partition" for f in faults)
    if has_part and chk.is_up_to_date(2, 10, 3, 4):
        net.send("n1", "n2", "RequestVote(last_t=2,last_i=10)", {"last_term": 2, "last_idx": 10})
        return CheckResult(
            False,
            "Leader Completeness violation: granted vote to stale term=2 longer log (idx=10) "
            "over voter with higher term=3 shorter log (idx=4)",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    if not chk.is_up_to_date(3, 4, 2, 10):
        return CheckResult(
            False,
            "liveness bug: rejected candidate with higher last_log_term=3 (idx=4) vs voter (term=2, idx=10)",
            trace=[e.to_dict() for e in net.trace],
            faults_used=faults,
            violation_tick=net.tick,
        )
    return CheckResult(True, "Raft §5.4.1 log up-to-date safety passed")


# ---------------------------------------------------------------------------
# 4. Raft Stale Leader Read (ReadIndex / Lease-free Quorum Heartbeat)
# ---------------------------------------------------------------------------
_STALE_READ_BUGGY = """class LeaderReadGuard:
    \"\"\"Determines whether a leader may serve a linearizable read without stale data.\"\"\"

    def __init__(self, cluster_size: int) -> None:
        self.cluster_size = cluster_size
        self.role = "leader"
        self.term = 1

    def can_serve_linearizable_read(
        self,
        heartbeat_acks: set[str],
        highest_seen_term: int,
    ) -> bool:
        # BUG: trusts local `self.role == 'leader'` without verifying quorum heartbeat acks!
        if highest_seen_term > self.term:
            self.term = highest_seen_term
            self.role = "follower"
            return False
        return self.role == "leader"
"""

_STALE_READ_GOLDEN = """class LeaderReadGuard:
    \"\"\"Determines whether a leader may serve a linearizable read without stale data.\"\"\"

    def __init__(self, cluster_size: int) -> None:
        self.cluster_size = cluster_size
        self.role = "leader"
        self.term = 1

    def can_serve_linearizable_read(
        self,
        heartbeat_acks: set[str],
        highest_seen_term: int,
    ) -> bool:
        if highest_seen_term > self.term:
            self.term = highest_seen_term
            self.role = "follower"
            return False
        if self.role != "leader":
            return False
        majority = self.cluster_size // 2 + 1
        return len(heartbeat_acks) >= majority
"""


def _stale_read_happy(cls: Any) -> CheckResult:
    g = cls(3)
    if not g.can_serve_linearizable_read({"n1", "n2", "n3"}, 1):
        return CheckResult(False, "healthy leader with full acks must serve reads")
    if g.can_serve_linearizable_read({"n1", "n2"}, 2):
        return CheckResult(False, "leader seeing higher term must step down")
    return CheckResult(True, "healthy linearizable read passed")


def _stale_read_faults(seed: int) -> list[FaultEvent]:
    return [
        FaultEvent(1, "partition", (["n1"], ["n2", "n3"])),
        FaultEvent(2, "drop_next", ("n1", "n2")),
        FaultEvent(3, "drop_next", ("n1", "n3")),
        FaultEvent(4, "heal", ()),
    ]


def _stale_read_dst(cls: Any, faults: list[FaultEvent], seed: int) -> CheckResult:
    from faultforge.linearizability import HistoryEvent, check_linearizable, kv_register_step

    net = SimNetwork(["n1", "n2", "n3"], seed=seed)
    guard = cls(3)
    part_active = False
    for f in faults:
        net.apply_fault(f)
        if f.kind == "partition":
            part_active = True
        elif f.kind == "heal":
            part_active = False
        if part_active:
            net.send("n1", "n2", "Heartbeat(t=1)", {"term": 1})
            if guard.can_serve_linearizable_read({"n1"}, 1):
                history = [
                    HistoryEvent("put", "k", "new", "ok", 1, 2, "c_new"),
                    HistoryEvent("get", "k", None, "old", 3, 4, "c_stale"),
                ]
                lin = check_linearizable(history, kv_register_step, ())
                if not lin.linearizable:
                    return CheckResult(
                        False,
                        f"stale leader read under partition (acks={{'n1'}} of 3): {lin.reason}",
                        trace=[e.to_dict() for e in net.trace],
                        faults_used=faults,
                        violation_tick=net.tick,
                    )
    return CheckResult(True, "linearizable ReadIndex quorum guard passed")


RAFT_TASKS: tuple[TaskSpec, ...] = (
    TaskSpec(
        task_id="raft_figure8_commit",
        category="raft",
        title_zh="Raft 图 8 提交规则（禁止直接提交旧任期日志）",
        title_en="Raft Figure-8 Commit Rule (§5.4.2)",
        spec_md=(
            "Implement `RaftCommitRule.advance_commit(log_terms, current_term, commit_index, "
            "match_index, cluster_size) -> int`. Per Raft §5.4.2 (Figure 8), a leader may ONLY "
            "advance `commit_index` by counting replicas for an entry whose `log_terms[idx] == current_term`."
            " Earlier entries are committed indirectly once a current-term entry reaches a majority."
        ),
        class_name="RaftCommitRule",
        buggy_code=_FIG8_BUGGY,
        golden_code=_FIG8_GOLDEN,
        run_happy=_fig8_happy,
        run_dst=_fig8_dst,
        build_fault_schedule=_fig8_faults,
    ),
    TaskSpec(
        task_id="raft_stale_term_vote",
        category="raft",
        title_zh="Raft 选举安全（同任期双票与升任重置）",
        title_en="Raft Election Safety (Single Vote per Term & Reset)",
        spec_md=(
            "Implement `RaftVoter.handle_request_vote(req_term, candidate_id) -> bool`. "
            "Reject `req_term < current_term`. When `req_term > current_term`, update `current_term` "
            "and reset `voted_for = None`. Grant at most one distinct candidate per term "
            "(idempotent for the same `candidate_id`)."
        ),
        class_name="RaftVoter",
        buggy_code=_STALE_VOTE_BUGGY,
        golden_code=_STALE_VOTE_GOLDEN,
        run_happy=_stale_vote_happy,
        run_dst=_stale_vote_dst,
        build_fault_schedule=_stale_vote_faults,
    ),
    TaskSpec(
        task_id="raft_log_up_to_date_bug",
        category="raft",
        title_zh="Raft 日志新旧比较（§5.4.1 先比任期再比长度）",
        title_en="Raft Log Up-To-Date Comparison (§5.4.1)",
        spec_md=(
            "Implement `LogUpToDateChecker.is_up_to_date(cand_last_term, cand_last_idx, "
            "voter_last_term, voter_last_idx) -> bool`. Per Raft §5.4.1, compare last entry TERM "
            "first; only if terms are equal compare last index (`>=`)."
        ),
        class_name="LogUpToDateChecker",
        buggy_code=_UPTODATE_BUGGY,
        golden_code=_UPTODATE_GOLDEN,
        run_happy=_uptodate_happy,
        run_dst=_uptodate_dst,
        build_fault_schedule=_uptodate_faults,
    ),
    TaskSpec(
        task_id="raft_stale_leader_read",
        category="raft",
        title_zh="Raft 线性一致读守卫（隔离旧 Leader 禁读）",
        title_en="Raft Linearizable Read Guard (Quorum Heartbeat)",
        spec_md=(
            "Implement `LeaderReadGuard.can_serve_linearizable_read("
            "heartbeat_acks, highest_seen_term) -> bool`. "
            "Step down if `highest_seen_term > self.term`. Only serve a read if still leader AND "
            "`len(heartbeat_acks) >= cluster_size // 2 + 1` (majority confirmed for this term)."
        ),
        class_name="LeaderReadGuard",
        buggy_code=_STALE_READ_BUGGY,
        golden_code=_STALE_READ_GOLDEN,
        run_happy=_stale_read_happy,
        run_dst=_stale_read_dst,
        build_fault_schedule=_stale_read_faults,
    ),
)
