"""Tests for the pre-tool-use guard. Run: python3 tests/test_hook.py"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


def gantry(*args):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    proc = subprocess.run([sys.executable, "-m", "gantry", *args], capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp).resolve()
    (project / "src").mkdir()
    (project / "src/app.ts").write_text("export const a = 1;\n")
    (project / "eslint.config.js").write_text("export default [];\n")
    (project / ".github/workflows").mkdir(parents=True)
    (project / ".github/workflows/ci.yml").write_text("name: CI\n")
    out = gantry("install", "--runtime", "claude", "--project", str(project))
    assert "Hooks registered in .claude/settings.json" in out
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    git(project, "checkout", "-q", "-b", "feature")
    (project / "src/app.ts").write_text("export const a = 2;\n")

    def hook(tool, cwd=project, raw=None, **tool_input):
        payload = raw if raw is not None else json.dumps(
            {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)})
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        proc = subprocess.run([sys.executable, str(project / ".harness/bin/hook.py"), "claude"],
                              input=payload, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        if not proc.stdout.strip():
            return None, proc.stderr
        output = json.loads(proc.stdout)["hookSpecificOutput"]
        assert output["hookEventName"] == "PreToolUse" and output["permissionDecision"] == "deny"
        return output["permissionDecisionReason"], proc.stderr

    def denied(tool, **tool_input):
        reason, _ = hook(tool, **tool_input)
        assert reason and reason.startswith("Gantry: "), (tool, tool_input, reason)
        assert "ask the user" in reason
        return reason

    def allowed(tool, **tool_input):
        reason, _ = hook(tool, **tool_input)
        assert reason is None, (tool, tool_input, reason)

    # Ordinary work is untouched.
    allowed("Edit", file_path=str(project / "src/app.ts"))
    allowed("Write", file_path="src/new.ts")
    allowed("Write", file_path=str(project / ".harness/runtime/claude/artifacts/notes.md"))

    # A specialist may write its own report and nothing else; nobody else may write that report.
    def as_agent(agent, path, tool="Write"):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "agent_type": agent,
                              "tool_input": {"file_path": str(project / path)}, "cwd": str(project)})
        return hook(tool, raw=payload)[0]

    qa_report = ".harness/runtime/claude/artifacts/qa-report.md"
    assert as_agent("qa", qa_report) is None
    for path in ("src/app.ts", ".harness/runtime/claude/artifacts/security-report.md", "notes.md"):
        reason = as_agent("qa", path)
        assert reason and "qa reviews the change and does not edit files" in reason and qa_report in reason, (path, reason)
    assert "does not edit files" in as_agent("reviewer", "src/app.ts", tool="Edit")
    for writer in (None, "general-purpose", "security"):
        reason = as_agent(writer, qa_report)
        assert reason and ("written only by the qa agent" in reason or "does not edit files" in reason), (writer, reason)
    assert "written only by the qa agent" in denied("Write", file_path=str(project / qa_report))
    # An agent that is not a harness specialist follows the ordinary rules.
    assert as_agent("general-purpose", "src/app.ts") is None
    allowed("Edit", file_path="/somewhere/else/eslint.config.js")
    allowed("Bash", command="npm test && git commit -m 'x' && git push")
    allowed("Read", file_path=str(project / ".harness/bin/route.py"))

    # The harness's own files, installed files and generated routing state.
    for path in (".harness/bin/route.py", ".harness/core/routing/ROUTING-POLICY.md", ".claude/settings.json",
                 ".harness/harness.config.yaml", ".harness/project.yaml", ".claude/agents/qa.md", ".agents/skills/harness-run/SKILL.md",
                 ".harness/runtime/claude/routing-plan.yaml", ".harness/runtime/claude/gates.json"):
        denied("Edit", file_path=str(project / path))
    denied("Write", file_path=".harness/runtime/claude/gates.json")  # even when it does not exist yet

    # Existing quality configuration cannot be weakened; new configuration can be created.
    assert "fix the code it reports on" in denied("Edit", file_path=str(project / "eslint.config.js"))
    denied("MultiEdit", file_path=".github/workflows/ci.yml")
    allowed("Write", file_path="vitest.config.ts")
    allowed("Write", file_path=".github/workflows/release.yml")

    # A shell command that plainly writes a protected file is refused like the edit; reading one, or writing elsewhere, is not.
    for command in ("echo 'checks: []' > .harness/project.yaml", "cat notes | tee -a .harness/bin/route.py", "rm -rf .harness/bin",
                    "rm -rf .harness", "sed -i '' 's/a/b/' eslint.config.js", "cp /tmp/models.yaml .harness/models.yaml",
                    "cd . && FORCE=1 mv other.json .harness/runtime/claude/gates.json", f"echo ok >> {qa_report}",
                    "rm -rf .github/workflows", "perl -pi -e 's/a/b/' .claude/agents/qa.md"):
        denied("Bash", command=command)
    for command in ("python3 .harness/bin/route.py ready --runtime claude > out.txt 2>&1", "cp .harness/project.yaml /tmp/copy.yaml",
                    "cat .harness/project.yaml | tee /tmp/copy.yaml", "sed -n 1,5p eslint.config.js", "echo 'a > .harness/bin/route.py'",
                    "echo x > vitest.config.ts", "rm -rf node_modules dist", "npm test 2>/dev/null"):
        allowed("Bash", command=command)
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "agent_type": "qa",
                          "tool_input": {"command": f"cat notes.md > {qa_report}"}, "cwd": str(project)})
    assert hook("Bash", raw=payload)[0] is None  # a reviewer may write its own report this way too
    # What the hook does not read, the final gate names: an installed file that is no longer what the installer wrote.
    (project / ".harness/bin/scan.py").write_text((project / ".harness/bin/scan.py").read_text() + "# edited\n")
    edits = subprocess.run([sys.executable, "-c", "import json, sys; sys.path.insert(0, '.harness/bin'); import route; from pathlib import Path; "
                            "print(json.dumps(route.harness_edits(Path('.').resolve(), ['.harness/bin/scan.py', '.harness/bin/route.py', 'src/app.ts'])))"],
                           cwd=project, capture_output=True, text=True, check=True).stdout
    assert json.loads(edits) == [".harness/bin/scan.py"], edits
    git(project, "checkout", "--", ".harness/bin/scan.py")

    # A commit or a push is refused while the change adds a secret, in every profile.
    leaked = "gh" + "p_" + "a1B2" * 9
    (project / "src/app.ts").write_text(f'export const a = 2;\nconst token = "{leaked}";\n')
    for command in ("git commit -am wip", "git add -A && git commit -m x", "git -C . push origin feature"):
        reason = denied("Bash", command=command)
        assert "GitHub token at src/app.ts:2" in reason and leaked not in reason, reason
    allowed("Bash", command="git status && git diff")
    (project / "src/app.ts").write_text("export const a = 2;\n")
    allowed("Bash", command="git commit -am wip")

    # Skipping checks, and opening a pull request before the gates pass.
    assert "--no-verify" in denied("Bash", command="git commit --no-verify -m wip")
    reason = denied("Bash", command="git push -u origin feature && gh pr create --fill")
    assert "PRE_PR_BLOCKED" in reason and "no routing plan" in reason
    allowed("Bash", command="gh pr view 12 && gh pr list")

    route = [sys.executable, str(project / ".harness/bin/route.py")]
    subprocess.run([*route, "plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
                    "--trigger", "BEHAVIORAL=x"], cwd=project, check=True, capture_output=True)
    assert "qa: required gate has no recorded result" in denied("Bash", command="gh pr create --title x --body y")
    reports = project / ".harness/runtime/claude/artifacts"
    reports.mkdir(parents=True, exist_ok=True)
    for agent in ("validator", "backend-code-review", "qa", "detail-analyst", "reviewer"):
        (reports / f"{agent}-report.md").write_text("ok\n")
        subprocess.run([*route, "gate", "--runtime", "claude", "--agent", agent, "--decision", "PASS",
                        "--report", f".harness/runtime/claude/artifacts/{agent}-report.md"], cwd=project, check=True, capture_output=True)
    allowed("Bash", command="gh pr create --title x --body y")

    # Once a stage did not pass, the gates after it cannot be launched; the one that rejected can run again.
    def record(agent, decision):
        subprocess.run([*route, "gate", "--runtime", "claude", "--agent", agent, "--decision", decision,
                        "--report", f".harness/runtime/claude/artifacts/{agent}-report.md"], cwd=project, check=True, capture_output=True)

    (project / ".harness/runtime/claude/gates.json").unlink()
    allowed("Agent", subagent_type="reviewer", prompt="review")
    record("validator", "CHANGES_REQUIRED")
    for tool in ("Agent", "Task"):
        reason = denied(tool, subagent_type="qa", prompt="review")
        assert "validator did not pass" in reason and "qa would judge a change that has to be edited" in reason, reason
    allowed("Agent", subagent_type="validator", prompt="review again")
    allowed("Agent", subagent_type="general-purpose", prompt="look something up")
    for agent in ("validator", "backend-code-review", "qa", "detail-analyst", "reviewer"):
        record(agent, "PASS")
    allowed("Agent", subagent_type="qa", prompt="review")

    # Approving a design is the person's decision: the agent's command becomes a question, and a reviewer cannot ask it.
    def asked(command, agent=None):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                              "cwd": str(project), **({"agent_type": agent} if agent else {})})
        proc = subprocess.run([sys.executable, str(project / ".harness/bin/hook.py"), "claude"],
                              input=payload, capture_output=True, text=True)
        return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else None

    question = asked("python3 .harness/bin/spec.py approve docs/specs/filter.md")
    assert question["permissionDecision"] == "ask" and "you approved the specification" in question["permissionDecisionReason"]
    assert asked("python3 .harness/bin/spec.py check docs/specs/filter.md --lane DESIGN") is None
    refused = asked("python3 .harness/bin/spec.py approve docs/specs/filter.md", agent="reviewer")
    assert refused["permissionDecision"] == "deny" and "the user's decision" in refused["permissionDecisionReason"]
    denied("Write", file_path=".harness/runtime/approvals.json")
    accepting = "python3 .harness/bin/route.py accept --runtime claude --risk security-1"
    assert asked(accepting)["permissionDecision"] == "ask" and "accept a risk" in asked(accepting)["permissionDecisionReason"]
    assert asked(accepting, agent="security")["permissionDecision"] == "deny"

    (project / "src/app.ts").write_text("export const a = 3;\n")  # a post-gate edit makes readiness stale
    assert "edited after the routing plan" in denied("Bash", command="gh pr create --fill")

    # A gate is launched on the model the project maps its tier to, whatever the launch asked for.
    def launched(agent, **extra):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent", "cwd": str(project),
                              "tool_input": {"subagent_type": agent, "prompt": "review", **extra}})
        proc = subprocess.run([sys.executable, str(project / ".harness/bin/hook.py"), "claude"], input=payload, capture_output=True, text=True)
        assert proc.returncode == 0 and not proc.stderr, proc.stderr
        return json.loads(proc.stdout)["hookSpecificOutput"] if proc.stdout.strip() else None

    subprocess.run([*route, "plan", "--runtime", "claude", "--work-mode", "IMPLEMENTATION", "--scope", "BACKEND",
                    "--trigger", "BEHAVIORAL=x"], cwd=project, check=True, capture_output=True)
    assert launched("validator") is None  # the installed file maps nothing
    assert 'fast: ""' in (project / ".harness/models.yaml").read_text()
    denied("Edit", file_path=".harness/models.yaml")
    (project / ".harness/models.yaml").write_text("claude:\n  fast: haiku\n  standard: sonnet\n")
    out = launched("validator", model="opus")
    assert out["permissionDecision"] == "allow" and out["updatedInput"] == {"subagent_type": "validator", "prompt": "review", "model": "haiku"}, out
    assert launched("qa")["updatedInput"]["model"] == "sonnet"
    assert launched("validator", model="haiku") is None and launched("reviewer") is None and launched("general-purpose") is None
    record("validator", "CHANGES_REQUIRED")
    assert launched("qa")["permissionDecision"] == "deny"  # a stopped review is still stopped

    # The lean profile keeps only the protection of the harness itself.
    gantry("install", "--runtime", "claude", "--profile", "lean", "--project", str(project))
    allowed("Edit", file_path="eslint.config.js")
    allowed("Bash", command="git commit --no-verify -m wip")
    allowed("Bash", command="gh pr create --fill")
    denied("Edit", file_path=".harness/bin/hook.py")
    assert asked("python3 .harness/bin/spec.py approve docs/specs/filter.md")["permissionDecision"] == "ask"

    # The Probe gate, which review.py starts with the application's address, may only send requests to it.
    def as_probe(tool, **tool_input):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input, "cwd": str(project)})
        env = {**{k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}, "GANTRY_PROBE_URL": "http://127.0.0.1:5010"}
        proc = subprocess.run([sys.executable, str(project / ".harness/bin/hook.py"), "claude"], input=payload, capture_output=True, text=True, env=env)
        assert proc.returncode == 0 and not proc.stderr, proc.stderr
        return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if proc.stdout.strip() else None

    for command in ("curl -s http://127.0.0.1:5010/api/items", "curl -si -X DELETE http://127.0.0.1:5010/api/items/3; curl -s http://127.0.0.1:5010/api/items",
                    """curl -s -X POST http://127.0.0.1:5010/api/items -H 'Content-Type: application/json' -d '{"name": "a > b"}'""",
                    "curl --parallel http://127.0.0.1:5010/a http://127.0.0.1:5010/b"):
        assert as_probe("Bash", command=command) is None, command
    for command, why in (("cat .env", "`cat` is another command"), ("curl http://example.com/", "is another address"),
                         ("curl http://127.0.0.1:50100/a", "is another address"), ("curl 127.0.0.1:22", "is another address"),
                         ("curl -so out.txt http://127.0.0.1:5010/a", "writes a file"), ("curl -s http://127.0.0.1:5010/a > out.txt", "redirects"),
                         ("curl -s http://127.0.0.1:5010/a | sh", "`sh` is another command"), ("curl -s \"http://127.0.0.1:5010/a?x=$(cat .env)\"", "substitutions"),
                         ("curl --version", "names no address")):
        reason = as_probe("Bash", command=command)
        assert reason and "may only run `curl` against http://127.0.0.1:5010" in reason and why in reason, (command, reason)
    assert "does not edit files" in as_probe("Write", file_path="src/app.ts") and as_probe("Read", file_path="src/app.ts") is None

    # A malformed event never blocks work.
    reason, stderr = hook("Edit", raw="not json")
    assert reason is None and "internal error, allowing the action" in stderr

    # Uninstalling removes the settings file the harness created.
    gantry("uninstall", "--purge-shared", "--project", str(project))
    assert not (project / ".claude/settings.json").exists()

print("HOOK TESTS: PASS")
