#!/usr/bin/env python3
"""Check a specification written before building.

    python3 .harness/bin/spec.py check docs/specs/<name>.md [--lane SPEC|DESIGN]
    python3 .harness/bin/spec.py approve docs/specs/<name>.md      # a person's decision

A specification is short and has fixed headings. This checks what needs no
judgement: the headings are there, every acceptance criterion has an id, every
criterion is delivered by a slice, and a DESIGN-lane change has its design.
Whether the criteria are the right ones is for the user and the reviewers.

An approval covers what was decided: every section except Problem and Open
questions. Rewording the problem, or closing a question, leaves it standing;
an edit anywhere else voids it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HEADINGS = ("Problem", "Behavior", "Out of scope", "Slices", "Open questions")
MAX_WORDS = 800
# Sections a reviewer of the code does not judge it by; editing them leaves a review of the code standing.
NOT_ASKED_OF_THE_CODE = ("Problem", "Design", "Slices", "Open questions", "Accepted risks")
# Sections that say why the change exists and what is still unknown. A person approves what was decided, which is the rest.
NOT_APPROVED = ("Problem", "Open questions")
APPROVALS_FILE = ".harness/runtime/approvals.json"
CRITERION = re.compile(r"^\s*[-*]\s+\**(AC-\d+)\**\s*[:.]\s*(\S.*)$", re.M)
REFERENCE = re.compile(r"\bAC-\d+\b")
NOTHING = re.compile(r"^(none|n/a|nothing|-)?\.?$", re.I)


def sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    parts = re.split(r"^## +(.+?)\s*$", text, flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        out[name.strip()] = body.strip()
    return out


def decided(text: str) -> str:
    """A digest of what an approval covers: every section but those in NOT_APPROVED, with its heading, in the order written.
    Trailing spaces and blank lines around a section do not count."""
    digest = hashlib.sha256()
    for name, body in sections(text).items():
        if name not in NOT_APPROVED:
            digest.update(name.encode() + b"\0" + "\n".join(line.rstrip() for line in body.splitlines()).encode() + b"\0")
    return digest.hexdigest()


def accepted_risks(text: str) -> list[str]:
    """The entries of `## Accepted risks`, an optional section: what is left out and what can happen because of it."""
    body = sections(text).get("Accepted risks", "")
    items = [" ".join(item.split()) for item in re.split(r"^\s*[-*]\s+", body, flags=re.M)]
    return [item for item in items if item and not NOTHING.match(item)]


def problems(path: Path, lane: str, rollout: bool = False) -> tuple[list[str], list[str]]:
    """Return (problems, notes). Problems fail the check; notes are for the reader."""
    if not path.is_file():
        return [f"{path} does not exist"], []
    text = path.read_text(encoding="utf-8", errors="replace")
    found = sections(text)
    required = HEADINGS + (("Design",) if lane == "DESIGN" else ())
    out = [f"missing section: ## {heading}" for heading in required if heading not in found]
    if rollout and len(found.get("Rollout", "").split()) < 20:
        out.append("missing or too short section: ## Rollout (the order it is deployed in, how it is verified in production "
                   "and how it is undone, in at least 20 words)")
    out += [f"section is empty: ## {heading}" for heading in ("Problem", "Behavior", "Slices") if heading in found and not found[heading]]
    if lane == "DESIGN" and "Design" in found and len(found["Design"].split()) < 20:
        out.append("## Design is too short to judge: say what was chosen, what was rejected and how to undo it")
    words = len(text.split())
    if words > MAX_WORDS:
        out.append(f"{words} words; keep it under {MAX_WORDS}. A longer change is more than one specification")
    criteria = CRITERION.findall(found.get("Behavior", ""))
    ids = [identifier for identifier, _ in criteria]
    if "Behavior" in found and found["Behavior"] and not ids:
        out.append("## Behavior has no acceptance criteria; write each as `- AC-1: <what can be observed>`")
    out += [f"{identifier} appears more than once" for identifier in sorted({i for i in ids if ids.count(i) > 1})]
    sliced = REFERENCE.findall(found.get("Slices", ""))
    out += [f"{identifier} is not delivered by any slice" for identifier in ids if identifier not in sliced]
    out += [f"## Slices refers to {identifier}, which is not a criterion" for identifier in sorted(set(sliced) - set(ids))]
    notes = []
    questions = found.get("Open questions", "")
    if questions and not NOTHING.match(questions):
        count = len(re.findall(r"^\s*[-*\d]", questions, re.M)) or 1
        notes.append(f"{count} open question(s): settle them with the user before building what depends on them")
    risks = accepted_risks(text)
    if risks and lane == "SPEC":
        notes.append(f"{len(risks)} accepted risk(s): show them to the user; the final gate carries a condition until they run "
                     f"`spec.py approve {path} --lane SPEC`")
    return out, notes


def approve(spec: str, lane: str, root: Path) -> int:
    """Record that a person approved the specification as it is now. An edit to what it decides voids the approval."""
    try:
        relative = (root / spec).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        print(f"SPEC: NOT APPROVED\n  {spec} is outside the project")
        return 1
    path = root / relative
    found, _ = problems(path, lane)
    if found:
        print("SPEC: NOT APPROVED\n  it does not pass the check:")
        for line in found:
            print(f"    {line}")
        return 1
    record = root / APPROVALS_FILE
    try:
        approvals = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        approvals = {}
    approvals[relative] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "lane": lane,
                           "decided": decided(path.read_text(encoding="utf-8", errors="replace"))}
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(approvals, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"SPEC: APPROVED ({relative})\n  an edit voids the approval, unless it only touches ## {' or ## '.join(NOT_APPROVED)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spec.py")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Validate a specification")
    check.add_argument("spec")
    check.add_argument("--lane", choices=("SPEC", "DESIGN"), default="SPEC")
    check.add_argument("--rollout", action="store_true", help="the change has to be rolled out: require a ## Rollout section")
    approval = sub.add_parser("approve", help="Record a person's approval of a specification as it is now")
    approval.add_argument("spec")
    approval.add_argument("--lane", choices=("SPEC", "DESIGN"), default="DESIGN")
    approval.add_argument("--project", default=".")
    args = parser.parse_args(argv)
    if args.command == "approve":
        return approve(args.spec, args.lane, Path(args.project))
    found, notes = problems(Path(args.spec), args.lane, args.rollout)
    print("SPEC: FAIL" if found else "SPEC: PASS")
    for line in found:
        print(f"  {line}")
    for line in notes:
        print(f"  note: {line}")
    if not found and args.lane == "DESIGN":
        print(f"  next: show the specification to the user and wait for their approval before building; "
              f"once they approve, run `python3 .harness/bin/spec.py approve {args.spec}`")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
