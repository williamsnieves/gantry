"""The core runs with a pack that has nothing of software in it. Run: python3 tests/test_pack.py"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "distribution/core/.harness"
SOFTWARE = re.compile(r"validator|\breviewer\b|detail-analyst|backend|frontend|\bqa\b|security|performance|infrastructure|migration|probe", re.I)


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True)


with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp).resolve()
    shutil.copytree(CORE / "bin", project / ".harness/bin", ignore=shutil.ignore_patterns("__pycache__"))
    (project / ".harness/pack").mkdir()
    shutil.copy(ROOT / "tests/packs/notes/pack.py", project / ".harness/pack/pack.py")
    (project / ".gitignore").write_text(".harness/runtime/\n__pycache__/\n")
    (project / "posts").mkdir()
    (project / "posts/launch.md").write_text("We are fast.\n")
    (project / "figures").mkdir()
    (project / "figures/speed.csv").write_text("ms\n120\n")
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "launch")

    def run(tool, *args, expect=0):
        proc = subprocess.run([sys.executable, str(project / ".harness/bin" / tool), *args], cwd=project, capture_output=True, text=True)
        assert proc.returncode == expect, (args, proc.returncode, proc.stdout, proc.stderr)
        out = proc.stdout + proc.stderr
        assert not SOFTWARE.search(out), ("the core named software", SOFTWARE.search(out).group(0), out)
        return out

    # The words a change is classified with are the pack's, and so is what puts it in a lane.
    out = run("route.py", "vocabulary")
    assert "WRITING: A text is being written or changed." in out and "CLAIM: a figure, a quote" in out and "SENT:" in out, out
    assert "lane: NONE" in run("route.py", "lane", "--work-mode", "READING")
    assert "lane: DESIGN" in run("route.py", "lane", "--work-mode", "WRITING", "--trigger", "CLAIM=says it is the fastest")
    assert "lane: SPEC" in run("route.py", "lane", "--work-mode", "WRITING", "--trigger", "CLAIM=says it is the fastest",
                               "--undo", "the post is taken down and nothing was sent")
    run("route.py", "lane", "--work-mode", "IMPLEMENTATION", expect=2)
    run("route.py", "plan", "--runtime", "claude", "--work-mode", "WRITING", "--scope", "PODCAST", expect=2)

    # A change is routed by the pack's rules, and a signal the pack reads from the files is added.
    (project / "posts/launch.md").write_text("We are twice as fast as last year.\n")
    plan = ("route.py", "plan", "--runtime", "claude", "--work-mode", "WRITING", "--scope", "ARTICLE")
    out = run(*plan, "--trigger", "VOICE=written for developers for the first time")
    assert "REQUIRED        tone" in out and "NOT_TRIGGERED   fact-check" in out and "REQUIRED        editor" in out, out
    assert "next: run tone" in out, out
    (project / "figures/speed.csv").write_text("ms\n60\n")
    out = run(*plan, "--trigger", "VOICE=written for developers for the first time")
    assert "Added from the changed files: CLAIM (a published figure changed: figures/speed.csv)" in out, out
    assert "REQUIRED        fact-check" in out and "Lane: DESIGN" in out, out
    written = (project / ".harness/runtime/claude/routing-plan.yaml").read_text()
    assert 'pack: "notes"' in written and not SOFTWARE.search(written), written

    # The stages are the core's: the specialists, then the gate that reads every report; a rejection stops the review.
    reports = project / ".harness/runtime/claude/artifacts"
    reports.mkdir(parents=True, exist_ok=True)

    def gate(agent, decision, *more, expect=0):
        (reports / f"{agent}-report.md").write_text(f"# {agent}\n")
        return run("route.py", "gate", "--runtime", "claude", "--agent", agent, "--decision", decision,
                   "--report", str(reports / f"{agent}-report.md"), *more, expect=expect)

    gate("proofreader", "PASS", expect=2)  # not a gate of this pack
    out = gate("fact-check", "CHANGES_REQUIRED")
    assert "next: run tone" in out, out
    assert "next: stop" in gate("tone", "PASS")
    state, blockers, _ = None, None, None
    out = run("route.py", "ready", "--runtime", "claude", expect=1)
    assert "PRE_PR_BLOCKED" in out and "fact-check: CHANGES_REQUIRED" in out and "editor: not run" in out, out
    out = gate("fact-check", "PASS", "--risk", "The figure comes from one run on one machine")
    assert "next: run editor" in out, out
    gate("tone", "PASS", "--same-risk", "fact-check-1,tone-1", expect=2)  # only the last gate says which risks are one
    gate("editor", "PASS_WITH_CONDITIONS", "--condition", "link the benchmark")
    out = run("route.py", "ready", "--runtime", "claude")
    assert "PRE_PR_PASS_WITH_CONDITIONS" in out and "editor: link the benchmark" in out, out
    assert "fact-check-1, a risk the specification leaves out: The figure comes from one run on one machine" in out, out
    assert "pillar: truth: fact-check PASS" in out, out
    run("route.py", "accept", "--runtime", "claude", "--risk", "fact-check-1")
    assert "note: risk accepted by a person: The figure comes from one run on one machine (fact-check)" in run("route.py", "ready", "--runtime", "claude")

    # A plan written for another pack is not this project's plan.
    sys.path.insert(0, str(project / ".harness/bin"))
    import route  # the copy next to the notes pack
    assert route.PACK == "notes" and route.AGENTS == ("fact-check", "tone", "editor") and route.FIRST == "" and route.PROBE == ""
    plan_file = project / ".harness/runtime/claude/routing-plan.yaml"
    other = route.parse(plan_file.read_text())
    assert route.validate(other) == []
    other["pack"] = "software"
    other["plan_digest"] = route.digest_of(other)
    assert any("written for the software pack and this project has notes" in problem for problem in route.validate(other))

# Without a pack the router says what is missing instead of guessing one.
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp).resolve()
    shutil.copytree(CORE / "bin", project / ".harness/bin", ignore=shutil.ignore_patterns("__pycache__"))
    proc = subprocess.run([sys.executable, str(project / ".harness/bin/route.py"), "vocabulary"], capture_output=True, text=True)
    assert proc.returncode != 0 and "no domain pack at" in proc.stderr and "gantry upgrade" in proc.stderr, proc.stderr

print("PACK TESTS: PASS")
