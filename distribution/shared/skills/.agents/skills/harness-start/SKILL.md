---
name: harness-start
description: Start a piece of work the right way for its risk. Use when the user asks for a feature, a fix, a migration or any change to build, before writing code. It settles what is being asked, decides how much must be written down first, and builds it in tested slices that the harness-run review can then judge.
---

# Harness Start

You build; the harness decides how much has to be settled first and checks the result. Small safe changes go straight to code. Risky ones get a specification the user approves.

## 1. Understand

- Read `docs/conventions.md` and `.harness/project.yaml` when they exist. If `docs/conventions.md` is missing, say so once and suggest the `harness-onboard` skill; do not stop for it.
- Read the code the request touches. When `docs/decisions.md` exists, run `python3 .harness/bin/decide.py about <the paths you expect to change>`: it prints what the project decided, accepted or left out there, and which entries expired. Ask for it this way and do not read the table itself: the command gives only what applies, and the table does not say what expired. Build on a decision instead of deciding it again; when the request goes against one, tell the user which before you design. An entry marked `EXPIRED` is checked against the code, not followed.
- If the code already does what is asked, on this branch or on the main one, say so now and stop: show where it is, and ask what the user wants changed. Do not ask your other questions, write a specification, ask for an approval or start a review for work that is already there. A session opened in the wrong folder looks like this.
- Ask the user only what would change what you build, in one message, five questions at most, each with the answer you would assume. If nothing is unclear, ask nothing.

## 2. Pick the lane

Run `python3 .harness/bin/route.py vocabulary`, choose the work mode and every risk trigger the request causes, then run:

```bash
python3 .harness/bin/route.py lane --work-mode <MODE> --trigger "<DIMENSION>=<what in the request causes it>"
```

Follow the lane it prints. Do not choose a lighter one because the change looks small.

A risky change is taken to be hard to undo until you say otherwise. Read the `HARD TO UNDO` list the vocabulary prints. What counts is what the change does, not that a person could keep a copy of what they were allowed to see. When none of it is true of this change, add `--undo "<how it is taken back once it is in use, and what happens to the data written meanwhile>"`, and tell the user that sentence. When one is true, or you are not sure, leave `--undo` out.

- `DIRECT`: go to step 4.
- `SPEC`: write the specification (step 3), show the user its acceptance criteria and its accepted risks, and continue. If they accept the risks, run `python3 .harness/bin/spec.py approve docs/specs/<short-name>.md --lane SPEC`; until they do, the final gate carries a condition.
- `DESIGN`: write the specification with its `## Design`, show it to the user and wait for their approval before any code. When they approve, run `python3 .harness/bin/spec.py approve docs/specs/<short-name>.md`; never run it on your own judgement. The approval covers what the specification decides: rewording `## Problem` or closing an open question leaves it standing, and any other edit needs the user's approval again.
- `NONE`: nothing is being built; answer or review instead.

## 3. Specify

Write `docs/specs/<short-name>.md` with these headings, under 800 words:

```markdown
# <What changes, in a few words>

## Problem
Who needs what, and why now.

## Behavior
- AC-1: <something a test or a person can observe>
- AC-2: ...

## Out of scope
What a reader might expect and will not get.

## Accepted risks
(Only when leaving something out can hurt someone.) - <what is left out>: <what can happen, and when>

## Design
(DESIGN lane only.) What was chosen, what was rejected and why, and how to undo it.

## Rollout
(Only when the lane output asks for it.) The order it is deployed in, how it is verified in production, how it is undone.

## Slices
1. <a thin end-to-end piece that works on its own> (AC-1)
2. ... (AC-2, AC-3)

## Open questions
None, or what is still undecided.
```

When the change replaces an entry of `docs/decisions.md` or makes it untrue, name its id (`D-3`) in the specification, where it says what is chosen instead, and tell the user that the entry will be replaced or removed once the change ships. Do not edit the table yourself.

Each slice cuts through every layer it needs and can be reviewed alone; a slice is not "the backend" followed by "the frontend". Then run `python3 .harness/bin/spec.py check docs/specs/<short-name>.md --lane <LANE>` and fix what it reports.

## 4. Build

One slice at a time, in order:

1. Write the test for the slice's criteria and run it. It must fail for the right reason: a test that has never failed proves nothing.
2. Write the code that makes it pass, following `docs/conventions.md`.
3. Run `python3 .harness/bin/check.py`: it runs every command under `checks` in `.harness/project.yaml` and says which pass. Do not start the next slice with one failing; `--only <name>` reruns one.

A refactoring (the structure changes, the behaviour does not) is built differently: read `.agents/skills/refactoring-safely/SKILL.md` and follow it instead of the slices above.

In the `DIRECT` lane there are no criteria: change the code, keep the existing tests passing, and add a test when you fix a defect.

If building shows the specification was wrong, change the specification first and tell the user what changed.

## 5. Review

Run the `harness-run` skill. When there is a specification, pass it to the plan with `--behavior-source docs/specs/<short-name>.md`: it is what the reviewers judge the change against.

When the review passes and the change is going to be merged or deployed, continue with the `harness-ship` skill.
