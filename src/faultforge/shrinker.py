"""Delta-debugging (`ddmin`) fault-schedule shrinker for minimal deterministic counterexamples."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from faultforge.sim import FaultEvent

__all__ = ["ddmin_shrink"]


def ddmin_shrink(
    faults: Sequence[FaultEvent],
    is_failing: Callable[[list[FaultEvent]], bool],
    *,
    max_evals: int = 200,
) -> list[FaultEvent]:
    """Shrink `faults` to a 1-minimal failing subsequence using Zeller's ddmin algorithm."""

    current = list(faults)
    if not current or not is_failing(current):
        return current

    evals = 1
    n = 2
    while len(current) >= 2 and evals < max_evals:
        chunk_size = max(1, (len(current) + n - 1) // n)
        reduced = False
        # Try complements (removing one chunk at a time)
        start = 0
        while start < len(current) and evals < max_evals:
            candidate = current[:start] + current[start + chunk_size :]
            start += chunk_size
            if not candidate:
                continue
            evals += 1
            if is_failing(candidate):
                current = candidate
                n = max(n - 1, 2)
                reduced = True
                break
        if not reduced:
            if n >= len(current):
                break
            n = min(n * 2, len(current))
    return current
