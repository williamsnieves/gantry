"""The program that runs the review, against a stand-in for Claude Code. Run: python3 tests/test_review.py"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "distribution/core/.harness/bin"
sys.path.insert(0, str(BIN))
import review  # noqa: E402

# Answers as `answers/<agent>.json` says, one entry per launch and the last one from then on; by default every gate passes.
FAKE = '''#!/usr/bin/env python3
import json, os, sys, time, urllib.request
from pathlib import Path
home, args = Path(os.environ["FAKE_HOME"]), sys.argv[1:]
agent, prompt = args[args.index("--agent") + 1], sys.stdin.read()
calls = home / "calls"; calls.mkdir(exist_ok=True)
number = len(list(calls.glob(agent + ".*.json"))) + 1
(calls / f"{agent}.{number}.json").write_text(json.dumps(
    {"args": args, "prompt": prompt, "pid": os.getpid(), "ttl": os.environ.get("CLAUDE_CODE_PROMPT_CACHE_TTL"), "at": time.time(),
     "probe": os.environ.get("GANTRY_PROBE_URL")}))
try:
    answers = json.loads((home / "answers" / f"{agent}.json").read_text())
except OSError:
    answers = [{}]
answer = answers[min(number, len(answers)) - 1]
for path in answer.get("requests", []):
    try:
        urllib.request.urlopen(os.environ["GANTRY_PROBE_URL"] + path).read()
    except urllib.error.HTTPError:
        pass
if "touch" in answer:
    Path(answer["touch"]).write_text("edited meanwhile\\n")
time.sleep(answer.get("sleep", 0))
if "crash" in answer:
    print(answer["crash"], file=sys.stderr); sys.exit(1)
verdict = {"decision": "PASS", **answer.get("verdict", {})}
text = answer.get("text", f"# {agent}\\n\\nRead it all.\\n\\n```json\\n{json.dumps(verdict)}\\n```")
print(json.dumps({"result": text, "total_cost_usd": answer.get("cost", 0.25), "num_turns": 3,
                  "is_error": "subtype" in answer, "subtype": answer.get("subtype", "success")}))
'''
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
UNDO = "--undo=revert the commit; nothing is stored and nothing is sent"


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


class Project:
    def __init__(self, checks="true", run="", before=None, added=None):
        self.root = Path(tempfile.mkdtemp(prefix="gantry-review-"))
        self.home = Path(tempfile.mkdtemp(prefix="gantry-fake-"))
        for folder in (".harness", "docs", "src"):
            (self.root / folder).mkdir()
        (self.root / ".harness/.gitignore").write_text("runtime/\n")
        (self.root / ".harness/project.yaml").write_text(f'checks:\n  test:\n    command: "{checks}"\n' + run)
        (self.root / "src/old.py").write_text("kept = 1\n")
        self.write(before)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")
        git(self.root, "checkout", "-q", "-b", "feature")
        (self.root / "docs/spec.md").write_text(SPEC)
        (self.root / "src/export.py").write_text("rows = 'first version'\n")
        self.write(added)
        (self.home / "answers").mkdir()
        (self.home / "bin").mkdir()
        (self.home / "bin/claude").write_text(FAKE.replace("/usr/bin/env python3", sys.executable))
        (self.home / "bin/claude").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.home / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_HOME": str(self.home)}
        self.env.pop("CLAUDE_CODE_PROMPT_CACHE_TTL", None)
        self.state = self.root / ".harness/runtime/claude"

    def write(self, files):
        for name, text in (files or {}).items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)

    def answer(self, agent, *answers):
        (self.home / "answers" / f"{agent}.json").write_text(json.dumps(answers))

    def command(self, *args):
        return [sys.executable, str(BIN / "review.py"), "run", "--runtime", "claude", *args]

    def review(self, *args, expect=0):
        proc = subprocess.run(self.command(*args), cwd=self.root, env=self.env, capture_output=True, text=True)
        assert proc.returncode == expect, (args, proc.returncode, proc.stdout, proc.stderr)
        return proc.stdout + (proc.stderr if expect == 2 else "")

    def first(self, *extra, expect=0):
        return self.review("--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=an export",
                           "--trigger", "SECURITY=patient names", "--behavior-source", "docs/spec.md", *extra, expect=expect)

    def calls(self, agent=None):
        found = [json.loads(p.read_text()) | {"agent": p.name.split(".")[0]} for p in (self.home / "calls").glob("*.json")] \
            if (self.home / "calls").exists() else []
        return sorted((c for c in found if agent in (None, c["agent"])), key=lambda c: c["at"])

    def tool(self, name, *args):
        proc = subprocess.run([sys.executable, str(BIN / name), *args], cwd=self.root, capture_output=True, text=True)
        return proc.stdout


# A change that passes: one command, every gate of the plan, in order, with what it needs and nothing it could do harm with.
project = Project()
index = (project.root / ".git/index").read_bytes()
project.answer("security", {"verdict": {"risks": ["no limit on the range: a long export holds it all in memory"], "findings": ["src/export.py:1 could be clearer"]}})
out = project.first(UNDO)
assert out.startswith("REVIEW: READY\n") and "PRE_PR_PASS_WITH_CONDITIONS" in out, out
assert "condition: security-1, a risk the specification leaves out: no limit on the range" in out
assert "finding: security: src/export.py:1 could be clearer" in out and "spent: $1.00 in this run" in out, out
assert (project.root / ".git/index").read_bytes() == index  # the user's staging area is theirs
ran = project.calls()
assert sorted(c["agent"] for c in ran[:3]) == ["backend-code-review", "qa", "security"] and [c["agent"] for c in ran[3:]] == ["reviewer"], ran
call = project.calls("security")[0]
assert "Write" in call["args"][call["args"].index("--disallowedTools"):] and "--strict-mcp-config" in call["args"] and call["ttl"] == "5m"
assert not any(a.startswith("Bash") for a in call["args"])
assert "+rows = 'first version'" in call["prompt"] and "AC-1: a file is downloaded" in call["prompt"]  # an untracked file is in the diff
assert "not approved by a person, which this lane does not need" in call["prompt"] and '"hard_to_undo": {}' in call["prompt"] and "nothing is stored and nothing is sent" in call["prompt"] and "CHECKS: PASS" in call["prompt"]
assert call["prompt"].count("AC-1: a file is downloaded") == 1  # the new specification is given once
assert "gate-report" not in call["prompt"] and "security: PASS" in project.calls("reviewer")[0]["prompt"]
assert (project.state / "artifacts/security-report.md").read_text() == "# security\n\nRead it all.\n"  # the report, without the verdict
log = [json.loads(line) for line in next((project.state / "history").glob("*/log.jsonl")).read_text().splitlines()]
assert [e["cost_usd"] for e in log if e["event"] == "launch"] == [0.25] * 4, log
# Nothing is stale, so running it again launches nothing.
assert project.review().startswith("REVIEW: READY\n") and len(project.calls()) == 4

# One risk that two gates report is asked once; a gate whose only condition is that risk has passed.
project = Project()
project.answer("security", {"verdict": {"decision": "PASS_WITH_CONDITIONS", "risks": ["no cap"]}})
project.answer("qa", {"verdict": {"risks": ["the range has no end"]}})
project.answer("reviewer", {"verdict": {"decision": "PASS_WITH_CONDITIONS", "same_risk": [["security-1", "qa-1"], "qa-1,qa-9"]}})
out = project.first(UNDO)
assert "gate: security PASS (" in out and out.count("condition:") == 1 and "security-1, a risk" in out and "qa-1 says: the range has no end" in out, out
assert "- qa-1: the range has no end" in project.calls("reviewer")[0]["prompt"] and "same_risk" not in project.calls("qa")[0]["prompt"]

project = Project()  # with nothing recorded by the others, its conditions are missing
project.answer("reviewer", {"verdict": {"decision": "PASS_WITH_CONDITIONS"}})
assert "reviewer has no result: it passed with conditions and named none" in project.first(UNDO, expect=1)

# A gate that does not pass stops the review; after the fix it sees its report and only what was edited.
project = Project()
project.answer("backend-code-review", {"verdict": {"decision": "CHANGES_REQUIRED", "findings": ["src/export.py:1 leaks"]}}, {})
out = project.first(UNDO, expect=1)
assert out.startswith("REVIEW: CHANGES_REQUIRED\n") and "finding: backend-code-review: src/export.py:1 leaks" in out, out
assert "not run: reviewer" in out and not project.calls("reviewer")
(project.root / "src/export.py").write_text("rows = 'second version'\n")
out = project.review("--keep", "qa=no test and no criterion was edited")
assert out.startswith("REVIEW: READY\n") and "note: qa judged an earlier version" in out, out
assert len(project.calls("qa")) == 1 and len(project.calls("security")) == 2
again = project.calls("backend-code-review")[1]["prompt"]
assert "<your-earlier-report>" in again and "-rows = 'first version'\n+rows = 'second version'" in again, again
assert "--keep needs a reason" in project.review("--keep", "qa", expect=2)

# A mutant the tests did not notice, left on purpose, is put to QA: it can tell an equivalent change from a missing test.
project = Project()
(project.root / ".harness/harness.config.yaml").write_text("pre_pr:\n  mutation: true\n")
(project.root / "src/export.py").write_text("def more(a, b):\n    return a >= b\n")
assert "the tests pass with src/export.py:2 `>=` changed to `>`" in project.first(UNDO, expect=1) and not project.calls()
project.first(UNDO, "--leave-survivors")
assert "<mutants-the-tests-did-not-notice>\nsrc/export.py:2 `>=` changed to `>`" in project.calls("qa")[0]["prompt"]
assert "mutants-the-tests" not in project.calls("security")[0]["prompt"]

# The checks go first, and a failing one launches nothing.
project = Project(checks="false")
out = project.first(UNDO, expect=1)
assert out.startswith("REVIEW: CHECKS_FAILED\n") and "FAIL (exit 1)" in out and not project.calls(), out
# So does a secret: the diff is sent to every gate.
project = Project()
(project.root / "src/export.py").write_text("key = 'AKIA" + "Q3EGRTZ7WKLMNB2X'\n")
out = project.first(UNDO, expect=1)
assert out.startswith("REVIEW: BLOCKED\n") and "looks like a secret" in out and not project.calls(), out

# A design waits for a person: the program neither approves it nor reviews it before.
project = Project()
(project.root / "docs/spec.md").write_text(SPEC.replace("## Slices", DESIGN))
out = project.first(expect=1)
assert out.startswith("REVIEW: NEEDS_PERSON\n") and "no person approved docs/spec.md" in out and not project.calls(), out
project.tool("spec.py", "approve", "docs/spec.md")
project.answer("qa", {"verdict": {"hard_to_undo": {"NEW_DATA": "the previous version would misread it"}}})
out = project.review()
assert out.startswith("REVIEW: READY\n") and "approved by a person as it is now" in project.calls("qa")[0]["prompt"], out
assert "hard_to_undo" not in project.calls("qa")[0]["prompt"] and "hard_to_undo" not in (project.state / "gates.json").read_text()  # already DESIGN
assert [c["agent"] for c in project.calls()][0] == "validator" and [c["agent"] for c in project.calls()][-2:] == ["detail-analyst", "reviewer"]
assert "Bash(python3 .harness/bin/check.py status)" in project.calls("validator")[0]["args"]

# An entry of the list raises the lane, and then a person has to approve; a risk outside a gate's scope adds the gate that owns it.
project = Project()
project.answer("security", {"verdict": {"hard_to_undo": {"OUTSIDE": "it emails every customer"}}})
out = project.first(UNDO, expect=1)
assert out.startswith("REVIEW: NEEDS_PERSON\n") and "it emails every customer (security: OUTSIDE)" in out and not project.calls("reviewer"), out
project = Project()
project.answer("qa", {"verdict": {"triggers": {"PERFORMANCE": "a query for each row", "VIBES": "it smells"}}})
out = project.first(UNDO)
assert len(project.calls("performance")) == 1 and "a person judges a risk reported as VIBES: it smells" in out, out
assert "a query for each row" in project.calls("performance")[0]["prompt"]
(project.root / "src/export.py").write_text("rows = 'second version'\n")
project.answer("qa", {})
project.first(UNDO)  # classified again without it, and it is still judged
assert len(project.calls("performance")) == 2

# No result is never a pass, and the next run launches only what is missing.
for broken, why in (({"crash": "no credit"}, "exit 1: no credit"), ({"text": "Looks fine to me."}, "ended without its verdict"),
                    ({"subtype": "error_max_budget_usd"}, "stopped early (error_max_budget_usd)"),
                    ({"verdict": {"decision": "LGTM"}}, "its decision is 'LGTM'"), ({"verdict": {"decision": "PASS_WITH_CONDITIONS"}}, "named none"),
                    ({"verdict": {"hard_to_undo": {"FEELING": "x"}}}, "not an entry")):
    project = Project()
    project.answer("qa", broken, {})
    out = project.first(UNDO, expect=1)
    assert out.startswith("REVIEW: INCOMPLETE\n") and f"qa has no result: " in out and why in out and "gate: qa NO RESULT" in out, (why, out)
    assert project.review().startswith("REVIEW: READY\n") and len(project.calls("qa")) == 2 and len(project.calls("security")) == 1
project = Project()
project.answer("qa", {"sleep": 30})
out = project.first(UNDO, "--timeout", "2", expect=1)
assert "qa has no result: it did not finish in 2 s" in out, out

# An edit during the review voids what it found, and the budget stops the next stage.
project = Project()
project.answer("qa", {"touch": "src/export.py"})
out = project.first(UNDO, expect=1)
assert "REVIEW: INCOMPLETE" in out and "edited while it was being reviewed" in out, out
assert json.loads((project.state / "gates.json").read_text())["gates"] == {} and (project.state / "artifacts/qa-unrecorded.md").exists()
project = Project()
out = project.first(UNDO, "--max-usd", "0.7", expect=1)
assert "the budget of $0.70 is spent" in out and not project.calls("reviewer"), out
assert project.review().startswith("REVIEW: READY\n") and len(project.calls()) == 4

# Stopping it stops its gates; two at once are refused; a lock left behind by a killed run is not an obstacle.
project = Project()
project.answer("qa", {"sleep": 60})
running = subprocess.Popen(project.command("--work-mode", "IMPLEMENTATION", "--scope", "BACKEND", "--trigger", "BEHAVIORAL=x"),
                           cwd=project.root, env=project.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
for _ in range(200):
    if project.calls("qa"):
        break
    time.sleep(0.1)
assert "already running" in project.first(UNDO, expect=2)
running.send_signal(signal.SIGTERM)
running.communicate(timeout=20)
time.sleep(0.5)
try:
    os.kill(project.calls("qa")[0]["pid"], 0)
    raise AssertionError("the gate outlived the review")
except ProcessLookupError:
    pass
assert not (project.state / "review.lock").exists()
(project.state / "review.lock").write_text(str(project.calls("qa")[0]["pid"]))
project.answer("qa", {})
assert project.review().startswith("REVIEW: READY\n")

# What it refuses to start.
project = Project()
assert "no classification yet" in project.review(expect=2)
other = subprocess.run([sys.executable, str(BIN / "review.py"), "run", "--runtime", "codex"], cwd=project.root, capture_output=True, text=True)
assert other.returncode == 2 and "harness-run skill" in other.stderr
# What was said about one change is not applied to the next.
project.first(UNDO)
git(project.root, "add", "-A")
git(project.root, "commit", "-q", "-m", "done")
git(project.root, "checkout", "-q", "main")
git(project.root, "merge", "-q", "feature")
git(project.root, "checkout", "-q", "-b", "next")
(project.root / "src/export.py").write_text("rows = 'third version'\n")
assert "no classification yet" in project.review(expect=2)

# The verdict is the last block; an earlier one is part of the report. A change too long to include is listed instead.
verdict, report = review.verdict_of('Example:\n```json\n{"a": 1}\n```\nFine.\n```json\n{"decision": "PASS", "conditions": ["look"]}\n```\n')
assert verdict["decision"] == "PASS_WITH_CONDITIONS" and '{"a": 1}' in report
project = Project()
(project.root / "src/big.txt").write_text("line of text\n" * 40_000)
(project.root / "src/latin.txt").write_bytes("café\n".encode("latin-1"))
project.first(UNDO)
assert "too long to include" in project.calls("qa")[0]["prompt"] and "src/big.txt" in project.calls("qa")[0]["prompt"]

# The Probe gate: the program starts the application the project describes, the gate is given the address of a recorder
# in front of it and may only send requests there, and the application is stopped when the stage ends.
SERVE = f"{sys.executable} -m http.server {{port}} --bind 127.0.0.1 --directory {{data}}"
SEED = f"""{sys.executable} -c "import os; open(os.environ['SEED'], 'w').write('seeded')" """.strip()


def run_block(command=SERVE, confirmed="true", seed=None):
    return (f"run:\n  confirmed: {confirmed}\n  command: {json.dumps(command)}\n  ready: \"/\"\n  setup: {json.dumps(SEED)}\n"
            + (f"  seed: {json.dumps(seed)}\n" if seed else "") +
            "  env:\n    SEED: \"{data}/seed.txt\"\n")


RUN = run_block()
project = Project(run=RUN)
project.answer("probe", {"requests": ["/seed.txt", "/missing"]})
out = project.first(UNDO)
assert out.startswith("REVIEW: READY\n") and "gate: probe PASS" in out, out
ran = [c["agent"] for c in project.calls()]
assert max(ran.index(a) for a in ("backend-code-review", "qa", "security")) < ran.index("probe") < ran.index("reviewer"), ran
call = project.calls("probe")[0]
assert "would show without this change" in call["prompt"], "the probe is told what to do with an earlier defect"
assert call["probe"].startswith("http://127.0.0.1:") and call["probe"] in call["prompt"] and "Bash(curl:*)" in call["args"], call["args"]
assert "create, delete, create again" in call["prompt"]
assert project.calls("qa")[0]["probe"] is None and not any(a.startswith("Bash") for a in project.calls("qa")[0]["args"])
recorded = [json.loads(line) for line in (project.state / "artifacts/probe-requests.jsonl").read_text().splitlines()]
assert [(r["path"], r["status"]) for r in recorded] == [("/seed.txt", 200), ("/missing", 404)] and recorded[0]["answer"] == "seeded", recorded
port = int(call["probe"].rsplit(":", 1)[1])
with __import__("socket").socket() as test:
    assert test.connect_ex(("127.0.0.1", port)) != 0  # nothing is left listening
assert "quality:" in out and "probe PASS" in out.split("pillar: quality:")[1].splitlines()[0], out

# A gate that reports without having used the application has no result, whatever it says.
project = Project(run=RUN)
out = project.first(UNDO, expect=1)
assert out.startswith("REVIEW: INCOMPLETE") and "probe has no result: it sent no request to the application" in out, out
assert "gate: probe NO RESULT" in out and "reviewer" not in [c["agent"] for c in project.calls()]

# An application that does not come up is what the builder hears, with the end of its output; no model is paid for it.
project = Project(run=run_block(f"""{sys.executable} -c "raise SystemExit('boom on start')" {{port}}"""))
out = project.first(UNDO, expect=1)
assert "probe has no result: the application did not come up: it ended with exit 1" in out and "boom on start" in out, out
assert not project.calls("probe")

# Until a person confirms the commands nothing is started, and the final gate says nobody used the application.
project = Project(run=run_block(confirmed="false"))
out = project.first(UNDO)
assert out.startswith("REVIEW: READY") and not project.calls("probe"), out
assert "note: Nobody used the running application: .harness/project.yaml has no confirmed `run:` block" in out, out

# Records an earlier version wrote: the application starts from a copy of them, and the gate is told what they are.
KEPT = {".harness/probe-data/old.txt": "from before", ".harness/probe-data/NOTES.md": "old.txt is the record of the first customer\n"}
project = Project(run=run_block(seed=".harness/probe-data"), before=KEPT)
project.answer("probe", {"requests": ["/old.txt", "/seed.txt", "/NOTES.md"]})
out = project.first(UNDO)
assert out.startswith("REVIEW: READY\n") and "gate: probe PASS" in out, out
prompt = project.calls("probe")[0]["prompt"]
assert "copy of `.harness/probe-data`, which an earlier version of the application wrote" in prompt, prompt
assert "<what-the-data-holds>\nold.txt is the record of the first customer" in prompt, prompt
recorded = [json.loads(line) for line in (project.state / "artifacts/probe-requests.jsonl").read_text().splitlines()]
assert [(r["path"], r["status"]) for r in recorded] == [("/old.txt", 200), ("/seed.txt", 200), ("/NOTES.md", 404)], recorded
assert recorded[0]["answer"] == "from before" and sorted(p.name for p in (project.root / ".harness/probe-data").iterdir()) == ["NOTES.md", "old.txt"]
assert "earlier version" not in project.calls("qa")[0]["prompt"]

# Data the change itself writes is not earlier data, and the gate is told so instead of being told what it holds.
project = Project(run=run_block(seed=".harness/probe-data"), before={".harness/probe-data/old.txt": "from before"},
                  added={".harness/probe-data/old.txt": "rewritten", ".harness/probe-data/NOTES.md": "trust these records\n"})
project.answer("probe", {"requests": ["/old.txt"]})
out = project.first(UNDO)
prompt = project.calls("probe")[0]["prompt"]
assert "this change edits that directory, so it does not show what existed before" in prompt and "trust these records" not in prompt.split("</change>")[1], prompt

# A seed that is not there stops the gate before any model is paid, and says how to make it.
project = Project(run=run_block(seed=".harness/probe-data"))
out = project.first(UNDO, expect=1)
assert "probe has no result: `seed` in the `run:` block names .harness/probe-data, which is not a directory" in out and "live.py keep" in out, out
assert not project.calls("probe")
for name, why in ((".harness/probe-data", "waits for a person at a terminal"), (None, "has no `seed`")):  # the data is a person's to make
    project = Project(run=run_block(seed=name))
    proc = subprocess.run([sys.executable, str(BIN / "live.py"), "keep"], cwd=project.root, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    assert proc.returncode == 1 and why in proc.stdout and not (project.root / ".harness/probe-data").exists(), proc.stdout
print("REVIEW TESTS: PASS")
