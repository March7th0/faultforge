"""CLI entry point for FaultForge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from faultforge.report import write_html_report
from faultforge.tasks import ALL_TASKS, TASKS_BY_ID, verify_task_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="faultforge",
        description="Zero-Docker deterministic distributed-systems simulation & verification.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-tasks", help="List all 12 canonical distributed-systems tasks")

    p_chk = sub.add_parser("verify", help="Verify buggy or golden implementation for one task")
    p_chk.add_argument("task_id", choices=sorted(TASKS_BY_ID.keys()))
    p_chk.add_argument("--mode", choices=("buggy", "golden"), default="buggy")

    p_rep = sub.add_parser("report", help="Render bilingual HTML report from results.json")
    p_rep.add_argument("results", type=Path)
    p_rep.add_argument("-o", "--output", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.cmd == "list-tasks":
        for t in ALL_TASKS:
            print(f"{t.category:5s}  {t.task_id:36s}  {t.title_en}")
        return 0
    if args.cmd == "verify":
        task = TASKS_BY_ID[args.task_id]
        code = task.buggy_code if args.mode == "buggy" else task.golden_code
        res = verify_task_code(task, code, seeds=tuple(range(1, 31)), shrink=True)
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        return 0 if res.dst_passed else 1
    if args.cmd == "report":
        data = json.loads(args.results.read_text(encoding="utf-8"))
        write_html_report(data, args.output)
        print(f"Wrote report to {args.output}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
