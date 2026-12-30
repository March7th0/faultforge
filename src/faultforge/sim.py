"""Deterministic discrete-event network simulator for distributed protocols (zero Docker).

Supports:
  - Seeded PRNG message delay, reordering, duplication, and packet drop.
  - Symmetric and asymmetric network partitions (`partition(a, b)` / `heal()`).
  - Node crash and restart (wipes volatile state, preserves durable `wal` dict).
  - Per-node simulated clock skew.
  - Structured `EventTrace` capture for delta-debugging shrinking and SVG timeline rendering.
"""

from __future__ import annotations

import copy
import heapq
import random
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = [
    "FaultEvent",
    "Message",
    "SimNetwork",
    "TraceEvent",
]


@dataclass(frozen=True)
class Message:
    src: str
    dst: str
    kind: str
    payload: dict[str, Any]
    msg_id: int


@dataclass(frozen=True)
class FaultEvent:
    """Declarative fault instruction that can be replayed deterministically and shrunk via ddmin."""

    tick: int
    kind: str  # partition | asymmetric_drop | heal | crash | restart | drop_next | dup_next | clock_skew
    args: tuple[Any, ...] = ()

    def describe(self) -> str:
        return f"t={self.tick} {self.kind}({', '.join(repr(a) for a in self.args)})"

    def to_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "kind": self.kind, "args": list(self.args)}


@dataclass(frozen=True)
class TraceEvent:
    tick: int
    kind: str
    src: str = ""
    dst: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(order=True)
class _ScheduledMsg:
    deliver_tick: int
    seq: int
    msg: Message = field(compare=False)


