"""CLI wrapper to run the FaultForge 324-trial deterministic simulation benchmark."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from faultforge.benchmark import run_benchmark  # noqa: E402
from faultforge.report import write_html_report  # noqa: E402
from faultforge.tasks import ALL_TASKS  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", type=Path, default=REPO_ROOT / "benchmark" / "results")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--limit-tasks", type=int, default=None)
    parser.add_argument("--only-config", default=None)
    parser.add_argument("--llm-concurrency", type=int, default=6)
    parser.add_argument("--worker-concurrency", type=int, default=4)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--llm-timeout", type=int, default=180)
    args = parser.parse_args()

    from faultforge.benchmark import CONFIGS

    configs = tuple(c for c in CONFIGS if args.only_config is None or c.name == args.only_config)
    tasks = ALL_TASKS[: args.limit_tasks] if args.limit_tasks else ALL_TASKS

    bundle = run_benchmark(
        args.results_dir,
        configs=configs,
        tasks=tasks,
        repeats=args.repeats,
        llm_concurrency=args.llm_concurrency,
        worker_concurrency=args.worker_concurrency,
        resume=not args.no_resume,
        llm_timeout_s=args.llm_timeout,
    )
    report_path = args.results_dir / "report.html"
    write_html_report(bundle, report_path)
    print(
        f"[faultforge] DONE completed={bundle['completed_trials']}/{bundle['expected_trials']} "
        f"errors={bundle['error_count']} report={report_path}",
        flush=True,
    )
    return 0 if bundle["completed_trials"] == bundle["expected_trials"] and bundle["error_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
