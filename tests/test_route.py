"""Tests for the deterministic router. Run: python3 tests/test_route.py"""
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROUTE = ROOT / "distribution/core/.harness/bin/route.py"
SCENARIOS = ROOT / "distribution/core/.harness/evals/end-to-end/scenarios"
sys.path.insert(0, str(ROOT / "evals"))
import scoring  # noqa: E402

spec = importlib.util.spec_from_file_location("route", ROUTE)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)


def run(*args, cwd=None, expect=0):
    proc = subprocess.run([sys.executable, str(ROUTE), *args], cwd=cwd, capture_output=True, text=True)
    assert proc.returncode == expect, (args, proc.returncode, proc.stdout, proc.stderr)
    return proc


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


# The router and the scorer agree on the vocabulary.
assert set(route.AGENTS) == set(scoring.AGENTS)
assert tuple(route.WORK_MODES) == scoring.WORK_MODES
assert route.APPLICABILITY == scoring.APPLICABILITY

# Given each scenario's own classification, the rules reproduce its oracle.
checked = 0
for scenario_file in sorted(SCENARIOS.glob("*.yaml")):
    data = yaml.safe_load(scenario_file.read_text())
    if not (data.get("input") or {}).get("work_mode") or not (data.get("input") or {}).get("scopes"):
        continue
    oracle = scoring.load_oracle(scenario_file)
    if not oracle["routing"]:
        continue
    triggers = [{"dimension": d, "evidence": "from scenario"} for d in oracle["risk_triggers"]]
    decisions = route.route(oracle["work_mode"], oracle["scopes"], triggers)
    plan = {key: [] for key in scoring.TEMPLATE_KEYS}
    plan.update(work_mode=oracle["work_mode"], scopes=oracle["scopes"], risk_triggers=triggers,
                agents=[{"agent": a, "applicability": decisions[a][0], "reason": decisions[a][1]} for a in route.AGENTS])
    score = scoring.score_plan(plan, oracle)
    assert score["passed"], (scenario_file.name, score["failure"], score["agents"])
    checked += 1
assert checked >= 6, checked

# Size never suppresses Security; an unqualified architecture trigger covers every layer in scope.
decisions = route.route("IMPLEMENTATION", ["BACKEND"], [{"dimension": "SECURITY", "evidence": "x"}])
assert decisions["security"][0] == "REQUIRED" and decisions["frontend-code-review"][0] == "NOT_APPLICABLE"
both = route.route("IMPLEMENTATION", ["BACKEND", "FRONTEND"], [{"dimension": "ARCHITECTURE", "evidence": "x"}])
assert both["backend-architecture-review"][0] == both["frontend-architecture-review"][0] == "REQUIRED"
one = route.route("IMPLEMENTATION", ["BACKEND", "FRONTEND"], [{"dimension": "ARCHITECTURE", "evidence": "x", "layer": "frontend"}])
assert one["frontend-architecture-review"][0] == "REQUIRED" and one["backend-architecture-review"][0] == "NOT_TRIGGERED"
docs = route.route("IMPLEMENTATION", ["DOCUMENTATION"], [])
assert all(state != "REQUIRED" for state, _, _ in docs.values()), docs

# The plan format round-trips, and any YAML parser reads the same thing.
sample = {"a": "text: with `colon: inside` and \"quotes\"", "b": [], "c": {}, "d": ["x", "y"], "n": 3, "t": True, "z": None,
          "items": [{"k": "v", "deps": ["p", "q"], "empty": []}, {"k": "w", "nested": {"deep": "é"}}]}
text = "\n".join(route.emit(sample)) + "\n"
assert route.parse(text) == sample
assert yaml.safe_load(text) == sample

