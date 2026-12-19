#!/usr/bin/env python3
"""The release gate, and the record of what happened after shipping.

    python3 .harness/bin/release.py check --runtime claude
    python3 .harness/bin/release.py record --outcome SHIPPED --change "#42 severity filter"
    python3 .harness/bin/release.py record --outcome SHIPPED --change "a1b2c3d severity filter" --commit
    python3 .harness/bin/release.py record --outcome INCIDENT --change "#42" \\
        --note "filtered list showed other tenants" --missed SECURITY

`check` runs before the change is merged or deployed. It adds to the Final
Pre-PR Gate what only matters when shipping: a change that moves data, schema
or infrastructure has a written rollout (order, how to verify it, how to undo
it), and a change users will notice is in the changelog when the project keeps
one. It decides nothing about the code; the review did that. Its `next:` line
says how the change leaves: through a pull request, or, in a repository with no
remote, by a commit and a local merge.

`record` appends one line to docs/releases.md. A rollback or an incident is the
evidence that something got past the review: `--missed` names the risk nobody
declared, so the record says where the harness has to get better. A change
recorded as SHIPPED while the release check still carried conditions says so in
its line: what a person was left to decide is part of what happened. `--commit`
commits the record by itself, for a project where no pull request will carry it.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import route  # noqa: E402
import spec  # noqa: E402

OUTCOMES = {
    "SHIPPED": "it is in production and was verified there",
    "ROLLED_BACK": "it was shipped and then undone",
    "INCIDENT": "it caused a problem in production",
}
RELEASES_FILE = "docs/releases.md"
HEADER = (
    "# Releases\n\n"
    "What happened to each change after it shipped. Written by `.harness/bin/release.py record`.\n"
    "A rollback or an incident names the risk the review did not see.\n\n"
    "| Date | Change | Outcome | What happened | Risk nobody declared |\n"
    "|---|---|---|---|---|\n"
)
RESULT_FILE = "release.json"
CHANGELOGS = ("CHANGELOG.md", "CHANGELOG", "CHANGES.md", "HISTORY.md")
USER_VISIBLE = ("BEHAVIORAL", "USER_IMPACT", "COMPATIBILITY")
MIN_ROLLOUT_WORDS = 20


def rollout_problem(root: Path, plan: dict) -> str | None:
    """A change that needs a rollout has one written in its specification."""
    why = route.needs_rollout(plan.get("work_mode", ""), plan.get("risk_triggers") or [])
    if not why:
        return None
    sources = [s for s in plan.get("accepted_behavior_sources") or [] if (root / s).is_file()]
    ask = ("say in what order it is deployed, how it is verified in production and how it is undone, "
           "in a `## Rollout` section of the specification")
    if not sources:
        return f"{why}, and there is no specification to hold its rollout; {ask}, then pass it to `route.py plan --behavior-source`"
    for source in sources:
        text = spec.sections((root / source).read_text(encoding="utf-8", errors="replace")).get("Rollout", "")
        if len(text.split()) >= MIN_ROLLOUT_WORDS:
            return None
    return f"{why}, and {', '.join(sources)} has no `## Rollout` section of at least {MIN_ROLLOUT_WORDS} words; {ask}"


def status(root: Path, runtime: str) -> tuple[str, list[str], list[str]]:
    """Return (status, blockers, conditions) for the release gate."""
    review, blockers, conditions = route.readiness(root, runtime)
    if review == "PRE_PR_BLOCKED":
        return "RELEASE_BLOCKED", ["the Final Pre-PR Gate does not pass: " + blocker for blocker in blockers], conditions
    plan = route.parse((route.state_dir(root, runtime) / "routing-plan.yaml").read_text(encoding="utf-8"))
    blockers, conditions = [], ["from the review: " + condition for condition in conditions]
    problem = rollout_problem(root, plan)
    if problem:
        blockers.append(problem)
    changelog = next((name for name in CHANGELOGS if (root / name).is_file()), None)
    dimensions = {t.get("dimension") for t in plan.get("risk_triggers") or []}
    if changelog and dimensions & set(USER_VISIBLE) and changelog not in route.change_identity(root)[1]:
        conditions.append(f"the project keeps {changelog} and this change is visible to users, but the change does not touch it")
    if blockers:
        return "RELEASE_BLOCKED", blockers, conditions
    return ("RELEASE_READY_WITH_CONDITIONS" if conditions else "RELEASE_READY"), [], conditions


def checked(root: Path, runtime: str, identity: str | None) -> bool:
    """`check` last ran on this version of the change and did not block it."""
    try:
        last = json.loads((route.state_dir(root, runtime) / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return bool(identity) and isinstance(last, dict) and last.get("change_identity") == identity and last.get("status") != "RELEASE_BLOCKED"


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    result, blockers, conditions = status(root, args.runtime)
    try:  # what the merge guard reads when the change is merged from another branch
        folder = route.state_dir(root, args.runtime)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / RESULT_FILE).write_text(json.dumps(
            {"change_identity": route.change_identity(root)[0]["value"], "status": result, "conditions": conditions}) + "\n",
            encoding="utf-8")
    except OSError:
        pass
    print(result)
    for blocker in blockers:
        print(f"  blocker: {blocker}")
    for condition in conditions:
        print(f"  condition: {condition}")
    if result != "RELEASE_BLOCKED":
        record = "`python3 .harness/bin/release.py record --outcome <SHIPPED|ROLLED_BACK|INCIDENT> --change \"<reference>\""
        if (route.git(root, "remote") or "").strip() or route.git(root, "rev-parse", "HEAD") is None:
            print(f"  next: put the conditions in the pull request; after it ships, verify it as the rollout says and run {record}`")
        else:
            waiting = uncommitted(root)
            main = next((name for name in ("main", "master") if route.git(root, "rev-parse", "--verify", "-q", name) is not None), "the main branch")
            print("  next: this repository has no remote, so no pull request will carry the change. "
                  + (f"Commit it ({waiting} file(s) are not committed), with " if waiting else "Its commit message carries ")
                  + "what the change does, the conditions above and the `pillar:` lines of `route.py ready`"
                  + (", unchanged" if waiting else "; amend it if it does not") + f". Merge it into {main} only when the user asks. "
                  f"Then verify it as the rollout says and run {record} --commit`, which commits the record too")
    return 1 if result == "RELEASE_BLOCKED" else 0


def uncommitted(root: Path) -> int:
    """How many files of the change are not committed yet; the harness's own state does not count."""
    lines = (route.git(root, "status", "--porcelain", "--untracked-files=all") or "").splitlines()
    return sum(1 for line in lines if not route.is_harness_path(line[3:].split(" -> ")[-1].strip().strip('"')))


