"""Protocol safety & convergence invariant checkers for FaultForge."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "InvariantResult",
    "check_crdt_convergence",
    "check_raft_election_safety",
    "check_raft_log_matching",
    "check_twopc_atomicity",
]


@dataclass(frozen=True)
class InvariantResult:
    ok: bool
    name: str
    detail: str = ""


def check_raft_election_safety(leaders_by_term: Mapping[int, Sequence[str]]) -> InvariantResult:
    """At most one leader may be elected in any given Raft term."""

    for term, leaders in sorted(leaders_by_term.items()):
        uniq = sorted(set(leaders))
        if len(uniq) > 1:
            return InvariantResult(
                False,
                "raft_election_safety",
                f"term {term} elected multiple leaders: {uniq}",
            )
    return InvariantResult(True, "raft_election_safety")


def check_raft_log_matching(
    committed_logs: Mapping[str, Sequence[tuple[int, Any]]],
) -> InvariantResult:
    """If two logs contain an entry with the same index and term, prefixes must match identically."""

    nodes = sorted(committed_logs.keys())
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            la = list(committed_logs[nodes[i]])
            lb = list(committed_logs[nodes[j]])
            for idx in range(min(len(la), len(lb))):
                if la[idx] != lb[idx]:
                    return InvariantResult(
                        False,
                        "raft_log_matching",
                        f"divergence at index {idx}: {nodes[i]}={la[idx]!r} vs {nodes[j]}={lb[idx]!r}",
                    )
    return InvariantResult(True, "raft_log_matching")


def check_twopc_atomicity(decisions: Mapping[str, str | None]) -> InvariantResult:
    """No two participants in 2PC may reach conflicting decisions (COMMIT vs ABORT)."""

    decided = {n: d for n, d in decisions.items() if d in ("COMMIT", "ABORT")}
    vals = set(decided.values())
    if "COMMIT" in vals and "ABORT" in vals:
        return InvariantResult(
            False,
            "twopc_atomicity",
            f"conflicting participant decisions: {dict(sorted(decided.items()))}",
        )
    return InvariantResult(True, "twopc_atomicity")


def check_crdt_convergence(states: Mapping[str, Any]) -> InvariantResult:
    """After partition heal & gossip, all live replicas must converge to an identical value."""

    items = sorted(states.items())
    if not items:
        return InvariantResult(True, "crdt_convergence")
    ref_node, ref_val = items[0]
    for node, val in items[1:]:
        if val != ref_val:
            return InvariantResult(
                False,
                "crdt_convergence",
                f"replica divergence: {ref_node}={ref_val!r} vs {node}={val!r}",
            )
    return InvariantResult(True, "crdt_convergence")