class SimNetwork:
    """Single-threaded deterministic network & fault injector with trace recording."""

    def __init__(
        self,
        nodes: Iterable[str],
        *,
        seed: int = 0,
        drop_prob: float = 0.0,
        dup_prob: float = 0.0,
        max_delay: int = 3,
    ) -> None:
        self.nodes: list[str] = list(nodes)
        self.rng = random.Random(seed)
        self.tick: int = 0
        self.drop_prob = drop_prob
        self.dup_prob = dup_prob
        self.max_delay = max(1, max_delay)

        self._queue: list[_ScheduledMsg] = []
        self._seq: int = 0
        self._next_msg_id: int = 1
        self.crashed: set[str] = set()
        # Directional blocked links: (src, dst)
        self.blocked_links: set[tuple[str, str]] = set()
        self.clock_skew: dict[str, int] = {n: 0 for n in self.nodes}
        self.durable_wal: dict[str, dict[str, Any]] = {n: {} for n in self.nodes}

        self._drop_next: set[tuple[str, str]] = set()
        self._dup_next: set[tuple[str, str]] = set()
        self.trace: list[TraceEvent] = []
        self.max_trace: int = 400

    def _record(self, kind: str, src: str = "", dst: str = "", detail: str = "") -> None:
        if len(self.trace) < self.max_trace:
            self.trace.append(TraceEvent(self.tick, kind, src, dst, detail))

    def now(self, node: str) -> int:
        return self.tick + self.clock_skew.get(node, 0)

    def set_clock_skew(self, node: str, delta: int) -> None:
        self.clock_skew[node] = int(delta)
        self._record("clock_skew", src=node, detail=f"delta={delta}")

    def partition(self, group_a: Iterable[str], group_b: Iterable[str], *, symmetric: bool = True) -> None:
        ga = list(group_a)
        gb = list(group_b)
        for a in ga:
            for b in gb:
                self.blocked_links.add((a, b))
                if symmetric:
                    self.blocked_links.add((b, a))
        mode = "sym" if symmetric else "asym"
        self._record("partition", src=",".join(ga), dst=",".join(gb), detail=mode)

    def heal(self) -> None:
        self.blocked_links.clear()
        self._record("heal", detail="all links healed")

    def crash(self, node: str) -> None:
        self.crashed.add(node)
        self._record("crash", src=node, detail="node crashed (volatile wiped)")

    def restart(self, node: str) -> None:
        self.crashed.discard(node)
        self._record("restart", src=node, detail="node restarted (WAL retained)")

    def apply_fault(self, fault: FaultEvent) -> None:
        if fault.kind == "partition":
            ga, gb = fault.args[0], fault.args[1]
            sym = bool(fault.args[2]) if len(fault.args) > 2 else True
            self.partition(ga, gb, symmetric=sym)
        elif fault.kind == "asymmetric_drop":
            src, dst = str(fault.args[0]), str(fault.args[1])
            self.blocked_links.add((src, dst))
            self._record("partition", src=src, dst=dst, detail="asym")
        elif fault.kind == "heal":
            self.heal()
        elif fault.kind == "crash":
            self.crash(str(fault.args[0]))
        elif fault.kind == "restart":
            self.restart(str(fault.args[0]))
        elif fault.kind == "drop_next":
            self._drop_next.add((str(fault.args[0]), str(fault.args[1])))
            self._record("drop_next", src=str(fault.args[0]), dst=str(fault.args[1]))
        elif fault.kind == "dup_next":
            self._dup_next.add((str(fault.args[0]), str(fault.args[1])))
            self._record("dup_next", src=str(fault.args[0]), dst=str(fault.args[1]))
        elif fault.kind == "clock_skew":
            self.set_clock_skew(str(fault.args[0]), int(fault.args[1]))
        else:
            raise ValueError(f"unknown fault kind: {fault.kind!r}")

    def send(
        self,
        src: str,
        dst: str,
        kind: str,
        payload: dict[str, Any],
        *,
        delay: int | None = None,
    ) -> None:
        if src in self.crashed or dst in self.crashed:
            self._record("drop", src=src, dst=dst, detail=f"{kind} (crashed)")
            return
        if (src, dst) in self.blocked_links:
            self._record("drop", src=src, dst=dst, detail=f"{kind} (partition)")
            return
        if (src, dst) in self._drop_next:
            self._drop_next.discard((src, dst))
            self._record("drop", src=src, dst=dst, detail=f"{kind} (drop_next)")
            return
        if self.drop_prob > 0.0 and self.rng.random() < self.drop_prob:
            self._record("drop", src=src, dst=dst, detail=f"{kind} (random)")
            return

        mid = self._next_msg_id
        self._next_msg_id += 1
        d = delay if delay is not None else self.rng.randint(1, self.max_delay)
        d = max(1, d)
        msg = Message(src=src, dst=dst, kind=kind, payload=copy.deepcopy(payload), msg_id=mid)
        self._enqueue(self.tick + d, msg)
        self._record("send", src=src, dst=dst, detail=f"{kind}@{self.tick + d}")

        if (src, dst) in self._dup_next or (
            self.dup_prob > 0.0 and self.rng.random() < self.dup_prob
        ):
            self._dup_next.discard((src, dst))
            dup_d = d + self.rng.randint(1, self.max_delay)
            self._enqueue(self.tick + dup_d, copy.deepcopy(msg))
            self._record("dup", src=src, dst=dst, detail=f"{kind}@{self.tick + dup_d}")

    def _enqueue(self, deliver_tick: int, msg: Message) -> None:
        self._seq += 1
        heapq.heappush(self._queue, _ScheduledMsg(deliver_tick, self._seq, msg))

    def pop_due(self) -> list[Message]:
        """Deliver all messages scheduled at or before `self.tick`, respecting live crashes/partitions."""

        delivered: list[Message] = []
        while self._queue and self._queue[0].deliver_tick <= self.tick:
            item = heapq.heappop(self._queue)
            msg = item.msg
            if msg.dst in self.crashed:
                self._record("drop", src=msg.src, dst=msg.dst, detail=f"{msg.kind} (dst crashed)")
                continue
            if (msg.src, msg.dst) in self.blocked_links:
                self._record("drop", src=msg.src, dst=msg.dst, detail=f"{msg.kind} (partition)")
                continue
            self._record("recv", src=msg.src, dst=msg.dst, detail=msg.kind)
            delivered.append(msg)
        return delivered

    def step(self) -> list[Message]:
        self.tick += 1
        return self.pop_due()

    def pending_count(self) -> int:
        return len(self._queue)