def left_open(root: Path) -> list[str]:
    """The conditions the last release check carried, once: they belong to the change that is being recorded as shipped."""
    found = []
    for path in sorted((root / ".harness/runtime").glob(f"*/{RESULT_FILE}")):
        try:
            last = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(last, dict) or last.get("recorded") or last.get("status") == "RELEASE_BLOCKED":
            continue
        found += [str(condition) for condition in last.get("conditions") or []]
        try:
            path.write_text(json.dumps({**last, "recorded": True}) + "\n", encoding="utf-8")
        except OSError:
            pass
    return list(dict.fromkeys(found))


def cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "/").strip()


def cmd_record(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    outcome = args.outcome.upper()
    if outcome not in OUTCOMES:
        raise route.RouteError(f"unknown outcome {args.outcome!r}. Known: {', '.join(OUTCOMES)}")
    note = cell(args.note or "")
    if outcome != "SHIPPED" and not note:
        raise route.RouteError(f"{outcome} needs --note: what happened, in one sentence")
    missed = []
    for raw in args.missed or []:
        dimension = raw.strip().upper()
        if dimension not in route.TRIGGERS:
            raise route.RouteError(f"unknown risk {raw!r}. Known: {', '.join(route.TRIGGERS)}")
        missed.append(dimension)
    if missed and outcome == "SHIPPED":
        raise route.RouteError("--missed is for a rollback or an incident")
    path = root / RELEASES_FILE
    text = path.read_text(encoding="utf-8") if path.is_file() else HEADER
    if not text.endswith("\n"):
        text += "\n"
    happened = note or "verified in production"
    conditions = left_open(root) if outcome == "SHIPPED" else []
    if conditions:
        happened += f"; shipped with {len(conditions)} condition(s) left to a person: " + cell(" / ".join(conditions))
    text += f"| {date.today().isoformat()} | {cell(args.change)} | {outcome} | {happened} | {', '.join(missed)} |\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"recorded in {RELEASES_FILE}: {outcome}, {cell(args.change)}")
    for condition in conditions:
        print(f"  left open: {condition}")
    if args.commit:
        done = route.git(root, "add", "--", RELEASES_FILE) is not None and \
            route.git(root, "commit", "-q", "-m", f"Record release outcome: {outcome}, {cell(args.change)}", "--", RELEASES_FILE) is not None
        print(f"  committed {RELEASES_FILE}" if done else f"  {RELEASES_FILE} could not be committed; commit it yourself")
    elif route.git(root, "rev-parse", "HEAD") is not None:
        print(f"  next: commit {RELEASES_FILE}, in the pull request that follows or by itself with `--commit`; until then the record is not in the project's history")
    if outcome != "SHIPPED":
        print("  next: reproduce it with a failing test, then fix it as REMEDIATION work with the harness-start skill"
              + ("" if missed else "; if a risk trigger should have been declared for the original change, record it with --missed"))
        if missed:
            print("  next: so the next change to that code is reviewed for it, run `python3 .harness/bin/learn.py propose`")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release.py", description="Release gate and release record.")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Before merging or deploying: is the change ready to ship?")
    check.add_argument("--runtime", required=True, choices=route.RUNTIMES)
    check.add_argument("--project", default=".")
    check.set_defaults(func=cmd_check)
    record = sub.add_parser("record", help="After shipping: write down what happened")
    record.add_argument("--outcome", required=True, help=" | ".join(OUTCOMES))
    record.add_argument("--change", required=True, help="pull request, version or short name of what shipped")
    record.add_argument("--note", help="what happened; required unless the outcome is SHIPPED")
    record.add_argument("--missed", action="append", help="repeatable: the risk trigger nobody declared for this change")
    record.add_argument("--commit", action="store_true", help="commit docs/releases.md by itself, for a project where no pull request will carry it")
    record.add_argument("--project", default=".")
    record.set_defaults(func=cmd_record)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except route.RouteError as error:
        print(f"release.py: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
