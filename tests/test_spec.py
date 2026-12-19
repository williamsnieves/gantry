"""The specification check: structure and traceability, not judgement."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "distribution/core/.harness/bin/spec.py"
work = Path(tempfile.mkdtemp(prefix="gantry-spec-"))
spec = work / "spec.md"


def check(text, lane="SPEC"):
    spec.write_text(text, encoding="utf-8")
    proc = subprocess.run([sys.executable, str(CHECKER), "check", str(spec), "--lane", lane], capture_output=True, text=True)
    return proc.returncode, proc.stdout


GOOD = """# Filter incidents by severity

## Problem
On-call engineers cannot narrow the incident list during a major outage.

## Behavior
- AC-1: `GET /incidents?severity=SEV1` returns only SEV1 incidents of the caller's tenant.
- **AC-2**: An unknown severity is rejected with 400.

## Out of scope
Wiring the control into a screen.

## Slices
1. Endpoint filter with its validation (AC-1, AC-2)

## Open questions
None.
"""

assert check(GOOD) == (0, "SPEC: PASS\n"), check(GOOD)

# A DESIGN-lane change needs its design, and passing tells the agent to wait for approval.
code, out = check(GOOD, "DESIGN")
assert code == 1 and "missing section: ## Design" in out, out
designed = GOOD.replace("## Slices", "## Design\nKeep the tenant predicate unconditional and add the severity to it. Rejected: a second repository method, which duplicates the scoping rule. Undo by removing the query parameter.\n\n## Slices")
code, out = check(designed, "DESIGN")
assert code == 0 and "wait for their approval before building" in out, out
code, out = check(GOOD.replace("## Slices", "## Design\nTBD.\n\n## Slices"), "DESIGN")
assert code == 1 and "too short to judge" in out, out

# Every criterion is delivered by a slice, and slices name only real criteria.
code, out = check(GOOD.replace("(AC-1, AC-2)", "(AC-1, AC-7)"))
assert code == 1 and "AC-2 is not delivered by any slice" in out and "refers to AC-7" in out, out
code, out = check(GOOD.replace("**AC-2**", "AC-1"))
assert code == 1 and "AC-1 appears more than once" in out, out

# Prose without criteria, a missing section, and a specification that is really several.
code, out = check(GOOD.replace("- AC-1: ", "").replace("- **AC-2**: ", "").replace(" (AC-1, AC-2)", ""))
assert code == 1 and "has no acceptance criteria" in out, out
code, out = check(GOOD.replace("## Out of scope\nWiring the control into a screen.\n\n", ""))
assert code == 1 and "missing section: ## Out of scope" in out, out
code, out = check(GOOD + "word " * 800)
assert code == 1 and "more than one specification" in out, out

# Open questions do not fail the check; they are put in front of the reader.
code, out = check(GOOD.replace("None.", "- Should SEV4 exist?\n- Who may filter?"))
assert code == 0 and "note: 2 open question(s)" in out, out

missing = subprocess.run([sys.executable, str(CHECKER), "check", str(work / "nope.md")], capture_output=True, text=True)
assert missing.returncode == 1 and "does not exist" in missing.stdout

# Approval records the text a person approved; a specification that fails the check cannot be approved.
def approve(name, text):
    (work / "docs/specs").mkdir(parents=True, exist_ok=True)
    (work / "docs/specs" / name).write_text(text, encoding="utf-8")
    proc = subprocess.run([sys.executable, str(CHECKER), "approve", f"docs/specs/{name}", "--project", str(work)],
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout

code, out = approve("filter.md", GOOD)
assert code == 1 and "NOT APPROVED" in out and "missing section: ## Design" in out, out
assert not (work / ".harness/runtime/approvals.json").exists()
code, out = approve("filter.md", designed)
assert code == 0 and "SPEC: APPROVED (docs/specs/filter.md)" in out, out
recorded = json.loads((work / ".harness/runtime/approvals.json").read_text())
assert recorded["docs/specs/filter.md"]["sha256"] == hashlib.sha256(designed.encode()).hexdigest(), recorded
# The approval covers what was decided. Rewording the problem or closing a question leaves it standing, and is noted;
# an edit anywhere else voids it. An approval recorded before sections were told apart covers the whole file.
sys.path.insert(0, str(CHECKER.parent))
import route  # noqa: E402
spec_file = work / "docs/specs/filter.md"
assert "unless it only touches ## Problem or ## Open questions" in out, out
assert route.approved(work, "docs/specs/filter.md") and not route.edited_since_approval(work, "docs/specs/filter.md")
problem = designed.split("## Problem\n", 1)[1].split("\n## ", 1)[0]
questions = designed.split("## Open questions\n", 1)[1].split("\n## ", 1)[0]
reworded = designed.replace(problem, "Said in other words.\n", 1).replace("## Open questions\n" + questions, "## Open questions\nNone, the user answered.\n", 1)
assert reworded != designed
spec_file.write_text(reworded)
assert route.approved(work, "docs/specs/filter.md") and route.edited_since_approval(work, "docs/specs/filter.md")
for heading in ("Behavior", "Out of scope", "Design", "Slices"):
    body = designed.split(f"## {heading}\n", 1)[1]
    spec_file.write_text(designed.replace(f"## {heading}\n" + body[:10], f"## {heading}\nOne more sentence. " + body[:10], 1))
    assert spec_file.read_text() != designed and not route.approved(work, "docs/specs/filter.md"), heading
spec_file.write_text(reworded + "\n## Rollout\nDeploy it on a Friday.\n")
assert not route.approved(work, "docs/specs/filter.md")
spec_file.write_text(reworded)
approvals_file = work / ".harness/runtime/approvals.json"
approvals_file.write_text(json.dumps({"docs/specs/filter.md": {"sha256": recorded["docs/specs/filter.md"]["sha256"], "lane": "DESIGN"}}))
assert not route.approved(work, "docs/specs/filter.md")
spec_file.write_text(designed)
assert route.approved(work, "docs/specs/filter.md")
outside = subprocess.run([sys.executable, str(CHECKER), "approve", "/etc/hosts", "--project", str(work)], capture_output=True, text=True)
assert outside.returncode == 1 and "outside the project" in outside.stdout

# Accepted risks are optional, and in the SPEC lane the reader is told that they wait for a person.
risky = GOOD.replace("## Slices", "## Accepted risks\n- No limit on the range: a long export\n  is slow.\n- No audit: nobody knows who exported.\n\n## Slices")
code, out = check(risky)
assert code == 0 and "note: 2 accepted risk(s)" in out and "--lane SPEC" in out, out
assert "accepted risk" not in check(GOOD)[1]
assert "accepted risk" not in check(GOOD.replace("## Slices", "## Accepted risks\nNone.\n\n## Slices"))[1]

print("SPEC TESTS: PASS")
