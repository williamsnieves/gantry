#!/usr/bin/env python3
"""What this project decided, kept where a later change can find it.

    python3 .harness/bin/decide.py propose [docs/specs/<name>.md ...]
    python3 .harness/bin/decide.py add --kind decision --path shared/src/format.ts \\
        --what "Amounts are formatted from a table. Rejected: Intl.NumberFormat, its output varies with the runtime" \\
        --from "docs/specs/group-currency.md#Design" --expires "until shared/src/format.ts changes"
    python3 .harness/bin/decide.py about apps/api/src/groups/
    python3 .harness/bin/decide.py check
    python3 .harness/bin/decide.py add --replaces D-3 --expires "until 2027-06-01"
    python3 .harness/bin/decide.py remove D-3

An entry is one row of docs/decisions.md: a `decision` (what was chosen and
what was rejected), a `risk` a person accepted, or something `left-out` of a
change on purpose. It names the paths it applies to, where it comes from, the
commit it was recorded at and when it stops holding.

`propose` reads the specification of the change that was reviewed last, when a
person approved it, and the risks a person accepted at that review; name other
approved specifications to read those. It proposes; a person decides what is worth keeping,
where it applies and when it expires, and adds the row. `route.py plan` gives a
change only the entries whose paths it touches, and the gates read them.
Nothing else is loaded into anyone's context.

An entry expires by itself: its paths are gone, its commit is not in the
history, the section it was taken from was edited, or its condition is met
(`until 2027-06-01`, `until <path> changes`). Any other condition is a sentence
the gates read. An expired entry is still given to a change that touches it,
marked, so nobody follows it by habit.

Standard library only.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec  # noqa: E402

DECISIONS_FILE = "docs/decisions.md"
KINDS = {
    "decision": "what was chosen, and what was rejected",
    "risk": "a risk a person accepted",
    "left-out": "what a change left out on purpose",
}
HEADER = (
    "# Decisions\n\n"
    "What this project decided, the risks a person accepted and what was left out on purpose. When a change touches the\n"
    "paths of an entry, `.harness/bin/route.py plan` gives it to the gates. Added with `.harness/bin/decide.py add`;\n"
    "`decide.py check` says which entries stopped holding. A path ending in `/` is a folder; `*` matches within a name.\n"
    "Before building, ask for what applies with `.harness/bin/decide.py about <path>` instead of reading the whole table.\n\n"
    "| Id | Kind | Applies to | What | From | Commit | Expires when |\n"
    "|---|---|---|---|---|---|---|\n"
)
GIVEN = 8      # entries given to the gates of one change
MANY = 40
UNTIL_DATE = re.compile(r"until (\d{4}-\d{2}-\d{2})\.?", re.I)
UNTIL_CHANGE = re.compile(r"until `?([^\s`]+)`? changes\.?", re.I)
SOURCE = re.compile(r"(?P<file>[^#@\s]+)#(?P<section>[^@]+?)(?:@(?P<digest>[0-9a-f]{8}))?")
SECTIONS = (("Design", "decision"), ("Out of scope", "left-out"), ("Accepted risks", "risk"))


class DecideError(Exception):
    pass


def git(root: Path, *arguments: str) -> str | None:
    try:
        done = subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "/").strip()


def matches(pattern: str, path: str) -> bool:
    return path.startswith(pattern) if pattern.endswith("/") else path == pattern or fnmatch.fnmatchcase(path, pattern)


def section_digest(text: str, section: str) -> str | None:
    body = spec.sections(text).get(section)
    if body is None:
        return None
    return hashlib.sha256("\n".join(line.rstrip() for line in body.splitlines()).encode()).hexdigest()[:8]


def rows(root: Path) -> tuple[list[dict], list[str]]:
    """(entries, rows that carry an id and are not an entry). Any other line of the file is ignored."""
    try:
        text = (root / DECISIONS_FILE).read_text(encoding="utf-8")
    except OSError:
        return [], []
    entries, malformed = [], []
    for line in text.splitlines():
        cells = [item.strip() for item in line.strip().strip("|").split("|")]
        if not re.fullmatch(r"D-\d+", cells[0]):
            continue
        paths = [p.strip().strip("`").lstrip("./") for p in cells[2].split(",") if p.strip().strip("`")] if len(cells) > 2 else []
        if len(cells) < 7 or cells[1] not in KINDS or not paths or not cells[3] or not cells[5] or not cells[6]:
            malformed.append(cells[0])
            continue
        entries.append({"id": cells[0], "kind": cells[1], "paths": paths, "what": cells[3], "source": cells[4].replace("`", ""),
                        "commit": cells[5].strip("`"), "expires": cells[6]})
    return entries, malformed


def entries(root: Path) -> list[dict]:
    return rows(root)[0]


def expired(root: Path, entry: dict, tracked: list[str] | None = None) -> str:
    """Why the entry no longer holds as it was recorded, or an empty string. Only what a program can tell."""
    tracked = (git(root, "ls-files") or "").splitlines() if tracked is None else tracked
    if tracked:
        gone = [pattern for pattern in entry["paths"] if not any(matches(pattern, file) for file in tracked)]
        if len(gone) == len(entry["paths"]):
            return "no file of the project matches its paths any more"
    if git(root, "rev-parse", "--git-dir") is not None and git(root, "merge-base", "--is-ancestor", entry["commit"], "HEAD") is None:
        return f"commit {entry['commit']} is not in the history of this branch"
    source = SOURCE.fullmatch(entry["source"])
    if source and source["digest"]:
        try:
            now = section_digest((root / source["file"]).read_text(encoding="utf-8", errors="replace"), source["section"])
        except OSError:
            return f"{source['file']}, where it was taken from, does not exist any more"
        if now is None:
            return f"{source['file']} has no `## {source['section']}` any more"
        if now != source["digest"]:
            return f"`## {source['section']}` of {source['file']} was edited after it was recorded"
    until = UNTIL_DATE.fullmatch(entry["expires"])
    if until and date.today().isoformat() > until[1]:
        return f"it held until {until[1]}"
    until = UNTIL_CHANGE.fullmatch(entry["expires"])
    if until:
        since = (git(root, "log", "--format=%h", f"{entry['commit']}..HEAD", "--", until[1]) or "").split()
        if since:
            return f"it held until {until[1]} changed, and commit {since[-1]} changed it"
        if (git(root, "status", "--porcelain", "--", until[1]) or "").strip():
            return f"it held until {until[1]} changed, and this change edits it"
    return ""


def checkable(condition: str) -> bool:
    return bool(UNTIL_DATE.fullmatch(condition) or UNTIL_CHANGE.fullmatch(condition))


def for_change(root: Path, paths: list[str]) -> tuple[list[dict], int]:
    """(the entries a change to these files is given, how many more apply and were not given).

    Those that touch more of the change come first, then the newest. An expired one is given too, saying why."""
    found = []
    tracked = (git(root, "ls-files") or "").splitlines()
    for entry in entries(root):
        hits = [p for p in paths if p != DECISIONS_FILE and any(matches(pattern, p) for pattern in entry["paths"])]
        if hits:
            found.append((len(hits), int(entry["id"][2:]), entry))
    found.sort(key=lambda item: (-item[0], -item[1]))
    given = [{"id": e["id"], "kind": e["kind"], "what": e["what"], "source": e["source"], "expires": e["expires"],
              "expired": expired(root, e, tracked)} for _, _, e in found[:GIVEN]]
    return given, max(0, len(found) - GIVEN)


def describe(entry: dict) -> str:
    """One entry as a gate or a builder reads it."""
    state = f" EXPIRED ({entry['expired']})" if entry.get("expired") else ""
    return (f"{entry['id']} [{entry['kind']}]{state}: {entry['what']}"
            + (f" (from {entry['source']})" if entry["source"] else "") + f" Expires: {entry['expires']}")


def problems(root: Path) -> list[str]:
    found, malformed = rows(root)
    out = [f"{name}: the row is not an entry (kind, paths, what, commit and expiry are needed); it is given to nobody" for name in malformed]
    tracked = (git(root, "ls-files") or "").splitlines()
    seen: dict[tuple[str, str], str] = {}
    for entry in found:
        why = expired(root, entry, tracked)
        if why:
            out.append(f"{entry['id']} expired: {why}. Read it again: `decide.py add --replaces {entry['id']}` records it as it "
                       f"is now, `decide.py remove {entry['id']}` drops it")
        key = (entry["kind"], re.sub(r"\W+", " ", entry["what"]).strip().lower())
        if key in seen:
            out.append(f"{entry['id']} says the same as {seen[key]}; remove one")
        seen.setdefault(key, entry["id"])
    return out


# --------------------------------------------------------------------------- proposals


def items(body: str, section: str) -> list[str]:
    """The separate things a section says: its bullets, or its paragraphs."""
    if section == "Accepted risks":
        return spec.accepted_risks("## Accepted risks\n" + body)
    bullets = [" ".join(item.split()) for item in re.split(r"^\s*[-*]\s+", body, flags=re.M)][1:]
    found = bullets or [" ".join(part.split()) for part in re.split(r"\n\s*\n", body)]
    return [item for item in found if item and not spec.NOTHING.match(item)]


def cited(root: Path, text: str) -> list[str]:
    tokens = [re.sub(r":\d+(-\d+)?$", "", token) for token in re.findall(r"`([A-Za-z0-9_.@()\[\]/-]+)`", text)]
    return list(dict.fromkeys(token for token in tokens if "/" in token and (root / token).exists()))


def current_change(root: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """(specifications of the change each runtime reviewed last, (gate, risk) a person accepted at that review)."""
    import route
    sources, risks = [], []
    runtime = root / ".harness/runtime"
    for folder in sorted(item for item in (runtime.iterdir() if runtime.is_dir() else []) if item.is_dir()):
        try:
            plan = route.parse((folder / "routing-plan.yaml").read_text(encoding="utf-8"))
        except (OSError, route.RouteError):
            continue
        sources += [str(source) for source in plan.get("accepted_behavior_sources") or []]
        try:
            accepted = route.load_state(root, folder.name).get("accepted_risks", [])
        except route.RouteError:
            accepted = []
        risks += [(str(a.get("agent") or "a gate"), str(a["risk"])) for a in accepted if a.get("risk")]
    return list(dict.fromkeys(sources)), list(dict.fromkeys(risks))


def proposals(root: Path, named: list[str]) -> list[dict]:
    """Candidates from the specifications named, or from the change that was reviewed last. Only what a person approved or accepted."""
    import route
    sources, risks = (named, []) if named else current_change(root)
    known = {re.sub(r"\W+", " ", entry["what"]).strip().lower() for entry in entries(root)}
    fresh = lambda what: re.sub(r"\W+", " ", cell(what)).strip().lower() not in known
    out = []
    for source in sources:
        source = Path(source).as_posix().lstrip("./")
        if not (root / source).is_file():
            raise DecideError(f"{source} does not exist")
        if not route.approved(root, source):
            if named:
                raise DecideError(f"no approval of {source} as it is now is recorded here, so nothing is proposed from it. "
                                  "If a person approved it elsewhere, they add what it decides with `decide.py add`")
            continue
        text = (root / source).read_text(encoding="utf-8", errors="replace")
        for section, kind in SECTIONS:
            for item in items(spec.sections(text).get(section, ""), section):
                if fresh(item):
                    out.append({"kind": kind, "what": cell(item), "source": f"{source}#{section}", "cited": cited(root, item)})
    for agent, risk in risks:
        if fresh(risk):
            out.append({"kind": "risk", "what": cell(risk), "source": f"accepted at a review, reported by {agent}", "cited": cited(root, risk)})
    return out


def revisited(root: Path, named: list[str]) -> list[tuple[dict, str]]:
    """(entry, specification) for every entry that an approved specification of those changes names by its id."""
    import route
    known = {entry["id"]: entry for entry in entries(root)}
    out = []
    for source in named or current_change(root)[0]:
        source = Path(source).as_posix().lstrip("./")
        if (root / source).is_file() and route.approved(root, source):
            text = (root / source).read_text(encoding="utf-8", errors="replace")
            out += [(known[name], source) for name in dict.fromkeys(re.findall(r"\bD-\d+\b", text)) if name in known]
    return out


# --------------------------------------------------------------------------- commands


def cmd_propose(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    found = proposals(root, args.spec)
    for entry, source in revisited(root, args.spec):
        print(f"DECIDE: {source} names {entry['id']} [{entry['kind']}]: {entry['what']}\n"
              f"  If the change replaced it or made it untrue, the table still says the old thing. A person says which: "
              f"`decide.py add --replaces {entry['id']} --what \"<what holds now>\" --from \"{source}#<Section>\"`, "
              f"or `decide.py remove {entry['id']}`. If it only builds on it, nothing is owed.")
    if not found:
        print("DECIDE: NOTHING TO PROPOSE (" + ("what those specifications decide is recorded already" if args.spec else
              "the change reviewed last has no approved specification and no accepted risk that is not recorded already; "
              "for an earlier one, `decide.py propose docs/specs/<name>.md`") + ")")
        return 0
    print(f"DECIDE: {len(found)} CANDIDATE(S), from what a person approved or accepted. Most are not worth keeping: a person "
          "picks the ones a later change must not undo by accident, says where each applies and when it stops holding.")
    for number, item in enumerate(found, 1):
        print(f"  {number}. [{item['kind']}] {item['what']}")
        print(f"     from {item['source']}" + (f"; names {', '.join(item['cited'])}" if item["cited"] else ""))
        what = item["what"].replace('"', '\\"')
        print(f"     python3 .harness/bin/decide.py add --kind {item['kind']} --path <folder or file it applies to> "
              f"--what \"{what}\" --from \"{item['source']}\" --expires \"<until YYYY-MM-DD | until <path> changes | a sentence>\"")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    found = entries(root)
    old = None
    if args.replaces:
        old = next((entry for entry in found if entry["id"] == args.replaces.strip().upper()), None)
        if old is None:
            raise DecideError(f"no entry {args.replaces} in {DECISIONS_FILE}")
    kind = (args.kind or (old or {}).get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise DecideError(f"--kind is one of: {', '.join(KINDS)}")
    paths = [p.strip().lstrip("./") for p in args.path or [] if p.strip()] or (old or {}).get("paths") or []
    if not paths:
        raise DecideError("--path is required: the folder or file the entry applies to")
    tracked = (git(root, "ls-files") or "").splitlines()
    for pattern in paths:
        if pattern in ("*", "**", "/") or re.fullmatch(r"[*/.]*", pattern):
            raise DecideError(f"--path {pattern!r} matches everything; what holds for every change is a convention, write it in docs/conventions.md")
        if not any(matches(pattern, file) for file in tracked) and not (root / pattern).exists():
            raise DecideError(f"--path {pattern!r} matches no file of the project")
    what = cell(args.what or (old or {}).get("what") or "")
    if len(what.split()) < 4:
        raise DecideError("--what needs a sentence: what was decided and what was rejected, or what is left out and what can happen")
    expires = cell(args.expires or (old or {}).get("expires") or "")
    if not checkable(expires) and len(expires.split()) < 4:
        raise DecideError("--expires says when the entry stops holding: `until YYYY-MM-DD`, `until <path> changes`, "
                          "or a sentence a reviewer can judge")
    change = UNTIL_CHANGE.fullmatch(expires)
    if change and not (root / change[1]).exists():
        raise DecideError(f"--expires names {change[1]}, which does not exist")
    source = cell(args.source or re.sub(r"@[0-9a-f]{8}$", "", (old or {}).get("source") or ""))
    commit = args.commit
    named = SOURCE.fullmatch(source)
    if named:
        try:
            digest = section_digest((root / named["file"]).read_text(encoding="utf-8", errors="replace"), named["section"])
        except OSError:
            raise DecideError(f"--from names {named['file']}, which does not exist") from None
        if digest is None:
            raise DecideError(f"--from names `## {named['section']}`, which {named['file']} does not have")
        source = f"{named['file']}#{named['section']}@{digest}"
        commit = commit or (git(root, "log", "-1", "--format=%h", "--", named["file"]) or "").strip()
        if (git(root, "status", "--porcelain", "--", named["file"]) or "").strip():
            raise DecideError(f"{named['file']} is not committed as it is now; record what it decides once it is")
    commit = (git(root, "rev-parse", "--short", "--verify", f"{commit or 'HEAD'}^{{commit}}") or "").strip()
    if not commit or git(root, "merge-base", "--is-ancestor", commit, "HEAD") is None:
        raise DecideError("the commit the entry is recorded at has to be in the history of this branch"
                          + (f"; {args.commit} is not" if args.commit else "; this project has no commit yet"))
    number = max([int(name[2:]) for name in [entry["id"] for entry in found] + rows(root)[1]] or [0]) + 1
    path = root / DECISIONS_FILE
    text = path.read_text(encoding="utf-8") if path.is_file() else HEADER
    if old:
        text = "\n".join(line for line in text.splitlines() if not re.match(rf"\|\s*{old['id']}\s*\|", line)) + "\n"
    if not text.endswith("\n"):
        text += "\n"
    text += f"| D-{number} | {kind} | {', '.join(f'`{p}`' for p in paths)} | {what} | {source} | {commit} | {expires} |\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"decided D-{number} ({kind}): a change touching {', '.join(paths)} is given it" + (f"; it replaces {old['id']}" if old else ""))
    if not checkable(expires):
        print("  note: no program can tell when that condition is met; the gates of a change that touches it are asked")
    if len(found) + 1 > MANY:
        print(f"  note: {len(found) + 1} entries; run `decide.py check` and remove the ones nobody needs to be told")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    path = root / DECISIONS_FILE
    wanted = args.id.strip().upper()
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    kept = [line for line in lines if not re.match(rf"\|\s*{re.escape(wanted)}\s*\|", line)]
    if len(kept) == len(lines):
        raise DecideError(f"no entry {wanted} in {DECISIONS_FILE}")
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    print(f"removed {wanted}")
    return 0


def cmd_about(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    tracked = (git(root, "ls-files") or "").splitlines()
    asked = [p.strip().lstrip("./") for p in args.path]
    found = []
    for entry in entries(root):
        if not asked or any(matches(pattern, p) or (p.endswith("/") and pattern.startswith(p)) or matches(p, pattern.rstrip("/"))
                            for pattern in entry["paths"] for p in asked):
            found.append({**entry, "expired": expired(root, entry, tracked)})
    if not found:
        print(f"DECIDE: NOTHING RECORDED about {', '.join(asked)}" if asked else f"DECIDE: NO ENTRIES ({DECISIONS_FILE} is empty or missing)")
        return 0
    print(f"DECIDE: {len(found)} ENTR{'Y' if len(found) == 1 else 'IES'}" + (f" about {', '.join(asked)}" if asked else ""))
    for entry in found:
        print(f"  {describe(entry)}\n    applies to {', '.join(entry['paths'])}; recorded at {entry['commit']}")
    print("  A decision stands until a person changes it: build on it, or tell the user which one the request goes against. "
          "Do not follow an EXPIRED one without checking it against the code.")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    found = problems(root)
    count = len(entries(root))
    if found:
        print("DECIDE: FAIL")
        for problem in found:
            print(f"  {problem}")
        return 1
    print(f"DECIDE: PASS ({count} entr{'y' if count == 1 else 'ies'})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="decide.py", description="What this project decided, given to the changes that touch it.")
    sub = parser.add_subparsers(dest="command", required=True)
    propose = sub.add_parser("propose", help="Candidates from approved specifications and accepted risks")
    propose.add_argument("spec", nargs="*", help="specifications to read; by default those of the change reviewed last")
    propose.add_argument("--project", default=".")
    propose.set_defaults(func=cmd_propose)
    check = sub.add_parser("check", help="Entries that stopped holding, repeat another or are malformed")
    check.add_argument("--project", default=".")
    check.set_defaults(func=cmd_check)
    add = sub.add_parser("add", help="Add an entry; a person decides this")
    add.add_argument("--kind", help=", ".join(KINDS))
    add.add_argument("--path", action="append", help="repeatable: folder (ending in /), file or pattern it applies to")
    add.add_argument("--what", help="one sentence: what was decided and rejected, or what is left out and what can happen")
    add.add_argument("--from", dest="source", help="where it comes from: `docs/specs/<name>.md#<Section>`, or a few words")
    add.add_argument("--commit", help="the commit it is recorded at; by default the last one that changed the specification, or HEAD")
    add.add_argument("--expires", help="`until YYYY-MM-DD`, `until <path> changes`, or a sentence a reviewer can judge")
    add.add_argument("--replaces", help="an entry this one takes the place of; what is not given is kept from it")
    add.add_argument("--project", default=".")
    add.set_defaults(func=cmd_add)
    remove = sub.add_parser("remove", help="Delete an entry nobody needs to be told any more")
    remove.add_argument("id")
    remove.add_argument("--project", default=".")
    remove.set_defaults(func=cmd_remove)
    about = sub.add_parser("about", help="Before building: the entries that apply to these paths, or all of them")
    about.add_argument("path", nargs="*")
    about.add_argument("--project", default=".")
    about.set_defaults(func=cmd_about)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DecideError as error:
        print(f"decide.py: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
