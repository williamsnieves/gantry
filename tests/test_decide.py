"""What a project decided, given to the changes that touch it. Run: python3 tests/test_decide.py"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "distribution/core/.harness/bin"
sys.path.insert(0, str(BIN))
import decide  # noqa: E402
import review  # noqa: E402
import route  # noqa: E402

SPEC = """# A group chooses its currency

## Problem

Every amount is shown in euros.

## Behavior

- AC-1: The form that creates a group has a currency select.

## Out of scope

- Currencies without two decimals (yen): cents would mean something else.
- Thousands separators.

## Accepted risks

- A group cannot change its currency: one created by mistake has to be created again.

## Design

**Formatting is a table, not Intl.** `shared/format.ts` takes the currency. Rejected: Intl.NumberFormat, whose output varies.

**One column on the group.** Rejected: a currency on each expense.

## Slices

1. Everything. (AC-1)

## Open questions

None.
"""


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


def run(tool, *args, cwd, expect=0):
    proc = subprocess.run([sys.executable, str(BIN / tool), *args], cwd=cwd, capture_output=True, text=True)
    assert proc.returncode == expect, (args, proc.returncode, proc.stdout, proc.stderr)
    return proc.stdout + proc.stderr


def commit(project, message):
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", message)
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=project, capture_output=True, text=True).stdout.strip()


with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp).resolve()
    for name, text in (("shared/format.ts", "export const a = 1;\n"), ("api/groups.ts", "export const b = 1;\n"),
                       ("web/page.tsx", "export const c = 1;\n"), ("docs/specs/group-currency.md", SPEC),
                       (".gitignore", ".harness/runtime/\n")):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text)
    git(project, "init", "-q", "-b", "main")
    base = commit(project, "base")

    # Nothing recorded, nothing reviewed: nothing to propose, nothing to check.
    assert "NOTHING TO PROPOSE" in run("decide.py", "propose", cwd=project)
    assert "NO ENTRIES" in run("decide.py", "about", cwd=project)
    assert "DECIDE: PASS (0 entries)" in run("decide.py", "check", cwd=project)

    # A specification nobody approved here proposes nothing; an approved one proposes what it decided, left out and accepted.
    out = run("decide.py", "propose", "docs/specs/group-currency.md", cwd=project, expect=2)
    assert "no approval of docs/specs/group-currency.md" in out, out
    run("decide.py", "propose", "docs/specs/missing.md", cwd=project, expect=2)
    run("spec.py", "approve", "docs/specs/group-currency.md", cwd=project)
    out = run("decide.py", "propose", "docs/specs/group-currency.md", cwd=project)
    assert "DECIDE: 5 CANDIDATE(S)" in out, out
    assert "[decision] **Formatting is a table, not Intl.**" in out and "names shared/format.ts" in out, out
    assert "[left-out] Currencies without two decimals (yen)" in out and "[left-out] Thousands separators." in out, out
    assert "[risk] A group cannot change its currency" in out, out
    assert '--from "docs/specs/group-currency.md#Design" --expires' in out, out
    assert not (project / "docs/decisions.md").exists()  # it proposes, it writes nothing

    # A person adds it. What matches everything, matches nothing, says nothing or never expires is refused.
    add = ("decide.py", "add", "--kind", "decision", "--from", "docs/specs/group-currency.md#Design")
    what = "Amounts are formatted from a table. Rejected: Intl.NumberFormat, its output varies"
    run(*add, "--path", "*", "--what", what, "--expires", "until 2099-01-01", cwd=project, expect=2)
    run(*add, "--path", "nowhere/", "--what", what, "--expires", "until 2099-01-01", cwd=project, expect=2)
    run(*add, "--path", "shared/", "--what", "a table", "--expires", "until 2099-01-01", cwd=project, expect=2)
    run(*add, "--path", "shared/", "--what", what, cwd=project, expect=2)
    run(*add, "--path", "shared/", "--what", what, "--expires", "never", cwd=project, expect=2)
    run(*add, "--path", "shared/", "--what", what, "--expires", "until gone.ts changes", cwd=project, expect=2)
    run("decide.py", "add", "--kind", "law", "--path", "shared/", "--what", what, "--expires", "until 2099-01-01", cwd=project, expect=2)
    run("decide.py", "add", "--kind", "decision", "--path", "shared/", "--what", what, "--expires", "until 2099-01-01",
        "--from", "docs/specs/group-currency.md#Nope", cwd=project, expect=2)
    run(*add, "--path", "shared/", "--what", what, "--expires", "until 2099-01-01", "--commit", "0000000", cwd=project, expect=2)
    assert not (project / "docs/decisions.md").exists()
    out = run(*add, "--path", "shared/", "--what", what, "--expires", "until shared/format.ts changes", cwd=project)
    assert "decided D-1 (decision): a change touching shared/ is given it" in out, out
    digest = decide.section_digest(SPEC, "Design")
    assert decide.entries(project) == [{"id": "D-1", "kind": "decision", "paths": ["shared/"], "what": what,
                                        "source": f"docs/specs/group-currency.md#Design@{digest}", "commit": base,
                                        "expires": "until shared/format.ts changes"}], decide.entries(project)
    out = run("decide.py", "add", "--kind", "left-out", "--path", "shared/format.ts", "--path", "api/groups.ts",
              "--what", "Currencies without two decimals (yen): cents would mean something else",
              "--from", "docs/specs/group-currency.md#Out of scope", "--expires", "when a group needs a currency without cents", cwd=project)
    assert "decided D-2 (left-out)" in out and "no program can tell" in out, out
    run("decide.py", "add", "--kind", "risk", "--path", "web/", "--what", "The list of groups has no limit and grows with use",
        "--from", "accepted at a review, reported by security", "--expires", "until 2099-01-01", cwd=project)
    # What is recorded is not proposed again.
    out = run("decide.py", "propose", "docs/specs/group-currency.md", cwd=project)
    assert "Currencies without two decimals" not in out and "DECIDE: 4 CANDIDATE(S)" in out, out
    assert "DECIDE: PASS (3 entries)" in run("decide.py", "check", cwd=project)
    commit(project, "decisions")

    # Before building: what applies to a path, to a folder that holds one, or everything.
    out = run("decide.py", "about", "shared/format.ts", cwd=project)
    assert "DECIDE: 2 ENTRIES about shared/format.ts" in out and "D-1 [decision]: Amounts" in out and "D-3" not in out, out
    assert "D-2 [left-out]" in run("decide.py", "about", "api/", cwd=project)
    assert "NOTHING RECORDED about docs/" in run("decide.py", "about", "docs/", cwd=project)
    assert "DECIDE: 3 ENTRIES" in run("decide.py", "about", cwd=project)

    # The file is the project's, reviewed in pull requests; an agent does not edit it, and the person confirms a change to it.
    assert route.protection("docs/decisions.md")[0] == "quality-config"
    import hook
    ask = lambda command: hook.confirm({"tool_name": "Bash", "tool_input": {"command": command}})
    assert "on record as decided" in ask('python3 .harness/bin/decide.py add --kind risk --path a/ --what "x y z w"')
    assert ask("python3 .harness/bin/decide.py remove D-1")
    assert all(ask(f"python3 .harness/bin/decide.py {command}") is None for command in ("propose", "check", "about api/"))

    # A change is given only the entries whose paths it touches.
    git(project, "checkout", "-q", "-b", "feature")
    plan = ("route.py", "plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "FRONTEND")
    (project / "docs/specs/other.md").write_text("# Other\n")
    out = run(*plan, cwd=project)
    assert "Decided earlier" not in out, out
    (project / "web/page.tsx").write_text("export const c = 2;\n")
    out = run(*plan, cwd=project)
    assert "Decided earlier, about files this change touches: D-3 [risk]: The list of groups has no limit" in out and "D-1" not in out, out
    written = route.parse((project / ".harness/runtime/claude/routing-plan.yaml").read_text())
    assert [entry["id"] for entry in written["decided_earlier"]] == ["D-3"] and written["decided_earlier"][0]["expired"] == ""
    assert route.validate(written) == []
    # The gate reads them, with how to judge by them.
    prompt = review.prompt_for(project, "claude", "security", written, "HEAD", None)
    assert "<decided-earlier>" in prompt and "D-3 [risk]: The list of groups has no limit" in prompt, prompt
    assert "starting with `Left out earlier:` and the id" in prompt, prompt
    assert "decided-earlier" not in review.prompt_for(project, "claude", "security", {**written, "decided_earlier": []}, "HEAD", None)

    # An entry whose condition is met is still given, marked, and the final gate carries it to a person.
    (project / "shared/format.ts").write_text("export const a = 2;\n")
    out = run(*plan, cwd=project)
    assert "D-1 [decision] EXPIRED (it held until shared/format.ts changed, and this change edits it)" in out, out
    assert "D-2 [left-out]: Currencies" in out, out
    state, _, conditions = route.readiness(project, "claude")
    assert any("D-1 of docs/decisions.md applies to files this change touches and no longer holds" in c
               and "decide.py add --replaces D-1" in c for c in conditions), conditions
    assert not any("D-2 of" in c or "D-3 of" in c for c in conditions), conditions
    changed = commit(project, "format")
    assert f"commit {changed} changed it" in decide.expired(project, decide.entries(project)[0])
    out = run("decide.py", "check", cwd=project, expect=1)
    assert "DECIDE: FAIL" in out and "D-1 expired" in out and "D-2" not in out, out

    # A person reads it again: the new entry keeps what is not given, and is recorded at the commit it was read at.
    out = run("decide.py", "add", "--replaces", "D-1", "--expires", "until 2099-01-01", "--commit", "HEAD", cwd=project)
    assert "decided D-4 (decision)" in out and "it replaces D-1" in out, out
    entry = decide.entries(project)[-1]
    assert entry["id"] == "D-4" and entry["what"] == what and entry["commit"] == changed and entry["paths"] == ["shared/"], entry
    assert [e["id"] for e in decide.entries(project)] == ["D-2", "D-3", "D-4"]
    assert "DECIDE: PASS" in run("decide.py", "check", cwd=project)
    run("decide.py", "add", "--replaces", "D-9", cwd=project, expect=2)

    # The other ways an entry stops holding: a date, the section it came from, its commit, its paths.
    table = project / "docs/decisions.md"
    kept = table.read_text()
    table.write_text(kept.replace("until 2099-01-01 |\n", "until 2001-01-01 |\n", 1))
    assert "it held until 2001-01-01" in run("decide.py", "check", cwd=project, expect=1)
    table.write_text(kept)
    (project / "docs/specs/group-currency.md").write_text(SPEC.replace("Thousands separators.", "Thousands separators; rounding."))
    out = run("decide.py", "check", cwd=project, expect=1)
    assert "D-2 expired: `## Out of scope` of docs/specs/group-currency.md was edited after it was recorded" in out and "D-4" not in out, out
    (project / "docs/specs/group-currency.md").unlink()
    assert "does not exist any more" in run("decide.py", "check", cwd=project, expect=1)
    (project / "docs/specs/group-currency.md").write_text(SPEC)
    table.write_text(kept.replace(f"| {changed} |", "| 0123abc |"))
    assert "commit 0123abc is not in the history of this branch" in run("decide.py", "check", cwd=project, expect=1)
    table.write_text(kept)
    commit(project, "replaced")
    git(project, "rm", "-q", "-r", "web")
    out = run("decide.py", "check", cwd=project, expect=1)
    assert "D-3 expired: no file of the project matches its paths any more" in out and "decide.py remove D-3" in out, out
    assert "removed D-3" in run("decide.py", "remove", "d-3", cwd=project)
    run("decide.py", "remove", "D-3", cwd=project, expect=2)

    # Rows edited by hand into something that is not an entry are given to nobody, and said; a repeated one is said.
    with table.open("a") as file:
        file.write("| D-7 | law | `shared/` | nope nope nope nope | | abc | never ever ever ever |\n| note | x | y | z | | | |\n")
        file.write(f"| D-8 | decision | `api/` | {what} | by hand | {changed} | until 2099-01-01 |\n")
    assert [e["id"] for e in decide.entries(project)] == ["D-2", "D-4", "D-8"]
    out = run("decide.py", "check", cwd=project, expect=1)
    assert "D-7: the row is not an entry" in out and "D-8 says the same as D-4; remove one" in out, out
    assert "decided D-9" in run("decide.py", "add", "--kind", "risk", "--path", "api/", "--what", "Nobody checks who may read a group",
                                "--expires", "until 2099-01-01", cwd=project)  # the id of a malformed row is not taken again

    # More entries than a gate is given: those that touch more of the change first, then the newest; the rest are counted.
    for number in range(decide.GIVEN):
        table.write_text(table.read_text() + f"| D-{20 + number} | risk | `api/groups.ts` | risk number {number} of this file | | {changed} | until 2099-01-01 |\n")
    given, more = decide.for_change(project, ["api/groups.ts", "shared/format.ts"])
    assert len(given) == decide.GIVEN and more == 4 and given[0]["id"] == "D-2" and given[1]["id"] == "D-27", (given, more)
    assert decide.for_change(project, ["docs/decisions.md"]) == ([], 0)

# The risks a person accepted at the review of the change are proposed with its specification.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp).resolve()
    for name, text in (("api/groups.ts", "export const b = 1;\n"), (".gitignore", ".harness/runtime/\n")):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text)
    git(project, "init", "-q", "-b", "main")
    commit(project, "base")
    git(project, "checkout", "-q", "-b", "feature")
    (project / "docs/specs").mkdir(parents=True)
    (project / "docs/specs/group-currency.md").write_text(SPEC)
    (project / "api/groups.ts").write_text("export const b = 2;\n")
    run("route.py", "plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
        "--behavior-source", "docs/specs/group-currency.md", cwd=project)
    assert "NOTHING TO PROPOSE" in run("decide.py", "propose", cwd=project)  # not approved: nothing is taken from it
    run("spec.py", "approve", "docs/specs/group-currency.md", cwd=project)
    report = project / ".harness/runtime/claude/artifacts/validator-report.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("# Validator\n")
    run("route.py", "gate", "--runtime", "claude", "--agent", "validator", "--decision", "PASS", "--report", str(report),
        "--risk", "The list of groups has no limit and grows with use", cwd=project)
    assert "The list of groups has no limit" not in run("decide.py", "propose", cwd=project)  # nobody accepted it yet
    run("route.py", "accept", "--runtime", "claude", "--risk", "validator-1", cwd=project)
    out = run("decide.py", "propose", cwd=project)
    assert "DECIDE: 6 CANDIDATE(S)" in out and "[risk] The list of groups has no limit and grows with use" in out, out
    assert "from accepted at a review, reported by validator" in out, out
    # A specification that names an entry may have replaced it: the person is asked, and the table is not touched.
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "change")
    run("decide.py", "add", "--kind", "decision", "--path", "api/", "--what", "Every amount is stored as cents of the currency",
        "--expires", "until 2099-01-01", cwd=project)
    assert "names D-1" not in run("decide.py", "propose", cwd=project)
    (project / "docs/specs/group-currency.md").write_text(SPEC.replace("Every amount is shown in euros.", "Every amount is shown in euros (D-1, D-9)."))
    out = run("decide.py", "propose", cwd=project)  # the problem is not what an approval covers, so it still stands
    assert "DECIDE: docs/specs/group-currency.md names D-1 [decision]: Every amount is stored as cents of the currency" in out, out
    assert "decide.py add --replaces D-1" in out and "decide.py remove D-1" in out and "D-9" not in out, out
    assert [e["id"] for e in decide.entries(project)] == ["D-1"]
    assert "ask for what applies with `.harness/bin/decide.py about <path>`" in (project / "docs/decisions.md").read_text()
    run("decide.py", "remove", "D-1", cwd=project)
    # The specification was edited and is not committed as it is: what it decides is recorded once it is.
    out = run("decide.py", "add", "--kind", "left-out", "--path", "api/", "--what", "Thousands separators are not written",
              "--from", "docs/specs/group-currency.md#Out of scope", "--expires", "until 2099-01-01", cwd=project, expect=2)
    assert "is not committed as it is now" in out, out

print("DECIDE TESTS: PASS")
