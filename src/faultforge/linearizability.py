"""Exact Wing-Gong / Porcupine linearizability checker with bitmask memoization."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "HistoryEvent",
    "LinearizabilityResult",
    "check_linearizable",
    "kv_register_step",
    "lock_step",
]


@dataclass(frozen=True)
class HistoryEvent:
    """One client invocation/response interval in a concurrent execution history."""

    op: str
    key: str
    arg: Any
    result: Any
    start_tick: int
    end_tick: int
    client: str = "c0"

    def describe(self) -> str:
        return (
            f"{self.client}:{self.op}({self.key!r}, {self.arg!r})"
            f"->{self.result!r} [{self.start_tick}..{self.end_tick}]"
        )


@dataclass(frozen=True)
class LinearizabilityResult:
    linearizable: bool
    reason: str
    order: tuple[int, ...] = ()
    explored_states: int = 0


def kv_register_step(state: tuple[tuple[str, Any], ...], ev: HistoryEvent) -> tuple[bool, Any]:
    """Sequential specification for a linearizable KV register with get/put/cas."""

    d = dict(state)
    cur = d.get(ev.key)
    if ev.op == "get":
        return (ev.result == cur, state)
    if ev.op == "put":
        if ev.result not in (None, True, ev.arg, "ok"):
            return (False, state)
        d[ev.key] = ev.arg
        return (True, tuple(sorted(d.items())))
    if ev.op == "cas":
        expected, new_val = ev.arg
        if cur == expected:
            if ev.result is True:
                d[ev.key] = new_val
                return (True, tuple(sorted(d.items())))
            return (False, state)
        return (ev.result is False, state)
    if ev.op == "inc":
        base = int(cur) if cur is not None else 0
        nxt = base + int(ev.arg)
        if ev.result not in (nxt, None, "ok", True):
            return (False, state)
        d[ev.key] = nxt
        return (True, tuple(sorted(d.items())))
    return (False, state)


def lock_step(state: str | None, ev: HistoryEvent) -> tuple[bool, Any]:
    """Sequential specification for a mutually-exclusive distributed lease/lock."""

    if ev.op == "acquire":
        holder = ev.arg
        if ev.result is True:
            if state is None or state == holder:
                return (True, holder)
            return (False, state)
        if ev.result is False:
            return (state is not None and state != holder, state)
        return (False, state)
    if ev.op == "release":
        holder = ev.arg
        if state == holder:
            return (ev.result in (True, None), None)
        return (ev.result in (False, None), state)
    return (False, state)


def check_linearizable(
    history: Sequence[HistoryEvent],
    step_fn: Callable[[Any, HistoryEvent], tuple[bool, Any]],
    initial_state: Any = (),
    *,
    max_states: int = 50_000,
) -> LinearizabilityResult:
    """Exact Wing-Gong DFS linearizability check with `(remaining_mask, state)` memoization."""

    n = len(history)
    if n == 0:
        return LinearizabilityResult(True, "empty history")

    events = list(history)
    for ev in events:
        if ev.start_tick < 0 or ev.end_tick < ev.start_tick:
            raise ValueError(f"invalid history interval: {ev.describe()}")
    # Precompute for each event i the bitmask of events that MUST precede i:
    # (1) real-time precedence: end_tick < i.start_tick
    # (2) per-client program order at equal ticks: same client, j < i, end_tick <= i.start_tick
    must_precede = [0] * n
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            if events[j].end_tick < events[i].start_tick or (
                events[j].client == events[i].client
                and j < i
                and events[j].end_tick <= events[i].start_tick
            ):
                must_precede[i] |= 1 << j

    full_mask = (1 << n) - 1
    visited: set[tuple[int, Any]] = set()
    states = 0
    order: list[int] = []

    def dfs(done_mask: int, state: Any) -> bool:
        nonlocal states
        if done_mask == full_mask:
            return True
        key = (done_mask, state)
        if key in visited:
            return False
        visited.add(key)
        states += 1
        if states > max_states:
            return False

        # Candidate minimal events: not done yet AND all strictly-earlier events are done.
        # Among those, pick earliest min end_tick upper bound (real-time order constraint).
        remaining = full_mask ^ done_mask
        min_end = min(
            events[i].end_tick
            for i in range(n)
            if (remaining & (1 << i)) != 0
        )
        for i in range(n):
            bit = 1 << i
            if (remaining & bit) == 0:
                continue
            if (events[i].start_tick > min_end) or ((must_precede[i] & remaining) != 0):
                continue
            ok, next_state = step_fn(state, events[i])
            if not ok:
                continue
            order.append(i)
            if dfs(done_mask | bit, next_state):
                return True
            order.pop()
        return False

    if dfs(0, initial_state):
        return LinearizabilityResult(
            linearizable=True,
            reason="found valid linearization",
            order=tuple(order),
            explored_states=states,
        )

    if states > max_states:
        return LinearizabilityResult(
            linearizable=False,
            reason=f"state budget exhausted ({max_states})",
            explored_states=states,
        )

    summary = "; ".join(ev.describe() for ev in sorted(events, key=lambda e: (e.start_tick, e.end_tick))[:6])
    return LinearizabilityResult(
        linearizable=False,
        reason=f"no valid linearization exists for history: {summary}",
        explored_states=states,
    )
