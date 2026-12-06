"""Command line for the conformance kit: validate, check-export, measure, diff, compat, props."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from cw1kit import compat, contract, diff, handover, invariants, measure, synth
from cw1kit import report as export_report
from cw1kit.model import load_events, load_jobs, parse_utc


def _validate(args: argparse.Namespace) -> int:
    findings = contract.validate_events(Path(args.events), Path(args.schema))
    for item in findings:
        print(f"{item.severity}: line {item.line}: {item.rule}: {item.message}")
    errors = sum(1 for item in findings if item.severity == "error")
    print(f"{len(findings)} findings, {errors} errors")
    return 1 if errors else 0


def _check_export(args: argparse.Namespace) -> int:
    schema = Path(args.schema) if args.schema else None
    result = export_report.check_export(Path(args.export), schema)
    if args.report:
        Path(args.report).write_text(export_report.render_markdown(result), encoding="utf-8")
    print(export_report.render_text(result))
    if args.report:
        print(f"report written to {args.report}")
    return 0 if result.passed else 1


def _measure(args: argparse.Namespace) -> int:
    jobs, events = load_jobs(Path(args.jobs)), load_events(Path(args.events))
    steps = measure.classify_steps(jobs, events, args.week)
    measure.write_steps_csv(steps, Path(args.out_steps))
    measure.write_scopes_csv(measure.compute_scopes(steps, args.week), Path(args.out_scopes))
    check = measure.check_register(jobs, events)
    for label, keys in (
        ("events for jobs outside the register", check.unregistered_jobs),
        ("product class differs from the register", check.class_mismatches),
        ("company code differs from the register", check.company_mismatches),
    ):
        if keys:
            print(f"warning: {label}: {', '.join(keys)}")
    return 0


def _diff(args: argparse.Namespace) -> int:
    jobs, events = load_jobs(Path(args.jobs)), load_events(Path(args.events))
    steps = measure.classify_steps(jobs, events, args.week)
    report = diff.compare_steps(Path(args.native_steps), [s for s in steps if s.in_target_week])
    verdict = diff.parallel_run_verdict(report)
    diff.write_markdown(verdict, Path(args.report))
    print(f"{verdict.status}: report written to {args.report}")
    return 0 if verdict.status == "PASS" else 1


def _compat(args: argparse.Namespace) -> int:
    old = json.loads(Path(args.old).read_text(encoding="utf-8"))
    new = json.loads(Path(args.new).read_text(encoding="utf-8"))
    report = compat.compare_schemas(old, new)
    for change in report.changes:
        print(change)
    print(f"required bump: {compat.required_bump(report)}")
    if args.old_version and args.new_version:
        verdict = compat.check_version(args.old_version, args.new_version, report)
        print(verdict)
        return 0 if verdict.ok else 1
    return 0


def _props(args: argparse.Namespace) -> int:
    failures = 0
    for seed in range(args.seed, args.seed + args.runs):
        jobs, events = synth.histories(seed, args.jobs)
        for name, problems in invariants.run_all(jobs, events, "2026-W49", seed).items():
            for problem in problems:
                failures += 1
                print(f"seed {seed}: {name}: {problem}")
    print(f"{args.runs} histories, {len(invariants.ALL)} invariants, {failures} violations")
    return 1 if failures else 0


def _handover(args: argparse.Namespace) -> int:
    events = load_events(Path(args.events))
    stale = handover.stale_handovers(events)
    for s in stale:
        print(
            f"{s.job_key}: {s.downstream_step} was last done {s.last_done_at:%Y-%m-%d %H:%M}Z, "
            f"before {s.upstream_step} changed at {s.changed_at:%Y-%m-%d %H:%M}Z "
            f"(event {s.change_event_id}); redo it or record which version governs"
        )
    as_of = parse_utc(args.as_of) if args.as_of else None
    gaps = handover.open_handovers(events, as_of, args.max_hours)
    for g in gaps:
        print(
            f"{g.job_key}: order taken {g.order_completed_at:%Y-%m-%d %H:%M}Z, no later step "
            f"started after {g.hours_waiting:g} hours; hand it to operations or record why not"
        )
    print(f"{len(stale)} stale handovers, {len(gaps)} open handovers")
    return 1 if stale or gaps else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cw1kit", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate", help="validate a JSONL event file against the schema")
    p.add_argument("events")
    p.add_argument("--schema", default="contract/step-event.schema.json")
    p.set_defaults(func=_validate)
    p = sub.add_parser("check-export", help="check a JSONL export and explain every violation")
    p.add_argument("export")
    p.add_argument("--schema", default=None, help="defaults to the bundled contract")
    p.add_argument("--report", default=None, help="write a Markdown report to this path")
    p.set_defaults(func=_check_export)

    p = sub.add_parser("measure", help="classify steps and compute scope numbers")
    p.add_argument("--jobs", required=True)
    p.add_argument("--events", required=True)
    p.add_argument("--week", required=True)
    p.add_argument("--out-steps", default="steps.csv")
    p.add_argument("--out-scopes", default="scopes.csv")
    p.set_defaults(func=_measure)
    p = sub.add_parser("diff", help="compare a native step file with the reference oracle")
    p.add_argument("--jobs", required=True)
    p.add_argument("--events", required=True)
    p.add_argument("--week", required=True)
    p.add_argument("--native-steps", required=True)
    p.add_argument("--report", default="parallel-run.md")
    p.set_defaults(func=_diff)
    p = sub.add_parser("compat", help="classify the changes between two schema versions")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--old-version")
    p.add_argument("--new-version")
    p.set_defaults(func=_compat)
    p = sub.add_parser(
        "handover",
        help="find later steps built on a superseded order or rate, and orders nobody picked up",
    )
    p.add_argument("events")
    p.add_argument("--as-of", default=None, help="UTC time to judge open handovers at")
    p.add_argument("--max-hours", type=float, default=24.0)
    p.set_defaults(func=_handover)
    p = sub.add_parser("props", help="run the metamorphic invariants on synthetic histories")
    p.add_argument("--runs", type=int, default=200)
    p.add_argument("--jobs", type=int, default=12)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(func=_props)
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
