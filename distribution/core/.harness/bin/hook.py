#!/usr/bin/env python3
"""Pre-tool-use guard for agent runtimes that support command hooks.

Reads the hook event as JSON on stdin and denies four things:

1. Edits to the harness's own files, and to routing state that only
   route.py may write. A specialist agent may write one file, its own
   report, and nobody else may write that report.
2. Edits to existing quality configuration (lint, types, tests, CI), so a
   failing check is fixed in the code rather than by weakening the check.
3. `gh pr create` before the Final Pre-PR Gate passes for the current change,
   and commands that pass `--no-verify`.
4. Launching a gate after the review stopped at a stage that did not pass.
5. `git commit` and `git push` while the change adds a secret (see scan.py).
6. `gh pr merge`, and `git merge` into the main branch, while the release
   gate blocks (see release.py).
7. A shell command that plainly writes a file rule 1 or 2 protects: a
   redirect, `tee`, `rm`, `mv`, `cp`, `touch`, `sed -i`, `perl -i`.
8. For the Probe gate, which review.py starts with the address of the running
   application in `GANTRY_PROBE_URL`: any edit, and any shell command that is
   not `curl` against that address.

It also turns `spec.py approve` and `route.py accept` into a question for the
person: approving a design and accepting a risk are their decisions, so the
agent's command waits for their confirmation.
And it launches each gate on the model the project's `.harness/models.yaml`
gives its tier, by rewriting the launch when it names another one.

Rules 2, 3, 4 and 6 are off when the delivery profile is `lean`.

A hook is a first barrier, not a boundary: a shell command can still write a
file in ways rule 7 does not read (a script, a variable, another directory).
`route.py ready` reports any harness file or quality configuration the change
touched, however it was edited. If this script fails internally it allows the action
and says so on stderr, so a bug here never blocks work.

    python3 .harness/bin/hook.py <runtime>     # event JSON on stdin
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import route  # noqa: E402

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
PR_CREATE = re.compile(r"(^|[\s;&|(])gh\s+pr\s+create\b")
PR_MERGE = re.compile(r"(^|[\s;&|(])gh\s+pr\s+merge\b")
NO_VERIFY = re.compile(r"(^|\s)--no-verify\b")
COMMIT_OR_PUSH = re.compile(r"(^|[\s;&|(])git\s+(?:-\S+\s+\S+\s+)*(commit|push)\b")
MERGE = re.compile(r"(^|[\s;&|(])git\s+(?:-\S+\s+\S+\s+)*merge(?![\w-])")
SWITCH = re.compile(r"\bgit\s+(?:-\S+\s+\S+\s+)*(?:checkout|switch)\s+([^\s;&|-][^\s;&|]*)")
MAIN_BRANCHES = ("main", "master")
PROBE_URL = "GANTRY_PROBE_URL"
# curl options that write a file, read a configuration or send the request somewhere else.
CURL_REFUSED = ("-o", "-O", "-K", "-x", "-T", "-D", "-c", "--output", "--remote-name", "--remote-name-all", "--config", "--proxy",
                "--upload-file", "--dump-header", "--cookie-jar", "--unix-socket", "--abstract-unix-socket", "--connect-to", "--resolve",
                "--output-dir", "--trace", "--trace-ascii", "--stderr", "--libcurl", "--netrc-file", "--preproxy", "--socks5")
ADDRESS = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|localhost\b|\d{1,3}(?:\.\d{1,3}){3}\b|\[?::1\]?)", re.I)
WRITERS = ("rm", "mv", "tee", "touch", "truncate")  # every path they name is written
APPROVE = re.compile(r"\bspec\.py[\"']?\s+approve\b")
ACCEPT = re.compile(r"\broute\.py[\"']?\s+accept\b")
LEARN = re.compile(r"\blearn\.py[\"']?\s+(?:add|remove)\b")
DECIDE = re.compile(r"\bdecide\.py[\"']?\s+(?:add|remove)\b")
SUBAGENT_TOOLS = ("Agent", "Task")
REPORT = re.compile(r"\.harness/runtime/([a-z]+)/artifacts/([a-z-]+)-report\.md")
ASK_USER = "If the change is really needed, stop and ask the user to make it or to approve it; do not work around this."


def profile(root: Path) -> str:
    try:
        text = (root / ".harness/harness.config.yaml").read_text(encoding="utf-8")
    except OSError:
        return "standard"
    match = re.search(r"^\s*delivery_profile:\s*['\"]?(\w+)", text, re.M)
    return match.group(1) if match else "standard"


def managed_files(root: Path) -> set[str]:
    try:
        state = json.loads((root / ".harness/install-state.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return set(state.get("managed_files") or {})


def relative(root: Path, raw: str) -> str | None:
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None  # outside the project


def outside_probe(command: str, base: str) -> str | None:
    """Why a command of the Probe gate may not run: it is not `curl` against the application it was given, and nothing else."""
    only = f"Gantry: the Probe gate may only run `curl` against {base}"
    bare = re.sub(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", "", command)  # a `>` inside quoted data is data
    if re.search(r"[<>]", bare) or re.search(r"`|\$\(", command):
        return f"{only}; redirects and substitutions are not allowed. Put the request on one line and read its answer from the output."
    for part in re.split(r"[;&|\n]+", command):
        try:
            words = shlex.split(part)
        except ValueError:
            return f"{only}; this command could not be read."
        if not words:
            continue
        if words[0] != "curl":
            return f"{only}; `{words[0]}` is another command. Report what you could not try instead of working around this."
        for word in words[1:]:
            flag = word.split("=", 1)[0]
            if flag in CURL_REFUSED or (re.fullmatch(r"-[A-Za-z]{2,}", word) and set(word[1:]) & set("oOKxTDc")):
                return f"{only}; the option {flag} writes a file or sends the request elsewhere."
            if ADDRESS.match(word) and not (word == base or word.startswith((base + "/", base + "?"))):
                return f"{only}; {word.split('?')[0]} is another address."
        if not any(word == base or word.startswith((base + "/", base + "?")) for word in words[1:]):
            return f"{only}; this command names no address under it."
    return None


def written_by(command: str) -> list[str]:
    """The paths a shell command plainly writes: where it redirects output, and what rm, mv, tee, touch, cp, sed -i and
    perl -i are pointed at. Anything subtler is left to the final gate."""
    targets: list[str] = []
    for part in re.split(r"[;&|\n]+", command):
        try:
            words = shlex.split(part.replace(">", " > "))
        except ValueError:
            words = part.replace(">", " > ").split()
        targets += [words[i + 1] for i, word in enumerate(words[:-1]) if word == ">" and words[i + 1] != ">"]
        words = [w for i, w in enumerate(words) if w != ">" and (i == 0 or words[i - 1] != ">")]
        while words and (words[0] == "sudo" or re.fullmatch(r"\w+=\S*", words[0])):
            words = words[1:]
        if not words:
            continue
        name, flags = Path(words[0]).name, [w for w in words[1:] if w.startswith("-")]
        named = [w for w in words[1:] if not w.startswith("-")]
        if name in WRITERS:
            targets += named
        elif name == "cp" and named:
            targets.append(named[-1])
        elif (name == "sed" and any(f.startswith(("-i", "--in-place")) for f in flags)) or \
                (name == "perl" and any(re.fullmatch(r"-\w*i\S*", f) for f in flags)):
            targets += named
    return targets


def protected_write(root: Path, runtime: str, path: str, enforcing: bool) -> str | None:
    """Why the lead may not write this project-relative path, or None."""
    report = REPORT.fullmatch(path)
    if report and report.group(1) == runtime and report.group(2) in route.AGENTS:
        return (
            f"Gantry: {path} is written only by the {report.group(2)} agent, so a report is exactly what the reviewer said. "
            f"Launch {report.group(2)} again if the report is missing or wrong. {ASK_USER}"
        )
    protected = route.protection(path)
    if protected is None and path in managed_files(root):
        protected = ("harness", "it was installed by the harness")
    if protected is None:
        return None
    kind, why = protected
    if kind == "harness":
        return f"Gantry: {path} cannot be edited by the agent because {why}. {ASK_USER}"
    if enforcing and (root / path).exists():
        return (
            f"Gantry: {path} cannot be edited by the agent because {why}. "
            f"If a check fails, fix the code it reports on. {ASK_USER}"
        )
    return None


def merge_into_main(root: Path, runtime: str, command: str) -> str | None:
    """Why this `git merge` may not run: it puts a change on the main branch that the release gate has not let through."""
    found = MERGE.search(command)
    if not found:
        return None
    try:
        words = shlex.split(re.split(r"[;&|\n]", command[found.end():])[0])
    except ValueError:
        return None
    named, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word in ("-m", "-s", "-X", "-F", "--message", "--strategy", "--strategy-option", "--file"):
            skip = True
        elif word in ("--abort", "--continue", "--quit"):
            return None
        elif not word.startswith("-"):
            named.append(word)
    if not named:
        return None
    ref = named[0]
    current = (route.git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    switched = SWITCH.findall(command[:found.start()])
    target = switched[-1] if switched else current
    if target not in MAIN_BRANCHES or ref.split("/")[-1] in MAIN_BRANCHES:
        return None  # not onto the main branch, or the main branch catching up with its remote
    import release  # noqa: E402  (imports route and spec from this directory)
    if current == target:  # the change is on another branch: go by the last release check of that version
        blocked = None if release.checked(root, runtime, route.identity_at(root, ref)) else \
            f"`release.py check` has not passed on the version of the change that {ref} holds"
    else:
        status, blockers, _ = release.status(root, runtime)
        blocked = f"it reports RELEASE_BLOCKED: {'; '.join(blockers)}" if status == "RELEASE_BLOCKED" else None
    if not blocked:
        return None
    return (
        f"Gantry: merging {ref} into {target} ships the change, and it is not ready to ship. On the branch of the change, run "
        f"`python3 .harness/bin/release.py check --runtime {runtime}`: {blocked}. Resolve it with the harness-ship skill, "
        f"or stop and ask the user to merge it themselves; do not work around this."
    )


def confirm(event: dict) -> str | None:
    """Return the question to put to the person before the tool call runs, or None."""
    if event.get("tool_name") != "Bash" or event.get("agent_type") in route.AGENTS:
        return None
    if APPROVE.search(str((event.get("tool_input") or {}).get("command") or "")):
        return ("Gantry: this records that you approved the specification as it is written now. "
                "Confirm only if you have read it and agree with its design.")
    if ACCEPT.search(str((event.get("tool_input") or {}).get("command") or "")):
        return ("Gantry: this records that you accept a risk a reviewer reported and the specification leaves out. "
                "Confirm only if you have read that risk and want the change to go ahead with it.")
    if LEARN.search(str((event.get("tool_input") or {}).get("command") or "")):
        return ("Gantry: this changes the rules this project learned, which decide how later changes are routed. "
                "Confirm only if the rule and the paths it applies to are what you want.")
    if DECIDE.search(str((event.get("tool_input") or {}).get("command") or "")):
        return ("Gantry: this changes what this project has on record as decided, which reviewers judge later changes by. "
                "Confirm only if the entry, the paths it applies to and when it expires are what you want.")
    return None


def model_for(event: dict, root: Path, runtime: str) -> dict | None:
    """Return the gate launch rewritten to use the model its tier is mapped to, or None when it already does."""
    tool_input = event.get("tool_input") or {}
    if event.get("tool_name") not in SUBAGENT_TOOLS:
        return None
    model = route.gate_models(root, runtime).get(tool_input.get("subagent_type"))
    if not model or tool_input.get("model") == model:
        return None
    return {**tool_input, "model": model}


def decide(event: dict, root: Path, runtime: str) -> str | None:
    """Return the reason to deny the tool call, or None to allow it."""
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") or {}
    enforcing = profile(root) != "lean"

    probe = os.environ.get(PROBE_URL, "").rstrip("/")
    if probe:
        if tool in EDIT_TOOLS or tool in SUBAGENT_TOOLS:
            return "Gantry: the Probe gate uses the running application and reports; it does not edit files or start other agents."
        if tool == "Bash":
            return outside_probe(str(tool_input.get("command") or ""), probe)
        return None

    if tool in EDIT_TOOLS:
        raw = tool_input.get("file_path") or tool_input.get("notebook_path")
        path = relative(root, raw) if raw else None
        if not path:
            return None
        agent = event.get("agent_type")
        if agent in route.AGENTS:
            own = f".harness/runtime/{runtime}/artifacts/{agent}-report.md"
            if path == own:
                return None
            return (
                f"Gantry: {agent} reviews the change and does not edit files. The only file it may write is its report, {own}. "
                f"Put what you found in the report; the lead decides what happens next."
            )
        return protected_write(root, runtime, path, enforcing)

    if tool == "Bash":
        own = f".harness/runtime/{runtime}/artifacts/{event.get('agent_type')}-report.md"
        for raw in written_by(str(tool_input.get("command") or "")):
            path = relative(root, raw) if raw else None
            if not path or path == own:
                continue
            if (root / path).is_dir():  # a directory: what matters is whether protected files live in it
                inside = next((prefix for prefix in route.HARNESS_PROTECTED if (prefix + "/").startswith(path + "/")), None)
                path = inside or path + "/"
            reason = protected_write(root, runtime, path, enforcing)
            if reason:
                return reason

    if tool == "Bash" and event.get("agent_type") in route.AGENTS and APPROVE.search(str(tool_input.get("command") or "")):
        return f"Gantry: approving a specification is the user's decision, not a reviewer's. {ASK_USER}"

    if tool == "Bash" and event.get("agent_type") in route.AGENTS and ACCEPT.search(str(tool_input.get("command") or "")):
        return f"Gantry: accepting a risk is the user's decision, not a reviewer's. {ASK_USER}"

    if tool in SUBAGENT_TOOLS and enforcing:
        gate = tool_input.get("subagent_type")
        kind, rejecting, later = route.next_step(root, runtime)
        if kind == "STOP" and gate in later:
            return (
                f"Gantry: the review stopped because {', '.join(rejecting)} did not pass, and {gate} would judge a change "
                f"that has to be edited anyway. Run `python3 .harness/bin/route.py ready --runtime {runtime}` and report "
                f"the blockers; once the change is fixed, `route.py plan` starts the review again. "
                f"If this version needs {gate}'s opinion regardless, stop and ask the user to launch it; do not work around this."
            )
        return None

    if tool == "Bash" and COMMIT_OR_PUSH.search(str(tool_input.get("command") or "")):
        secrets = route.scan_change(root, route.change_identity(root)[1])["secret"]
        if secrets:
            return (
                f"Gantry: the change adds what looks like a secret ({route.scan.summary(secrets)}), and a commit or a push "
                f"would spread it. Remove it from the file and read it from the environment instead. "
                f"If it is not a real secret, stop and ask the user; do not work around this."
            )

    if tool == "Bash" and enforcing:
        command = str(tool_input.get("command") or "")
        if NO_VERIFY.search(command):
            return f"Gantry: --no-verify skips the project's commit and push checks. Run the command without it and fix what the checks report. {ASK_USER}"
        if PR_MERGE.search(command):
            import release  # noqa: E402  (imports route and spec from this directory)
            status, blockers, _ = release.status(root, runtime)
            if status == "RELEASE_BLOCKED":
                return (
                    f"Gantry: the change is not ready to ship. `python3 .harness/bin/release.py check --runtime {runtime}` "
                    f"reports RELEASE_BLOCKED: {'; '.join(blockers)}. Resolve these with the harness-ship skill, "
                    f"or stop and ask the user to merge it themselves; do not work around this."
                )
        merging = merge_into_main(root, runtime, command)
        if merging:
            return merging
        if PR_CREATE.search(command):
            status, blockers, _ = route.readiness(root, runtime)
            if status == "PRE_PR_BLOCKED":
                listed = "; ".join(blockers)
                return (
                    f"Gantry: a pull request can be created only after the Final Pre-PR Gate passes for the current change. "
                    f"`python3 .harness/bin/route.py ready --runtime {runtime}` reports PRE_PR_BLOCKED: {listed}. "
                    f"Resolve these with the harness-run skill, or ask the user to create the pull request themselves."
                )
    return None


def main() -> int:
    runtime = sys.argv[1] if len(sys.argv) > 1 else "claude"
    try:
        event = json.load(sys.stdin)
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")
        reason = decide(event, root, runtime)
    except Exception as error:  # fail open: a bug in the guard must not block work
        print(f"gantry hook: internal error, allowing the action ({error!r})", file=sys.stderr)
        return 0
    question = rewritten = None
    if not reason:
        try:
            question = confirm(event)
            rewritten = None if question else model_for(event, root, runtime)
        except Exception as error:
            print(f"gantry hook: internal error, allowing the action ({error!r})", file=sys.stderr)
    if rewritten:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": f"Gantry: {rewritten['subagent_type']} runs on {rewritten['model']} (.harness/models.yaml)",
                "updatedInput": rewritten,
            }
        }))
    if question:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": question,
            }
        }))
    if reason:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