with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q")
    (project / "src").mkdir()
    (project / "src/app.ts").write_text("export const a = 1;\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    (project / "src/app.ts").write_text("export const a = 2;\n")
    plan_file = project / ".harness/runtime/claude/routing-plan.yaml"

    out = run("plan", "--runtime", "claude", "--work-mode", "implementation", "--scope", "backend",
              "--trigger", "BEHAVIORAL=value of `a: number` changed", "--trigger", "SECURITY=tenant predicate relaxed",
              cwd=project).stdout
    assert "REQUIRED        security" in out
    plan = yaml.safe_load(plan_file.read_text())  # free text with a colon stays valid YAML
    assert plan == route.parse(plan_file.read_text())
    assert not scoring.validate_plan(plan), scoring.validate_plan(plan)
    assert plan["change_identity"]["type"] == "content" and plan["change_identity"]["changed_files"] == 1
    required = [e["agent"] for e in plan["agents"] if e["applicability"] == "REQUIRED"]
    assert required == ["validator", "backend-code-review", "qa", "security", "detail-analyst", "reviewer"], required
    by_agent = {e["agent"]: e for e in plan["agents"]}
    assert by_agent["security"]["minimal_dependencies"] == ["validator"]
    assert by_agent["reviewer"]["minimal_dependencies"] == required[:-1]
    assert by_agent["qa"]["expected_output"] == "qa-report.md"
    run("check", str(plan_file))

    # Same input, same plan; a different change, a different identity. The plan file itself does not count.
    first = plan_file.read_text()
    run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
        "--trigger", "BEHAVIORAL=value of `a: number` changed", "--trigger", "SECURITY=tenant predicate relaxed", cwd=project)
    assert plan_file.read_text() == first
    (project / "src/app.ts").write_text("export const a = 3;\n")
    run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x", cwd=project)
    assert yaml.safe_load(plan_file.read_text())["change_identity"]["value"] != plan["change_identity"]["value"]

    # A hand-edited plan fails the check.
    edited = plan_file.read_text().replace('applicability: "REQUIRED"', 'applicability: "NOT_TRIGGERED"', 1)
    plan_file.write_text(edited)
    assert "edited by hand" in run("check", str(plan_file), expect=1).stdout
    plan_file.write_text("work_mode: IMPLEMENTATION\nrequired_gates:\n  - validator\n")
    assert "not a plan generated by route.py" in run("check", str(plan_file), expect=1).stdout
    run("check", str(project / "missing.yaml"), expect=1)

    # A migration file in the change adds the MIGRATION trigger even if the classification omits it.
    (project / "prisma/migrations/0002").mkdir(parents=True)
    (project / "prisma/migrations/0002/migration.sql").write_text("ALTER TABLE x ADD COLUMN y INT;\n")
    out = run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x", cwd=project).stdout
    assert "Added from the changed files: MIGRATION" in out
    plan = yaml.safe_load(plan_file.read_text())
    assert {"MIGRATION": "detected", "BEHAVIORAL": "declared"} == {t["dimension"]: t["source"] for t in plan["risk_triggers"]}
    states = {e["agent"]: e["applicability"] for e in plan["agents"]}
    assert states["infrastructure"] == states["backend-architecture-review"] == "REQUIRED"
    run("check", str(plan_file))
    # ...unless it is dismissed with a recorded reason.
    run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x",
        "--dismiss", "MIGRATION=seed data for a test database only", cwd=project)
    plan = yaml.safe_load(plan_file.read_text())
    assert plan["dismissed_signals"] == [{"dimension": "MIGRATION", "reason": "seed data for a test database only"}]
    assert {e["agent"]: e["applicability"] for e in plan["agents"]}["infrastructure"] == "NOT_TRIGGERED"
    # Whoever builds the change can drop the signal, so the final gate puts the reason in front of a person.
    out = run("ready", "--runtime", "claude", cwd=project, expect=1).stdout
    assert "condition: the MIGRATION signal read from the changed files was dismissed" in out \
        and "seed data for a test database only; a person must agree" in out, out
    run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
        "--dismiss", "INFRASTRUCTURE=nothing to dismiss", cwd=project, expect=2)

    # Bad input is rejected with a message that says what to do.
    for bad in (["--work-mode", "CODING", "--scope", "BACKEND"],
                ["--work-mode", "IMPLEMENTATION", "--scope", "SERVER"],
                ["--work-mode", "IMPLEMENTATION"],
                ["--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "SECURITY"],
                ["--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "RISKY=x"],
                ["--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "ARCHITECTURE@mobile=x"]):
        assert run("plan", "--runtime", "claude", *bad, cwd=project, expect=2).stderr.startswith("route.py: ")

# The Final Pre-PR Gate is computed from recorded gate results, for the current change only.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / "src").mkdir()
    (project / "src/app.ts").write_text("export const a = 1;\n")
    (project / "eslint.config.js").write_text("export default [];\n")
    (project / "docs/specs").mkdir(parents=True)
    (project / "docs/specs/change.md").write_text("# Change\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    (project / "src/app.ts").write_text("export const a = 2;\n")
    reports = project / ".harness/runtime/claude/artifacts"
    reports.mkdir(parents=True)

    def ready(expect):
        out = run("ready", "--runtime", "claude", cwd=project, expect=0 if expect != "PRE_PR_BLOCKED" else 1).stdout
        assert out.splitlines()[0] == expect, out
        return out

    def gate(agent, decision, *extra, expect=0):
        (reports / f"{agent}-report.md").write_text(f"# {agent}\n{decision}\n")
        return run("gate", "--runtime", "claude", "--agent", agent, "--decision", decision,
                   "--report", f".harness/runtime/claude/artifacts/{agent}-report.md", *extra, cwd=project, expect=expect)

    def plan(*sources):
        sources = sources or ("docs/specs/change.md",)
        return run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x",
                   *[a for source in sources for a in ("--behavior-source", source)], cwd=project).stdout

    assert "no routing plan" in ready("PRE_PR_BLOCKED")
    plan()
    required = ["validator", "backend-code-review", "qa", "reviewer"]
    out = ready("PRE_PR_BLOCKED")
    assert all(f"{agent}: required gate has no recorded result" in out for agent in required), out

    # The router names the stage to run next and stops the review at the first stage that does not pass.
    following = lambda: run("next", "--runtime", "claude", cwd=project).stdout.strip()
    assert following() == "next: run validator", following()
    out = gate("validator", "CHANGES_REQUIRED").stdout
    assert "next: stop. validator did not pass; do not run backend-code-review, qa, reviewer" in out, out
    out = ready("PRE_PR_BLOCKED")
    assert "validator: CHANGES_REQUIRED" in out and "qa: not run, the review stopped when validator did not pass" in out, out
    assert "next: run backend-code-review, qa" in gate("validator", "PASS").stdout
    # A stage is finished before it stops: the specialists were launched together.
    assert "next: run qa" in gate("backend-code-review", "BLOCKED").stdout
    out = gate("qa", "PASS").stdout
    assert "next: stop. backend-code-review did not pass; do not run reviewer" in out, out
    assert "next: run reviewer" in gate("backend-code-review", "PASS").stdout
    assert "next: run `route.py ready --runtime claude`" in gate("reviewer", "PASS").stdout
    (project / ".harness/runtime/claude/gates.json").unlink()

    # Missing evidence is not a pass; a gate result needs a real report and valid arguments.
    run("gate", "--runtime", "claude", "--agent", "qa", "--decision", "PASS", cwd=project, expect=2)
    run("gate", "--runtime", "claude", "--agent", "qa", "--decision", "PASS", "--report", "nope.md", cwd=project, expect=2)
    gate("qa", "PASS_WITH_CONDITIONS", expect=2)
    gate("qa", "PASS", "--condition", "x", expect=2)

    for agent in required[:-1]:
        gate(agent, "PASS")
    assert "reviewer: required gate has no recorded result" in ready("PRE_PR_BLOCKED")
    assert "pillar:" not in ready("PRE_PR_BLOCKED")
    gate("reviewer", "PASS")
    assert "pillar: quality: validator PASS, backend-code-review PASS, qa PASS, reviewer PASS" in ready("PRE_PR_PASS")

    # A change in the SPEC or DESIGN lane that names no specification passes, with a condition that says so.
    plan_file = project / ".harness/runtime/claude/routing-plan.yaml"
    specified = plan_file.read_text()
    assert 'lane: "SPEC"' in specified and "Lane: SPEC" in plan() and "Note:" not in plan()
    run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x", cwd=project)
    assert "lane SPEC but no --behavior-source was given" in ready("PRE_PR_PASS_WITH_CONDITIONS")
    assert "Note: lane SPEC but none of docs/specs/nope.md exists" in plan("docs/specs/nope.md")
    assert "none of docs/specs/nope.md exists" in ready("PRE_PR_PASS_WITH_CONDITIONS")
    # The lane is part of the plan: editing it by hand invalidates the plan.
    plan_file.write_text(specified.replace('lane: "SPEC"', 'lane: "DIRECT"'))
    assert "routing plan is invalid" in ready("PRE_PR_BLOCKED")
    plan_file.write_text(specified)
    ready("PRE_PR_PASS")

    # A design counts as approved only while the text a person approved is unchanged.
    def design(*sources):
        return run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "DATA_INTEGRITY=x",
                   *[a for source in sources for a in ("--behavior-source", source)], cwd=project).stdout

    assert "Lane: DESIGN" in design("docs/specs/change.md") and "no person approved docs/specs/change.md" in design("docs/specs/change.md")
    for agent in required[:-1]:
        out = gate(agent, "PASS").stdout
    assert "next: run detail-analyst" in out, out  # a change that is hard to undo is also read for completeness, before Reviewer
    gate("detail-analyst", "PASS")
    gate("reviewer", "PASS")
    assert "spec.py approve docs/specs/change.md" in ready("PRE_PR_PASS_WITH_CONDITIONS")
    approvals = project / ".harness/runtime/approvals.json"
    approvals.write_text(json.dumps({"docs/specs/change.md": {"sha256": hashlib.sha256(b"# Change\n").hexdigest()}}))
    ready("PRE_PR_PASS")
    approvals.write_text(json.dumps({"docs/specs/change.md": {"sha256": "0" * 64}}))
    assert "no person approved" in ready("PRE_PR_PASS_WITH_CONDITIONS")
    # The approval covers what the specification decides: an edit to its problem or its open questions is noted, not asked about.
    approvals.write_text(json.dumps({"docs/specs/change.md": {"sha256": "0" * 64, "decided": hashlib.sha256(b"").hexdigest()}}))
    out = ready("PRE_PR_PASS")
    assert "note: docs/specs/change.md was edited after a person approved it, only where an approval does not reach" in out, out
    approvals.unlink()
    plan()
    for agent in required:
        gate(agent, "PASS")
    ready("PRE_PR_PASS")

    # A risk a gate reports outside its own scope survives its pass: the router asks for it to be routed,
    # and the final gate carries a condition until the plan covers it.
    out = gate("validator", "PASS", "--trigger", "SECURITY=severity filter drops the tenant predicate").stdout
    assert 'next: validator reported a risk the plan does not cover' in out and '--trigger "SECURITY=severity filter drops' in out, out
    out = ready("PRE_PR_PASS_WITH_CONDITIONS")
    assert "validator reported a SECURITY risk that no routed gate judged: severity filter drops the tenant predicate" in out, out
    gate("validator", "PASS", "--trigger", "BEHAVIORAL=already in the plan")
    ready("PRE_PR_PASS")
    gate("validator", "PASS", "--trigger", "RISKY=x", expect=2)
    gate("validator", "PASS")

    # One blocker is not averaged away by four passes.
    gate("qa", "CHANGES_REQUIRED")
    assert "qa: CHANGES_REQUIRED" in ready("PRE_PR_BLOCKED")
    gate("qa", "PASS_WITH_CONDITIONS", "--condition", "add a test for the empty title")
    assert "condition: qa: add a test for the empty title" in ready("PRE_PR_PASS_WITH_CONDITIONS")
    gate("qa", "PASS")

    # Tampering with a report after it was recorded invalidates that gate.
    (reports / "qa-report.md").write_text("rewritten\n")
    assert "qa: report" in ready("PRE_PR_BLOCKED")
    gate("qa", "PASS")
    ready("PRE_PR_PASS")

    # Committing the same content keeps the identity, so readiness survives the commit.
    git(project, "add", "src")
    git(project, "commit", "-q", "-m", "change")
    ready("PRE_PR_PASS")

    # Any edit after the gates makes readiness stale.
    (project / "src/app.ts").write_text("export const a = 3;\n")
    assert "edited after the routing plan" in ready("PRE_PR_BLOCKED")
    plan()
    assert ready("PRE_PR_BLOCKED").count("result is stale") == 4
    # Rerun the invalidated gates, carry the others forward with a reason.
    for agent in ("validator", "backend-code-review"):
        gate(agent, "PASS")
    run("gate", "--runtime", "claude", "--agent", "qa", "--carry-forward", "no spec or doc touched", cwd=project)
    run("gate", "--runtime", "claude", "--agent", "reviewer", "--carry-forward", "x", "--decision", "PASS", cwd=project, expect=2)
    gate("reviewer", "PASS")
    # A kept result is said, but it is not something left to resolve: the change still passes clean.
    out = ready("PRE_PR_PASS")
    assert "note: qa judged an earlier version and was not run again after 1 edit: no spec or doc touched" in out, out
    assert "condition:" not in out, out

    # A change that edits the checks that judge it always carries a condition for a person.
    (project / "eslint.config.js").write_text("export default [{ rules: {} }];\n")
    plan()
    for agent in required:
        gate(agent, "PASS")
    assert "a person must review: eslint.config.js" in ready("PRE_PR_PASS_WITH_CONDITIONS")

# The review of one change: what a gate said first is kept when it runs again, and nothing passes to the next change.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / ".harness").mkdir()
    (project / ".harness/.gitignore").write_text("runtime/\n")
    (project / "app.ts").write_text("export const a = 1;\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    state = project / ".harness/runtime/claude"
    recorded = lambda: json.loads((state / "gates.json").read_text())
    history = lambda: sorted(p.name for p in (state / "history").iterdir())

    def plan():
        return run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", cwd=project).stdout

    def gate(agent, decision, text, *extra):
        (state / "artifacts").mkdir(parents=True, exist_ok=True)
        (state / f"artifacts/{agent}-report.md").write_text(text)
        run("gate", "--runtime", "claude", "--agent", agent, "--decision", decision,
            "--report", f".harness/runtime/claude/artifacts/{agent}-report.md", *extra, cwd=project)

    # Planned on main before the branch exists, then moved to it: the same change.
    (project / "app.ts").write_text("export const a = 2;\n")
    assert "New change" not in plan()
    gate("validator", "PASS", "fine\n")
    gate("backend-code-review", "CHANGES_REQUIRED", "found a bug\n")
    git(project, "checkout", "-q", "-b", "feature/one")
    (project / "app.ts").write_text("export const a = 3;\n")
    assert "New change" not in plan()
    gate("backend-code-review", "PASS", "fixed\n")
    run("gate", "--runtime", "claude", "--agent", "validator", "--carry-forward", "a constant", cwd=project)
    (state / "artifacts/evidence.txt").write_text("what a condition rests on\n")
    first = state / "history" / recorded()["change"]["history"]
    assert (first / "02-backend-code-review-CHANGES_REQUIRED.md").read_text() == "found a bug\n"
    assert (first / "03-backend-code-review-PASS.md").read_text() == "fixed\n"
    log = [json.loads(line) for line in (first / "log.jsonl").read_text().splitlines()]
    assert [e["event"] for e in log] == ["plan", "gate", "gate", "plan", "gate", "carry-forward"], log
    assert log[2]["decision"] == "CHANGES_REQUIRED" and log[2]["report"] == "02-backend-code-review-CHANGES_REQUIRED.md", log[2]

    # Committed, and then rebased on a main that moved: still the same change.
    git(project, "commit", "-q", "-am", "one")
    assert "New change" not in plan()
    git(project, "checkout", "-q", "main")
    (project / "other.ts").write_text("export const b = 1;\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "other")
    git(project, "checkout", "-q", "feature/one")
    git(project, "rebase", "-q", "main")
    (project / "app.ts").write_text("export const a = 4;\n")
    assert "New change" not in plan() and "backend-code-review" in recorded()["gates"]

    # A sibling branch from the same commit is other work: the previous review is filed whole and nothing is inherited.
    git(project, "commit", "-q", "-am", "one, again")
    git(project, "checkout", "-q", "-b", "two", "main")
    (project / "other.ts").write_text("export const b = 2;\n")
    out = plan()
    assert f"moved to .harness/runtime/claude/history/{first.name}" in out, out
    assert recorded()["gates"] == {} and list((state / "artifacts").iterdir()) == []
    assert (first / "artifacts/evidence.txt").is_file() and (first / "routing-plan.yaml").is_file()
    assert json.loads((first / "gates.json").read_text())["gates"]["backend-code-review"]["decision"] == "PASS"
    proc = run("gate", "--runtime", "claude", "--agent", "validator", "--carry-forward", "x", cwd=project, expect=2)
    assert "no passing result to carry forward" in proc.stderr

    # Merged locally, and the next request starts from main: new work too, even on a branch with the same name.
    gate("validator", "PASS", "fine\n")
    git(project, "commit", "-q", "-am", "two")
    git(project, "checkout", "-q", "main")
    git(project, "merge", "-q", "two")
    (project / "app.ts").write_text("export const a = 9;\n")
    assert "New change" in plan() and recorded()["gates"] == {} and len(history()) == 3, history()
    gate("validator", "PASS", "fine\n")
    git(project, "commit", "-q", "-am", "three, on main")
    git(project, "checkout", "-q", "two")
    git(project, "merge", "-q", "main")
    (project / "app.ts").write_text("export const a = 10;\n")
    assert "New change" in plan() and recorded()["gates"] == {}

    # A project updated in the middle of a review keeps the results it had.
    old = {"gates": {"validator": {"decision": "PASS", "change_identity": "sha256:0", "report": "r.md", "report_sha256": "0", "conditions": []}}}
    (state / "gates.json").write_text(json.dumps(old))
    assert "New change" not in plan() and "validator" in recorded()["gates"] and "change" in recorded()

# Review receipts: what CI can check about a pull request is that its content is the content that was reviewed.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / "src").mkdir()
    (project / "src/app.ts").write_text("export const a = 1;\n")
    (project / ".harness").mkdir()
    (project / ".harness/.gitignore").write_text("runtime/\n")
    (project / ".harness/harness.config.yaml").write_text("pre_pr:\n  receipts: false\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    verify = lambda *extra, expect=0: run("verify", *extra, cwd=project, expect=expect).stdout
    assert "NOTHING TO VERIFY" in verify()
    (project / "src/app.ts").write_text("export const a = 2;\n")
    reports = project / ".harness/runtime/claude/artifacts"
    reports.mkdir(parents=True)

    def review():
        run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", cwd=project)
        for agent in ("validator", "backend-code-review", "reviewer"):
            (reports / f"{agent}-report.md").write_text(f"# {agent}\n")
            run("gate", "--runtime", "claude", "--agent", agent, "--decision", "PASS",
                "--report", f".harness/runtime/claude/artifacts/{agent}-report.md", cwd=project)
        return run("ready", "--runtime", "claude", cwd=project).stdout

    receipts = lambda: sorted(p.name for p in (project / ".harness/receipts").glob("*.json"))
    # Off unless the project asked for them: nothing is written, and CI says how to turn them on.
    assert "receipt:" not in review() and not (project / ".harness/receipts").exists()
    out = verify(expect=1)
    assert "REVIEW RECEIPT: FAIL" in out and "no receipt for this version of the change" in out and "--receipts" in out, out
    git(project, "checkout", "-q", "main")  # receipts are turned on where an install would: on the default branch
    # A harness file the change edits is named to a person, however it was edited; one the change creates is not.
    (project / ".harness/harness.config.yaml").write_text("pre_pr:\n  receipts: false\n# edited from a shell\n")
    (project / ".harness/core").mkdir()
    (project / ".harness/core/notes.md").write_text("new\n")
    out = review()
    assert "condition: the change edits the harness that judges it; a person must review: .harness/harness.config.yaml\n" in out, out
    (project / ".harness/core/notes.md").unlink()
    (project / ".harness/harness.config.yaml").write_text("pre_pr:\n  receipts: true\n")
    git(project, "commit", "-q", "-m", "turn receipts on", ".harness/harness.config.yaml")
    git(project, "checkout", "-q", "feature")
    git(project, "merge", "-q", "main")
    git(project, "commit", "-q", "-am", "the change")
    out = review()
    assert "receipt: .harness/receipts/" in out and len(receipts()) == 1, out
    first = receipts()[0]
    written = json.loads((project / ".harness/receipts" / first).read_text())
    assert written["status"] == "PRE_PR_PASS" and written["gates"]["reviewer"] == "PASS" and written["lane"] == "DIRECT", written
    assert written["change"] == "sha256:" + first[:-5]
    # The gate says, pillar by pillar, who judged the change; a pillar nobody judged is said, not left out.
    assert "  pillar: quality: validator PASS, backend-code-review PASS, reviewer PASS" in out, out
    assert "  pillar: security: added lines scanned for secrets and risky patterns; no specialist gate ran, no SECURITY trigger" in out, out
    assert "  pillar: scalability: no specialist gate ran, no PERFORMANCE or INFRASTRUCTURE trigger was declared or detected" in out, out
    assert len(written["pillars"]) == 4 and written["pillars"][2].startswith("performance: added lines scanned for queries in loops and unbounded reads; no specialist gate ran"), written
    # The receipt is not part of the change it describes: writing and committing it leaves the review valid.
    assert review().splitlines()[0] == "PRE_PR_PASS" and receipts() == [first]
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "change")
    out = verify("--base", "main")
    assert out.startswith("REVIEW RECEIPT: PASS (PRE_PR_PASS, 1 files, gates: validator, backend-code-review, reviewer)"), out
    assert "  pillar: performance: added lines scanned" in out, out
    # An edit after the review is a version nobody reviewed, committed or not.
    (project / "src/app.ts").write_text("export const a = 3;\n")
    assert "edited after the review" in verify("--base", "main", expect=1)
    # Reviewing it again replaces this change's receipt; one that came from the base branch stays.
    git(project, "commit", "-q", "-am", "edit")
    git(project, "checkout", "-q", "main")
    (project / ".harness/receipts").mkdir()
    (project / ".harness/receipts/0000000000000000.json").write_text("{}\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "an earlier change, merged")
    git(project, "checkout", "-q", "feature")
    git(project, "merge", "-q", "main", "-m", "merge main")
    out = review()
    assert receipts() == sorted(["0000000000000000.json", receipts()[-1]]) and first not in receipts(), (receipts(), first)
    assert "REVIEW RECEIPT: PASS" in verify("--base", "main")
    # A receipt written by hand for another outcome, an unknown base, and a shallow checkout do not pass.
    mine = project / ".harness/receipts" / receipts()[-1]
    mine.write_text(mine.read_text().replace("PRE_PR_PASS", "PRE_PR_BLOCKED"))
    assert "does not record a passed review" in verify("--base", "main", expect=1)
    assert "cannot find where this change leaves origin/nope" in verify("--base", "origin/nope", expect=1)
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "all")
    shallow = Path(tmp + "-shallow")
    subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + str(project), str(shallow)], check=True, capture_output=True)
    assert "the checkout is shallow" in run("verify", cwd=shallow, expect=1).stdout
    import shutil
    shutil.rmtree(shallow)
assert route.protection(".harness/receipts/abc.json")[0] == "harness"

# Protected paths.
for path, kind in ((".harness/core/routing/ROUTING-POLICY.md", "harness"), (".harness/bin/route.py", "harness"),
                   ("./.claude/settings.json", "harness"), (".harness/runtime/claude/routing-plan.yaml", "harness"),
                   (".harness/runtime/opencode/gates.json", "harness"), (".harness/runtime/claude/history/x/01-qa-PASS.md", "harness"), ("eslint.config.js", "quality-config"),
                   ("apps/web/tsconfig.json", "quality-config"), (".github/workflows/ci.yml", "quality-config"),
                   ("apps/api/vitest.config.ts", "quality-config"), (".prettierrc.json", "quality-config")):
    assert (route.protection(path) or ("",))[0] == kind, path
for path in ("src/app.ts", ".harness/runtime/claude/artifacts/qa-report.md", "package.json", "docs/eslint.md",
             "apps/api/src/config.ts", ".claude/agents/qa.md"):
    assert route.protection(path) is None, path

# Works outside a git repository.
with tempfile.TemporaryDirectory() as tmp:
    run("plan", "--runtime", "opencode", "--work-mode", "ARCHITECTURE_ONLY", "--scope", "SOFTWARE_ARCHITECTURE",
        "--trigger", "ARCHITECTURE=new event architecture", cwd=tmp)
    plan = yaml.safe_load((Path(tmp) / ".harness/runtime/opencode/routing-plan.yaml").read_text())
    assert plan["change_identity"] == {"type": "unversioned", "value": "none", "changed_files": 0}

assert "SECURITY:" in run("vocabulary").stdout

# The Probe gate runs where the application can be started for it: a behavior change behind a backend, outside DIRECT,
# in a project that says how it runs. Otherwise the plan says that nobody used the application.
behavior = [{"dimension": "BEHAVIORAL", "evidence": "x"}]
probe = lambda *args, **more: route.required_gates(*args, **more)["probe"]
assert probe("IMPLEMENTATION", ["BACKEND"], behavior, "SPEC", True, runnable=True)[0] == "REQUIRED"
assert probe("IMPLEMENTATION", ["FULL_STACK"], behavior, "DESIGN", False, runnable=True)[0] == "REQUIRED"
state, reason, _ = probe("IMPLEMENTATION", ["BACKEND"], behavior, "SPEC", True)
assert state == "NOT_TRIGGERED" and reason.startswith("Nobody used the running application"), reason
assert probe("IMPLEMENTATION", ["BACKEND"], behavior, "DIRECT", True, runnable=True)[0] == "NOT_TRIGGERED"
assert probe("IMPLEMENTATION", ["BACKEND"], [{"dimension": "SECURITY", "evidence": "x"}], "SPEC", True, runnable=True)[0] == "NOT_TRIGGERED"
assert probe("IMPLEMENTATION", ["FRONTEND"], behavior, "SPEC", True, runnable=True)[0] == "NOT_APPLICABLE"
assert probe("IMPLEMENTATION", ["BACKEND", "TEST_ONLY"], behavior, "SPEC", True, runnable=True)[0] == "NOT_APPLICABLE"
assert probe("DISCOVERY", ["BACKEND"], behavior, "NONE", True, runnable=True)[0] == "NOT_APPLICABLE"
states = {agent: state for agent, (state, _, _) in route.required_gates("IMPLEMENTATION", ["BACKEND"], behavior, "DESIGN", False, runnable=True).items()}
deps = route.dependencies(states)
assert set(deps["probe"]) == {"backend-code-review", "qa"} and "probe" in deps["detail-analyst"] and "probe" in deps["reviewer"], deps
# Only a runtime with a program that starts the application routes it, and a plan written before the gate existed is still valid.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / ".harness").mkdir()
    (project / ".harness/project.yaml").write_text('run:\n  confirmed: true\n  command: "serve {port}"\n')
    (project / "app.py").write_text("a = 1\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    (project / "app.py").write_text("a = 2\n")
    planned = lambda runtime: run("plan", "--runtime", runtime, "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
                                  "--trigger", "DATA_INTEGRITY=x", cwd=project).stdout
    required = lambda runtime: [line.split()[1] for line in planned(runtime).splitlines() if line.strip().startswith("REQUIRED")]
    assert "probe" in required("claude") and "probe" not in required("codex")
    plan_path = project / ".harness/runtime/claude/routing-plan.yaml"
    (project / ".harness/project.yaml").write_text('run:\n  confirmed: false\n  command: "serve {port}"\n')
    git(project, "commit", "-q", "-am", "not confirmed")
    planned("claude")
    old = route.parse(plan_path.read_text())
    assert [e["applicability"] for e in old["agents"] if e["agent"] == "probe"] == ["NOT_TRIGGERED"] and not route.validate(old)
    old["agents"] = [e for e in old["agents"] if e["agent"] != "probe"]
    del old["runnable"]
    old["plan_digest"] = route.digest_of(old)
    assert not route.validate(old), route.validate(old)

# The guardrail table in the README is the one the router prints.
table = run("guardrails").stdout.strip()
assert all(phase in table for phase in ("ANY", "SPECIFY", "BUILD", "REVIEW", "RELEASE", "OPERATE")), table
assert table in (ROOT / "README.md").read_text(encoding="utf-8"), "README guardrail table differs from `route.py guardrails`"

# The lane is decided before any code exists, from the triggers and never from the size of the work.
def lane_of(mode, *triggers):
    arguments = [a for trigger in triggers for a in ("--trigger", f"{trigger}=evidence")]
    return run("lane", "--work-mode", mode, *arguments).stdout.splitlines()[0]

assert lane_of("IMPLEMENTATION") == "lane: DIRECT"
assert lane_of("REMEDIATION") == "lane: DIRECT"
assert lane_of("IMPLEMENTATION", "BEHAVIORAL") == "lane: SPEC"
assert lane_of("IMPLEMENTATION", "USER_IMPACT", "PERFORMANCE") == "lane: SPEC"
assert lane_of("IMPLEMENTATION", "BEHAVIORAL", "SECURITY") == "lane: DESIGN"
assert lane_of("IMPLEMENTATION", "DATA_INTEGRITY") == "lane: DESIGN"
assert lane_of("MIGRATION") == "lane: DESIGN"
assert lane_of("REVIEW_ONLY", "SECURITY") == "lane: NONE"

# The model tier follows the gate's job and the lane: nothing is saved on a risky change or on the gates that judge risk.
for agent in route.AGENTS:
    assert route.tier(agent, "DESIGN") == ("standard" if agent == "validator" else "deep"), agent
    assert route.tier(agent, "DIRECT") == route.tier(agent, "SPEC"), agent
assert route.tier("validator", "SPEC") == "fast" and route.tier("qa", "SPEC") == "standard"
assert all(route.tier(agent, "DIRECT") == "deep" for agent in route.DEEP_AGENTS)
assert set(route.DEEP_AGENTS) <= set(route.AGENTS)

with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    plan_args = ("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND")
    out = run(*plan_args, "--trigger", "BEHAVIORAL=x", cwd=project).stdout
    # With no models file every gate runs on the session's model, and the plan still records the tier.
    assert "validator" in out and "[fast]" in out and "[deep]" in out and "models:" not in out, out
    plan_file = project / ".harness/runtime/claude/routing-plan.yaml"
    written = yaml.safe_load(plan_file.read_text())
    tiers = {e["agent"]: e["model_tier"] for e in written["agents"]}
    assert tiers["validator"] == "fast" and tiers["qa"] == "standard" and tiers["reviewer"] == "deep", tiers
    plan_file.write_text(plan_file.read_text().replace('model_tier: "deep"', 'model_tier: "fast"'))
    assert "ROUTING PLAN: FAIL" in run("check", str(plan_file), expect=1).stdout  # a tier edited by hand invalidates the plan
    # The project's file maps tiers to models for its runtime; an empty value and another runtime's section change nothing.
    (project / ".harness/models.yaml").write_text(
        "# comment\nclaude:\n  fast: haiku   # cheap\n  standard: \"sonnet\"\n  deep: \"\"\nopencode:\n  deep: other/model\n  fast: x\n")
    assert route.configured_models(project, "claude") == {"fast": "haiku", "standard": "sonnet"}
    assert route.configured_models(project, "opencode") == {"deep": "other/model", "fast": "x"}
    assert route.configured_models(project, "cursor") == {}
    out = run(*plan_args, "--trigger", "BEHAVIORAL=x", cwd=project).stdout
    assert "[fast: haiku]" in out and "[standard: sonnet]" in out and "[deep]" in out, out
    assert out.rstrip().endswith("next: run validator\nmodels: launch validator=haiku"), out
    assert route.gate_models(project, "claude") == {"validator": "haiku", "backend-code-review": "sonnet", "qa": "sonnet"}, route.gate_models(project, "claude")
    # The same gates on a change in the DESIGN lane move up a tier.
    out = run(*plan_args, "--trigger", "DATA_INTEGRITY=x", cwd=project).stdout
    assert "[standard: sonnet]" in out and "[fast" not in out and out.count("[deep]") >= 3, out
    assert route.gate_models(project, "claude") == {"validator": "sonnet"}, route.gate_models(project, "claude")
# What separates SPEC from DESIGN is whether the change can be taken back, and a risky one cannot until someone says how.
UNDO = "revert the commit; the new column stays and nothing reads it"
undoable = lambda *extra: run("lane", "--work-mode", "IMPLEMENTATION", "--trigger", "SECURITY=x", "--trigger", "MIGRATION=x", *extra).stdout
assert undoable().startswith("lane: DESIGN") and "undo: if none of these is true" in undoable() and route.HARD_TO_UNDO["ACCESS"] in undoable()
assert "spec: write docs/specs/<short-name>.md" in undoable() and "--lane DESIGN" in undoable()
assert undoable("--undo", UNDO).startswith("lane: SPEC\nwhy: trigger SECURITY, MIGRATION, and it can be undone: revert the commit")
assert "--rollout" in undoable("--undo", UNDO)  # lighter before building, not at the release
run("lane", "--work-mode", "IMPLEMENTATION", "--trigger", "SECURITY=x", "--undo", "revert it", expect=2)
assert run("lane", "--work-mode", "MIGRATION", "--undo", UNDO).stdout.startswith("lane: DESIGN")
assert all(f"{name}: {text}" in run("vocabulary").stdout for name, text in route.HARD_TO_UNDO.items())

# The changed files are checked against that statement.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    destroys = {
        "migrations/0001_a.sql": "ALTER TABLE a DROP COLUMN b;", "db/migrations/2.sql": "create table n(x);\ninsert into n select x from a;\ndrop table a;",
        "migrations/3.sql": "UPDATE a SET b = b * 100;", "migrations/4.sql": "DELETE FROM a WHERE b IS NULL;",
        "app/alembic/versions/5.py": "def upgrade():\n    op.drop_column('a', 'b')\n\ndef downgrade():\n    pass\n",
        "migrations/6.js": "exports.up = k => k.schema.dropTable('a')\nexports.down = k => null\n",
        "app/migrations/0007_x.py": "operations = [migrations.RemoveField('a', 'b')]",
        "migrations/8.sql": "ALTER TABLE a ALTER COLUMN b TYPE bigint;",
    }
    keeps = {
        "migrations/0001_a.sql": "-- DROP TABLE was considered\nALTER TABLE a ADD COLUMN b INTEGER NOT NULL DEFAULT 30;\n/* UPDATE a SET b = 1 */\nDROP INDEX i;",
        "migrations/undo/0001_a.sql": "DROP TABLE a;", "migrations/2.down.sql": "DROP TABLE a;",
        "app/alembic/versions/5.py": "def upgrade():\n    op.add_column('a', 'b')\n\ndef downgrade():\n    op.drop_column('a', 'b')\n",
        "migrations/6.js": "exports.up = k => k.schema.createTable('a')\nexports.down = k => k.schema.dropTable('a')\n",
        "migrations/9.sql": "-- +goose Up\nCREATE TABLE a (b REFERENCES c ON UPDATE CASCADE);\nINSERT INTO a VALUES (1) ON CONFLICT DO UPDATE SET b = 2;\n-- +goose Down\nDROP TABLE a;",
        "src/repository.py": "db.execute('DELETE FROM a')",
    }
    for files, found in ((destroys, True), (keeps, False)):
        for name, text in files.items():
            (project / name).parent.mkdir(parents=True, exist_ok=True)
            (project / name).write_text(text)
            assert bool(route.irreversible(project, [name], [])) is found, (name, route.irreversible(project, [name], []))
    secure = [{"dimension": "SECURITY", "evidence": "x"}]
    for path, found in (("src/auth/session.py", True), ("src/permissions.ts", True), ("src/authors/list.py", False),
                        ("tests/auth/test_session.py", False), ("docs/auth/notes.md", False), ("src/export.py", False)):
        assert bool(route.irreversible(project, [path], secure)) is found, path
    assert route.irreversible(project, ["src/auth/session.py"], []) == []

# A lighter lane keeps every gate that judges the code or a declared risk, and the plan says why each of the others is not there.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / ".harness").mkdir()
    (project / ".harness/.gitignore").write_text("runtime/\n")
    (project / "docs").mkdir()
    (project / "docs/spec.md").write_text("# Spec\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    (project / "migrations").mkdir()
    (project / "migrations/1.sql").write_text("ALTER TABLE a ADD COLUMN note TEXT;\n")
    plan_file = project / ".harness/runtime/claude/routing-plan.yaml"

    def plan(*extra):
        out = run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x",
                  "--trigger", "SECURITY=x", "--behavior-source", "docs/spec.md", *extra, cwd=project).stdout
        assert "ROUTING PLAN: PASS" in run("check", str(plan_file)).stdout
        return out, [e["agent"] for e in yaml.safe_load(plan_file.read_text())["agents"] if e["applicability"] == "REQUIRED"]

    out, gates = plan()
    assert "Lane: DESIGN" in out and gates == ["validator", "backend-code-review", "backend-architecture-review", "qa", "security",
                                               "infrastructure", "detail-analyst", "reviewer"], (out, gates)
    out, gates = plan("--undo", UNDO)
    assert "Lane: SPEC" in out and gates == ["validator", "backend-code-review", "qa", "security", "reviewer"], (out, gates)
    # A declared infrastructure or architecture risk is still judged.
    assert {"infrastructure", "backend-architecture-review"} <= set(plan("--undo", UNDO, "--trigger", "INFRASTRUCTURE=x", "--trigger", "ARCHITECTURE=x")[1])
    (project / "migrations/1.sql").write_text("ALTER TABLE a DROP COLUMN note;\n")
    out, gates = plan("--undo", UNDO)
    assert "Lane: DESIGN (reverting the commit does not undo it: migrations/1.sql changes or removes stored data" in out, out
    assert "detail-analyst" in gates and "no person approved docs/spec.md" in out, out
    (project / "migrations/1.sql").write_text("ALTER TABLE a ADD COLUMN note TEXT;\n")
    plan("--undo", UNDO)
    # Claiming it by hand in the plan invalidates the plan.
    plan_file.write_text(plan_file.read_text().replace(UNDO, "something else entirely, written by hand"))
    assert "ROUTING PLAN: FAIL" in run("check", str(plan_file), expect=1).stdout
    _, gates = plan("--undo", UNDO)
    for agent in gates:
        report = project / f".harness/runtime/claude/artifacts/{agent}-report.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("fine\n")
        run("gate", "--runtime", "claude", "--agent", agent, "--decision", "PASS", "--report", str(report), cwd=project)
    out = run("ready", "--runtime", "claude", cwd=project).stdout
    assert out.startswith("PRE_PR_PASS\n") and f"note: reviewed as a change that can be undone: {UNDO}" in out, out

# What a reviewer finds: an entry of the list raises the lane, an imprecise sentence does not, and a risk waits for a person.
SPEC = """# Export

## Problem
Staff need the data.

## Behavior
- AC-1: a file is downloaded.

## Out of scope
- A limit on the range.

## Slices
1. The file (AC-1).

## Open questions
None.
"""
DESIGN = "## Design\n" + "One endpoint that reads and writes nothing; a queue was rejected because the file is small. " * 2 + "\n\n## Slices"
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    (project / ".harness").mkdir()
    (project / ".harness/.gitignore").write_text("runtime/\n")
    (project / "docs").mkdir()
    (project / "src").mkdir()
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    written, code = project / "docs/spec.md", project / "src/export.py"
    written.write_text(SPEC)
    code.write_text("rows = 1\n")

    def plan(*extra):
        return run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x",
                   "--trigger", "SECURITY=x", "--behavior-source", "docs/spec.md", *extra, cwd=project).stdout

    def gate(agent, decision="PASS", *extra, expect=0):
        report = project / f".harness/runtime/claude/artifacts/{agent}-report.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("read\n")
        return run("gate", "--runtime", "claude", "--agent", agent, "--decision", decision, "--report", str(report), *extra,
                   cwd=project, expect=expect)

    def ready(expect=0):
        return run("ready", "--runtime", "claude", cwd=project, expect=expect).stdout

    def approve(lane):
        subprocess.run([sys.executable, str(ROUTE.parent / "spec.py"), "approve", "docs/spec.md", "--lane", lane],
                       cwd=project, check=True, capture_output=True)

    assert "Lane: SPEC" in plan("--undo", UNDO)
    for agent in ("validator", "backend-code-review", "qa", "security"):
        gate(agent)
    # A corrected sentence keeps the lane and every result.
    out = plan("--undo", "revert the commit; files already downloaded stay with the staff")
    assert "Lane: SPEC" in out and "next: run reviewer" in out, out
    gate("reviewer")
    assert ready().startswith("PRE_PR_PASS\n")
    # A risk the specification leaves out waits for a person, also when the gate passes.
    gate("security", "PASS", "--risk", "no limit on the range: a ten-year export holds the whole file in memory")
    out = ready()
    assert out.startswith("PRE_PR_PASS_WITH_CONDITIONS\n") and "condition: security-1, a risk the specification leaves out: no limit" in out, out
    run("accept", "--runtime", "claude", "--risk", "security-2", cwd=project, expect=2)
    assert "accepted: no limit on the range" in run("accept", "--runtime", "claude", "--risk", "security-1", cwd=project).stdout
    out = ready()
    assert out.startswith("PRE_PR_PASS\n") and "note: risk accepted by a person: no limit on the range" in out, out
    # Reviewer says which reports are one risk: one question, with every text, and one answer.
    gate("qa", "PASS", "--risk", "the range has no end")
    gate("security", "PASS", "--risk", "no cap on the dates", "--risk", "nobody knows who exported")
    assert "is for reviewer" in gate("qa", "PASS", "--same-risk", "security-1,qa-1", expect=2).stderr
    for wrong in (["security-1"], ["security-1,qa-7"], ["security-1,qa-1", "qa-1,security-2"]):
        gate("reviewer", "PASS", *[a for group in wrong for a in ("--same-risk", group)], expect=2)
    gate("reviewer", "PASS", "--same-risk", "security-1,qa-1")
    out = ready()
    assert out.count("condition:") == 2 and "security-1, a risk the specification leaves out: no cap on the dates | qa-1 says: the range has no end |" in out, out
    out = run("accept", "--runtime", "claude", "--risk", "qa-1", cwd=project).stdout
    assert "no cap on the dates (security)" in out and "the range has no end (qa)" in out and "nobody knows" not in out, out
    assert ready().count("condition:") == 1
    gate("qa", "PASS", "--risk", "something else entirely")  # a new text is a new question, whatever was grouped before
    assert "condition: qa-1, a risk the specification leaves out: something else entirely | a person" in ready()
    gate("qa")
    gate("security", "PASS", "--risk", "another risk")  # accepting one risk accepts no other
    assert "condition: security-1, a risk the specification leaves out: another risk" in ready()
    # An entry of the list has to be named; then no sentence outweighs it and the change cannot pass as SPEC.
    assert "OUTSIDE: " in gate("security", "PASS", "--hard-to-undo", "it feels risky", expect=2).stderr
    out = gate("security", "PASS", "--hard-to-undo", "OUTSIDE=it emails every customer").stdout
    assert "next: reverting the commit does not undo this change: it emails every customer (security: OUTSIDE)" in out, out
    assert "blocker: reverting the commit does not undo this change" in ready(expect=1)
    out = plan("--undo", UNDO)
    assert "Lane: DESIGN (reverting the commit does not undo it: it emails every customer (security: OUTSIDE))" in out, out
    # The design is added and approved; the code is the same, so the gates that judge it are not run again.
    written.write_text(SPEC.replace("## Slices", DESIGN))
    approve("DESIGN")
    out = plan("--undo", UNDO)
    assert "Lane: DESIGN" in out and "Kept, the edit touched nothing they judge: backend-code-review, qa, security" in out, out
    assert "next: run validator" in out and "run detail-analyst" in gate("validator").stdout
    gate("detail-analyst")
    gate("reviewer")
    out = ready()
    assert out.startswith("PRE_PR_PASS\n") and "note: qa judged an earlier version" in out, out
    # A criterion, what is out of scope, or the code: any of them is judged again.
    for edit in (lambda: written.write_text(written.read_text().replace("is downloaded", "is emailed")),
                 lambda: written.write_text(written.read_text().replace("A limit on", "No limit on")),
                 lambda: code.write_text("rows = 2\n")):
        edit()
        assert "Kept" not in plan("--undo", UNDO)
        for agent in ("validator", "backend-code-review", "qa"):
            gate(agent)
        gate("security", "PASS", "--hard-to-undo", "OUTSIDE=it emails every customer")
    # A gate the new lane puts on another model runs again.
    (project / ".harness/models.yaml").write_text("claude:\n  standard: sonnet\n  deep: opus\n")
    git(project, "add", "-A")
    gate("security")  # it takes its finding back
    assert "Lane: SPEC" in plan("--undo", UNDO)
    for agent in ("validator", "backend-code-review", "qa"):
        gate(agent)
    gate("security", "PASS", "--hard-to-undo", "OUTSIDE=it emails every customer")
    written.write_text(written.read_text() + "\n")
    written.write_text(written.read_text().replace("1. The file", "1. The whole file"))
    out = plan("--undo", UNDO)
    assert "Kept, the edit touched nothing they judge: security\n" in out and "next: run validator" in out, out

    # Risks the specification lists itself: in SPEC nobody had to approve it, so they wait for a person.
    gate("security")
    written.write_text(SPEC.replace("## Slices", "## Accepted risks\n- No limit on the range: a long export is slow.\n\n## Slices"))
    plan("--undo", UNDO)
    for agent in ("validator", "backend-code-review", "qa", "security", "reviewer"):
        gate(agent)
    out = ready()
    assert "condition: docs/spec.md accepts 1 risk no person has approved: No limit on the range: a long export is slow." in out, out
    approve("SPEC")
    assert ready().startswith("PRE_PR_PASS\n")

# After a review, a sentence for people costs the gates that read it. Decided from the paths and sections edited.
ROLLOUT = "## Rollout\n" + "Stop the service, back up the file, run the migration, start it again; undo by restoring the backup. " * 2 + "\n\n## Slices"
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp)
    git(project, "init", "-q", "-b", "main")
    for folder in (".harness", "docs", "src"):
        (project / folder).mkdir()
    (project / ".harness/.gitignore").write_text("runtime/\n")
    (project / "README.md").write_text("# Product\n")
    (project / "docs/conventions.md").write_text("# Conventions\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    written = project / "docs/spec.md"
    written.write_text(SPEC.replace("## Slices", DESIGN.replace("## Slices", ROLLOUT)))
    (project / "src/export.py").write_text("rows = 1\n")
    (project / "docs/guide.md").write_text("How to export.\n")
    subprocess.run([sys.executable, str(ROUTE.parent / "spec.py"), "approve", "docs/spec.md"], cwd=project, check=True, capture_output=True)

    def plan(*extra):
        return run("plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x",
                   "--trigger", "ARCHITECTURE=x", "--behavior-source", "docs/spec.md", *extra, cwd=project).stdout

    def review(*agents):
        for agent in agents:
            report = project / f".harness/runtime/claude/artifacts/{agent}-report.md"
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text("read\n")
            run("gate", "--runtime", "claude", "--agent", agent, "--decision", "PASS", "--report", str(report), cwd=project)

    CODE = "backend-code-review, backend-architecture-review, qa"
    ALL = ("validator", "backend-code-review", "backend-architecture-review", "qa", "detail-analyst", "reviewer")
    assert "Lane: DESIGN" in plan()
    review(*ALL)
    edits = {  # what is edited: which of the three gates that judge code keep their result
        "README.md": CODE, "docs/guide.md": CODE, "docs/CHANGELOG.md": CODE,
        "docs/conventions.md": "", "src/export.py": "", "src/notes.md": "", "docs/diagram.svg": "",
    }
    for path, kept in edits.items():
        (project / path).write_text(f"edited {path}\n")
        out = plan()
        assert (f"Kept, the edit touched nothing they judge: {kept}\n" in out) if kept else ("Kept" not in out), (path, out)
        assert "next: run validator" in out  # the gates that read everything always judge the new version
        review(*ALL)
    # The design is what an architecture review judges; the rollout belongs to Infrastructure, when it is in the plan.
    written.write_text(written.read_text().replace("a queue was rejected", "a job was rejected"))
    assert "Kept, the edit touched nothing they judge: backend-code-review, qa\n" in plan()
    review(*ALL)
    written.write_text(written.read_text().replace("undo by restoring", "go back by restoring"))
    out = plan()
    assert "Kept" not in out, out
    out = plan("--trigger", "INFRASTRUCTURE=x")
    review(*ALL, "infrastructure")
    written.write_text(written.read_text().replace("go back by restoring", "undo it by restoring"))
    out = plan("--trigger", "INFRASTRUCTURE=x")
    assert f"Kept, the edit touched nothing they judge: {CODE}\n" in out and "next: run validator" in out, out
    review("validator")
    assert "next: run infrastructure\n" in run("next", "--runtime", "claude", cwd=project).stdout

assert "spec.py check" in run("lane", "--work-mode", "IMPLEMENTATION", "--trigger", "BEHAVIORAL=x").stdout
assert "spec.py" not in run("lane", "--work-mode", "IMPLEMENTATION").stdout
run("lane", "--work-mode", "IMPLEMENTATION", "--trigger", "BEHAVIORAL", expect=2)  # a trigger needs evidence
run("lane", "--work-mode", "NOPE", expect=2)
print("ROUTER TESTS: PASS")
