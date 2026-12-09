"""Command line entry points.

    python -m app.cli seed --shipments 900 --seed 42
    python -m app.cli eval --sample 60
    python -m app.cli reset

Seeding is deterministic: the same seed rebuilds the same network, faults and
golden labels, which is what makes the evaluation reproducible.
"""

from __future__ import annotations

import argparse
import json
import time

from .agents import _tenant_context, run_pipeline
from .db import db, init_db, reset_db
from .llm import LLMClient
from .rules import detect_all, detection_report, load_bundles
from .simulator import seed as seed_simulator


def cmd_seed(args: argparse.Namespace) -> None:
    init_db()
    started = time.perf_counter()
    with db() as conn:
        if args.reset:
            reset_db()
        info = seed_simulator(conn, shipments=args.shipments, seed_value=args.seed)
        created = detect_all(conn, load_bundles(conn))
        print(f"generated {info['shipments']} shipments, {info['serials']} serials, "
              f"{info['faults']} labelled faults in {time.perf_counter() - started:.1f}s")
        print(f"detection produced {len(created)} exceptions")
        if args.investigate:
            exceptions = conn.execute(
                "SELECT e.id, s.dest_tenant_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
                " WHERE e.status = 'open' LIMIT ?",
                (args.investigate,),
            ).fetchall()
            for exception_id, dest in exceptions:
                ctx = _tenant_context(conn, dest, "compliance_analyst")
                try:
                    run_pipeline(conn, exception_id, ctx, llm=LLMClient(conn=conn), actor="seed")
                except Exception as exc:  # noqa: BLE001
                    print(f"  pipeline failed for {exception_id}: {exc}")
            print(f"investigated {len(exceptions)} exceptions")
        report = detection_report(conn)
        print(f"detection recall {report['recall']:.1%} precision {report['precision']:.1%}")


def cmd_eval(args: argparse.Namespace) -> None:
    from .evalharness import REPORT_PATH, run_evaluation

    report = run_evaluation(sample_size=args.sample, groq_limit=args.groq_limit)
    print(json.dumps({key: report[key] for key in ("detection", "thresholds", "tenant_leak")}, indent=2))
    print(f"\nconfig C: {report['configs']['C']}")
    print(f"\nconfig D: {report['configs']['D']}")
    print(f"\nreport written to {REPORT_PATH}")


def cmd_reset(args: argparse.Namespace) -> None:
    init_db()
    with db() as conn:
        reset_db()
    print("database reset")


def main() -> None:
    parser = argparse.ArgumentParser(prog="sentinel")
    sub = parser.add_subparsers(dest="command", required=True)

    seed_parser = sub.add_parser("seed", help="generate the synthetic network and run detection")
    seed_parser.add_argument("--shipments", type=int, default=900)
    seed_parser.add_argument("--seed", type=int, default=42)
    seed_parser.add_argument("--investigate", type=int, default=0)
    seed_parser.add_argument("--reset", action="store_true")
    seed_parser.set_defaults(func=cmd_seed)

    eval_parser = sub.add_parser("eval", help="run the A/B/C/D evaluation")
    eval_parser.add_argument("--sample", type=int, default=60)
    eval_parser.add_argument("--groq-limit", type=int, default=20,
                             help="max Groq-investigated cases when a hosted backend is configured")
    eval_parser.set_defaults(func=cmd_eval)

    reset_parser = sub.add_parser("reset", help="delete all rows")
    reset_parser.set_defaults(func=cmd_reset)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
