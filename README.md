# Gantry

Universal distribution of the portable software-engineering harness.

## One CLI

```bash
./gantry.sh init --project /path/to/repo
```

`init` looks at the project, proposes the agent tools it uses, a scope and a profile, and asks before it installs. It proposes a tool because the project already has its files (`.claude/`, `.cursor/`, `opencode.json`), or else because its command is on your PATH; it proposes the scope from the frameworks it detects. Every question has that proposal as its default, and a flag is an answer that is not asked again.

Where nothing can be asked (CI, a script), name what you want:

```bash
./gantry.sh init --yes --project .                       # accept the proposal
./gantry.sh install --runtime cursor --project /path/to/repo
./gantry.sh install --runtime claude,codex,cursor,opencode,omp --project .
./gantry.sh install --runtime all --project .
```

On Windows PowerShell:

```powershell
.\gantry.ps1 init --project .
```

## What the installer handles automatically

### Shared once

```text
.harness/
.agents/skills/
AGENTS.md managed block
```

### Runtime overlays

```text
Claude Code
→ .claude/agents/
→ .claude/skills/
→ .claude/rules/

Codex
→ .codex/agents/

Cursor
→ .cursor/agents/
→ .cursor/rules/

OpenCode
→ .opencode/agents/
→ .opencode/commands/

Oh My Pi
→ .omp/agents/
→ .omp/commands/
→ .omp/RULES.md
```

Codex, Cursor, OpenCode and OMP share one `.agents/skills/` installation.

Claude receives only the entry-point skills in `.claude/skills/`; its agents read the shared catalogue on demand.

## Typical setup

```bash
./gantry.sh init    --project ~/code/my-app     # asks, then installs
./gantry.sh doctor  --project ~/code/my-app     # checks it, and says how to fix what is wrong
./gantry.sh upgrade --project ~/code/my-app     # later: bring it to a newer Gantry
```

An install prints a count of files per group; `--verbose` prints every file, and `plan` or `--dry-run` shows what would change without writing.

`upgrade` reinstalls what is there with the version of Gantry you are running. It keeps the runtimes, the scope, the profile and whether the hooks are registered, and never touches `.harness/project.yaml`, `.harness/models.yaml` or `docs/`. Before writing anything it lists every harness file you edited and stops; `--force` replaces them with the harness's version.

`doctor` checks more than the files. It runs the router and the hook with `python3` as an agent would, and reports: an installation older than the CLI, a project that is not a git repository (the router identifies a change through git), check commands the Validator has no entry for, a missing or failing `docs/conventions.md`, and which model each runtime's gates run on. Each finding is followed by a `fix:` line. Errors exit non-zero; warnings and notes do not. It also says when what was recorded no longer describes the project: `.harness/project.yaml` written when there was almost no code, or missing a check the project has now; `docs/conventions.md` last changed when the code was less than half its size; and a Python linter that would read the harness's own scripts because nothing excludes `.harness`.

Then:

```text
Cursor     → /harness-run
Codex      → $harness-run
Claude     → /harness-run
OpenCode   → /harness-run
Oh My Pi   → /harness-run
```

## Project description

`gantry install` looks at the project once and writes what it finds to `.harness/project.yaml`: whether the project is new or existing, its languages, package managers and frameworks, its CI, and the commands that run its tests, lint, type checks, build and format check. Nothing is executed and no model is called.

```bash
gantry inspect --project ~/code/my-app          # print it
gantry inspect --project ~/code/my-app --write  # refresh the saved file after changing tooling
```

The Validator starts from those commands instead of rediscovering them on every run. Agents cannot edit the file: the commands that judge a change are not chosen by the agent being judged. Correct it by hand when detection is wrong; a reinstall keeps your version and `inspect --write` replaces it. A command is listed only when the project declares it (a script, a dependency, a build file); anything else is reported as not detected. A type checker is not asked for when every language is checked by its compiler (Go, Rust, Java, Kotlin, C#, Swift). A format command is listed only when it checks without rewriting files (`format:check`, `black --check`, `cargo fmt --check`).

| Read from | Commands detected |
|---|---|
| `package.json` (npm, pnpm, yarn, bun) | scripts for test, lint, typecheck, build, format check; in a workspace, also those only its packages declare |
| `pyproject.toml`, `requirements*.txt` | pytest, ruff, black, mypy, pyright |
| `composer.json` | scripts; `php artisan test`, Pest, PHPUnit, PHPStan, Psalm, PHP_CodeSniffer, Pint, PHP-CS-Fixer |
| `Gemfile` | RSpec or `bin/rails test`, RuboCop or Standard, Sorbet |
| `go.mod`, `Cargo.toml` | test, vet or clippy, build, `cargo fmt --check` |
| `*.sln`, `*.csproj` | `dotnet test`, `dotnet build`, `dotnet format --verify-no-changes` |
| `pom.xml`, Gradle build files | test |
| `Makefile` | targets named test, lint, typecheck, build, format-check |

Any other stack works the same way once its commands are written under `checks:` by hand: the router, the gates and the scan do not depend on the language. Terraform is noted but not run, because its commands need the tool on every machine.

## Do the checks pass? One command, no model

```bash
gantry check --project ~/code/my-app     # or, inside the project: python3 .harness/bin/check.py
```

It runs every command under `checks:` in `.harness/project.yaml` (format, lint, types, tests, build, and any other you add there) and says which pass, with the end of the output of each one that fails. No model is called, so it costs nothing and gives the same answer to whoever runs it: you before a commit, an agent in any tool, or a CI step.

```text
check: lint       FAIL (exit 1)  `npm run lint`  3.1 s
    src/cart.ts:14:7  error  'total' is assigned a value but never used
check: typecheck  PASS  `npm run typecheck`  6.4 s
check: test       PASS  `npm test`  21.8 s
CHECKS: FAIL (failed: lint; passed: typecheck, test)
```

- **All of them, fastest first:** a failure does not stop the run, so one run says everything that is wrong.
- **The commands are not arguments:** they come from the file agents cannot edit. `--only lint,test` picks among them; it cannot add one.
- **Run once per version of the change:** the result is saved with the digest of the change. `check.py status` (or `gantry check --status`) prints it again without running anything, and says `STALE` after an edit. The agent that builds the change runs it before the review, and the Validator reads that result instead of running the commands again.
- **At the final gate:** a check that failed on the current version blocks the pull request, whatever the gates decided. A result that was never produced blocks nothing: the Validator still runs the checks.
- **No shell:** each command is run as written, without a shell. Put a pipeline or `&&` in a script and record the script.

Add a check by writing it under `checks:` yourself, for example `terraform validate` or an end-to-end suite; `gantry inspect --write` detects the usual ones again and replaces the file.

## Onboarding

After installing, run the `harness-onboard` skill once in your agent (`/harness-onboard`, or `$harness-onboard` in Codex). It writes `docs/conventions.md`, a file of under 600 words that later runs and reviewers read first.

- In an existing project it reads the code and records what at least two files show, naming a file for each statement. Where the code does the same job two ways it lists both as an open question instead of choosing.
- In a new project it asks at most five questions, each with a default, and records the answers.

The file belongs to the project: edit it freely, and it stays if the harness is removed. `python3 .harness/bin/conventions.py check` verifies its headings, its length and that every path it cites exists.

## Starting a piece of work

Give your agent the request through the `harness-start` skill. The agent builds; the harness decides how much has to be settled first.

| Lane | When | Before building |
|---|---|---|
| `DIRECT` | No risk trigger: behavior, data and interfaces stay as they are | Nothing |
| `SPEC` | The accepted behavior changes | Acceptance criteria and slices in `docs/specs/<name>.md` |
| `SPEC` | Architecture, security, data integrity, migration or compatibility is involved, and the change can be undone | The same, and one sentence saying how it is undone (`--undo`) |
| `DESIGN` | One of those is involved, and reverting the commit would not undo it, or nobody says how it is undone | The same, plus a design, and your approval |

The lane comes from `python3 .harness/bin/route.py lane`, from the same risk triggers that later choose the reviewers; the size of the change is not an input. `python3 .harness/bin/spec.py check` verifies that a specification has its sections, that every acceptance criterion has an id and is delivered by a slice, and that a `DESIGN` change has its design. The agent then builds slice by slice, test first, and `harness-run` reviews the result against the specification.

What separates `SPEC` from `DESIGN` is whether the change can be taken back. `route.py vocabulary` lists what makes a change hard to undo: it changes who may do what, it rewrites existing data, the previous version would misread what the new one wrote, it breaks outside callers, it acts outside the system, or later work is built on it. Downloading data the person could already read is not on the list. The agent judges that and writes the `--undo` sentence, which the final gate prints for you. Three things it cannot argue with: a migration in the change that drops or rewrites stored data, a `SECURITY` change to files under names such as `auth` or `permissions`, and a reviewer that names the entry of the list that is true of the change. Any of them puts the change in `DESIGN`. A reviewer that only finds the sentence imprecise gets it corrected, and the lane stays.

Your approval covers what the specification decides, which is every section except `## Problem` and `## Open questions`: rewording the problem or closing a question leaves it standing and is noted at the final gate, and any other edit asks for it again. When the lane rises after the code was written, you are asked to approve the design, and the code reviews, QA, Performance and Security keep their results if only the design was added: what they judged is the same. One that the `DESIGN` lane runs on another model runs again.

The same rule makes a corrected sentence cheap. The router decides from the paths and sections that were edited, not from what the agent says about the edit: the code reviews, the architecture reviews, QA, Performance and Security keep their results when the edit is to a README, a changelog or a text file under `docs/`, or to a part of the specification they do not judge. Validator, Infrastructure, Detail Analyst and Reviewer always judge the new version. `docs/conventions.md` and `docs/learned.md` count as code: the change is judged by them.

The lane also decides how much review follows. In `DESIGN` every routed gate runs. In the other lanes the code reviews, QA, Reviewer and the gate of every declared risk still run; three second looks do not:

- Validator, when `check.py` ran every check the project lists on that version and all of them passed.
- Detail Analyst; Reviewer checks that the specification, the tests and the documentation agree.
- Backend Architecture Review and Infrastructure, when the only reason for them is a migration that can be undone.

The routing plan records the lane. When a `SPEC` or `DESIGN` change reaches the Final Pre-PR Gate without an existing file passed as `--behavior-source`, the gate still passes but carries a condition saying the accepted behavior was not written down, so a person sees it in the pull request.

### Risks that are left out

A specification can leave something out on purpose, such as a limit on how much can be exported. When that can hurt someone, a person has to say so:

- The specification lists it under `## Accepted risks`. In the `SPEC` lane, where nothing else needs your approval, the final gate carries a condition until you run `spec.py approve <file> --lane SPEC`.
- A reviewer sees one that is not listed. It is recorded with `route.py gate --risk`, and the final gate carries a condition until it is fixed or you accept it with `python3 .harness/bin/route.py accept --runtime <tool> --risk <id>`. Several gates often report the same risk in other words: Reviewer says which are one, and you are asked once, with the text of each. Accepting edits no file, so no review is repeated. The final gate and the receipt then say a person accepted it.

## Who runs the review

On Claude Code, a program does: `python3 .harness/bin/review.py run`. The session that built the change calls it once and gets one answer; on the projects this harness was tried on, about a quarter of the cost was a model launching gates and writing down what they said.

- **Order.** The project's checks first (and mutation testing when it is on), because they cost no tokens. Then the gates the router asks for, those of one stage at the same time, and the Final Pre-PR Gate at the end.
- **Each gate is its own process.** It gets the diff, the specification and the checks' result, and it cannot edit files. After a fix it also gets its earlier report and what was edited since.
- **It stops when somebody has to act:** a check fails, a gate does not pass, or a design waits for your approval. It never approves a design and never accepts a risk.
- **No result is not a pass.** A gate that crashes, runs out of time or budget, or ends without a clear verdict is reported as `INCOMPLETE`, and so is a review during which the change was edited. Running it again launches only what is missing.
- **Cost.** It prints what each gate cost and keeps it in the history of the change. It starts no more gates after `--max-usd` (10 by default), and stops one at `--max-usd-gate` (2 by default). On a subscription these sessions count against the same limits as yours.

You can also run it yourself in a terminal; after the first time, `--runtime claude` is enough. With the other tools the agent runs the gates from its session, following the `harness-run` skill.

## A gate that uses the running application

Every other gate reads. The Probe gate uses: it sends requests to the application while it runs and tries to break what the specification promises, above all across several requests (create, delete, create again, then use the first reference; an edit that arrives late; the same request twice or several at once). That is where reading code falls short: two handlers can each be correct and lose data together.

The project says how the application is started, in `.harness/project.yaml`:

```yaml
run:
  confirmed: true
  command: "uv run uvicorn app.main:app --port {port}"
  ready: "/healthz"
  setup: "uv run python -m app.migrate"
  env:
    DATABASE_PATH: "{data}/app.db"
```

`{port}` is the port it must listen on and `{data}` a directory that is deleted at the end. `gantry inspect --write` proposes the block when it sees how the project is served, with `confirmed: false`, and keeps yours afterwards. Nothing is started until you have read the commands and set `confirmed: true`; `python3 .harness/bin/live.py check` then starts it, makes one request and stops it.

- **When it runs:** for a `SPEC` or `DESIGN` change to a backend with a behavior, data-integrity, migration, compatibility or user-impact trigger, after the other specialists passed. Without a confirmed block the final gate notes that nobody used the application.
- **Who starts what:** `review.py` starts the application on a free port with temporary data and stops it whatever happens. The gate starts nothing and may only run `curl` against the address it is given.
- **What counts as evidence:** every request and its answer is recorded in `.harness/runtime/<tool>/artifacts/probe-requests.jsonl`. A gate that made no request has no result.
- **Records that were already there:** an application that starts empty never shows what a change does to data written before it. Add `seed: ".harness/probe-data"` to the block and run `python3 .harness/bin/live.py keep`: it starts the application, waits while you create some records, and keeps what the application stored in that directory. Say in its `NOTES.md` how each record is found (links, names, ids) and commit both. From then on the application starts from a copy of it, a later migration runs over it, and the gate reads those records back first. Data that the change itself edits is not counted as earlier data.
- **A defect that was already there:** the gate uses the whole application, so it can meet a defect the change did not cause. When the same requests would fail the same way without the change, it is reported as a risk for a person to accept or have fixed apart, and the change is not held back.
- **Limits:** HTTP interfaces only, no browser yet; Claude Code only, because the other tools have no program that runs the review; the application runs with your environment and can reach whatever it reaches from your machine, so point its data and its outgoing calls somewhere safe in `env`.

## Which model runs each gate

The router gives every gate a tier, from the gate's job and the lane of the change:

| Gate | `DIRECT` and `SPEC` lanes | `DESIGN` lane |
|---|---|---|
| Validator | `fast` | `standard` |
| Code reviews, QA, Performance, Infrastructure, Detail Analyst | `standard` | `deep` |
| Security, Architecture reviews, Reviewer | `deep` | `deep` |

The tier follows the risk, so nothing is saved on a risky change or on the gates that judge risk. Which model a tier means is the project's decision, in `.harness/models.yaml`:

```yaml
claude:
  fast: haiku
  standard: sonnet
  deep: ""        # empty: the session's own model
```

Measured on Claude Code with the lead on the most capable model and every gate on Sonnet: two planted defects were found and a clean change passed, at about half the cost of running every gate on the lead's model (one trial per case, one fixture; `evals/BASELINE.md`). That is a reasonable starting point, not a guarantee.

The installer writes the file with every tier empty, which runs every gate on the session's model as before, and never overwrites it. With a tier filled in, `route.py plan` shows the model beside each gate and the `next:` line is followed by `models: launch validator=haiku`. On Claude Code the hook launches the gate on that model whatever the launch asked for; on other runtimes the lead follows the `models:` line where the runtime lets it choose.

## Shipping, and what happened after

The `harness-ship` skill takes a reviewed change out and closes the loop on it.

```bash
python3 .harness/bin/release.py check --runtime claude
python3 .harness/bin/release.py record --outcome SHIPPED --change "#42 severity filter"
python3 .harness/bin/release.py record --outcome INCIDENT --change "#42" --note "filtered list showed other tenants" --missed SECURITY
```

`check` prints `RELEASE_READY`, `RELEASE_READY_WITH_CONDITIONS` or `RELEASE_BLOCKED`. It requires the Final Pre-PR Gate to pass, and adds what only matters when shipping: a migration, a release-only change, or a change with a `MIGRATION`, `INFRASTRUCTURE` or `DATA_INTEGRITY` trigger needs a `## Rollout` section in its specification (the order it is deployed in, how it is verified in production, how it is undone); a change users will notice carries a condition when the project keeps a changelog and the change does not touch it.

`check` ends with how the change leaves: through a pull request, or, in a repository with no remote, by a commit that carries the description and a local merge the user asks for. `record` appends a line to `docs/releases.md`; `--commit` commits it by itself when no pull request will carry it, and a change shipped while the check still carried conditions has them written in its line. A rollback or an incident says what happened and, with `--missed`, which risk nobody declared when the change was routed. The harness does not deploy and does not watch production: the record is written by whoever saw the outcome. It is the list of what got past the review.

## Checking in CI that what is merged was reviewed

The hooks stop an agent on Claude Code. On every other tool, and for a person, nothing stops a pull request that was never reviewed or that was edited after its review. Review receipts close that gap, and are off unless you ask for them:

```bash
./gantry.sh install --runtime cursor --receipts --project .
```

With receipts on, a passing `route.py ready` writes `.harness/receipts/<digest>.json`: the digest of the change's content, the gate status, its conditions, and each required gate's decision. Commit it with the change. The receipt is not part of the change it describes, so committing it does not invalidate the review; reviewing the change again replaces it. In CI, on pull requests:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0                                    # the base branch is needed to find where the change starts
    ref: ${{ github.event.pull_request.head.sha }}    # the change as it was reviewed, not its merge with the base
- run: python3 .harness/bin/route.py verify --base origin/${{ github.base_ref }}
```

`verify` computes the digest of the pull request's content and fails when there is no receipt for it, or when the receipt does not record a pass. One edit after the review, committed or not, is a different digest. It prints the conditions the review left, so they are in the CI log. It also prints a `note:` for each gate whose result was kept after an edit, with the reason given; that is information, not a condition.

What a receipt proves is that the router reached a pass for exactly this content. It does not prove who ran the gates: where no hook protects the file, it can be written by hand like any other, and a person reading the pull request sees it in the diff. Each merged change leaves one small file; delete old ones whenever you like.

## What goes into git

Commit the installation: `.harness/`, `.agents/skills/`, the runtime folders and `AGENTS.md`, so everyone on the project works with the same harness, and `.harness/receipts/` when you keep review receipts. `.harness/runtime/` is the exception and the installation ignores it by itself: it holds the routing plan, the gate reports and the approvals of the change in progress, which are local to a working copy. Its `history/` keeps every report and result that was recorded, one folder per change, so a gate that runs again does not erase what it found the first time, and the results of one change never count for the next: `route.py plan` files them when it sees that the work is on another branch or that the previous change landed. What a reviewer needs from them goes in the pull request, where `harness-ship` puts the conditions.

## Refactoring: changing the structure, keeping the behaviour

A reviewer that finds code hard to maintain names the smell and where it is (long function, duplicated logic, switch on type), not a design pattern. Removing it is a change of its own, built with the `refactoring-safely` skill, which `harness-start` reads when the work is a refactoring:

1. Name one smell in one place.
2. Choose the smallest refactoring that removes it. The skill's table lists, for each smell, the refactorings from simplest up, and the one condition under which a pattern (Builder, Facade, Strategy, Adapter, ...) is worth its indirection: a pattern needs two real cases in the code today.
3. Add tests for what the code does now where it has none.
4. `python3 .harness/bin/refactor.py pin`.
5. One refactoring at a time, the tests after each.
6. Mutation testing on the moved lines, when the project has it on.

The pin is what makes it checkable without a model. A refactoring is proven only by tests that passed on the old code and pass, unchanged, on the new:

- **`pin` refuses when runtime code is already changed**, runs the project's test command, and records a digest of every test file. Tests written for the refactoring go in before the pin, so they are proven against the old behaviour too.
- **`refactor.py status`** says `HELD` while the pinned tests are unchanged, and lists any that were edited, removed, or added after the pin.
- **At the final gate** a pinned test that was edited or removed is a condition a person confirms, and so is a version the tests were not run on. It does not block: moving a module changes an import in its test.
- **A pin belongs to its branch.** Another change is not judged by it, and `refactor.py clear` withdraws it when the work turns out to change behaviour.

A change that was not pinned is reviewed as any other; nothing forces the pin.

## What the project learned

A change that was rolled back or caused an incident is evidence that the review missed something. `release.py record --missed <RISK>` writes that down; a learned rule makes the next change to the same code be reviewed for it.

```bash
python3 .harness/bin/learn.py propose      # incidents that named a missed risk and have no rule yet
python3 .harness/bin/learn.py add --trigger SECURITY --path apps/api/src/incidents/ \
    --because "a filtered list showed other tenants: every query keeps the tenant filter" --from "#42"
python3 .harness/bin/learn.py list         # the rules, and the ones whose code no longer exists
python3 .harness/bin/learn.py remove L-2
```

A rule is one row of `docs/learned.md`: when a change touches these paths, add this risk, because of this. `route.py plan` applies it like any signal it reads from the change: the gate that judges that risk is routed, and the lesson reaches it as the trigger's evidence. It can be dismissed like any detected signal, with a recorded reason.

- **The harness proposes, a person decides.** `propose` lists what happened; where the lesson applies is a person's call. On Claude Code the hook asks you to confirm `learn.py add` and denies an agent's edit of the file; on every runtime a change that edits the rules carries a condition at the final gate.
- **Nothing is loaded that is not needed.** A rule costs no context until a change touches its paths, and then it is one sentence given to the one gate that needs it. A lesson for every change is a convention: it belongs in `docs/conventions.md`, and `add` refuses a path that matches everything.
- **It is the project's.** The file is a table you review in pull requests, edit by hand, and that stays if the harness is removed. `list` marks a rule as stale when no file matches its paths.

This is the project's memory of its own mistakes. It routes a reviewer to where a mistake was made; it does not tell the reviewer the answer, and it learns only from what a person recorded.

## What the project decided

A decision lives in the `## Design` of a specification that was merged months ago, and a risk a person accepted lives in the record of one review. The next change to the same code sees neither, so it decides again, or builds on something that was left out on purpose. `docs/decisions.md` keeps the few that a later change must be told.

```bash
python3 .harness/bin/decide.py propose     # candidates from the change reviewed last; name a specification for an earlier one
python3 .harness/bin/decide.py add --kind decision --path shared/src/format.ts \
    --what "Amounts are formatted from a table. Rejected: Intl.NumberFormat, its output varies with the runtime" \
    --from "docs/specs/group-currency.md#Design" --expires "until shared/src/format.ts changes"
python3 .harness/bin/decide.py about apps/api/src/groups/   # before building: what applies there
python3 .harness/bin/decide.py check       # entries that stopped holding
python3 .harness/bin/decide.py add --replaces D-3 --expires "until 2027-06-01"   # read again and recorded as it is now
python3 .harness/bin/decide.py remove D-3
```

An entry is one row: a `decision` (what was chosen and what was rejected), a `risk` a person accepted, or something `left-out` on purpose; the paths it applies to; where it comes from; the commit it was recorded at; and when it expires.

- **Only what a person approved, and a person picks.** `propose` reads specifications approved with `spec.py approve` and risks accepted with `route.py accept`, and writes nothing. On Claude Code the hook asks you to confirm `decide.py add` and `remove` and denies an agent's edit of the file; on every runtime a change that edits it carries a condition at the final gate.
- **A change is given what it touches.** `route.py plan` puts in the plan the entries whose paths the change touches, 8 at most, and the gates read them. A change that goes against a decision without saying so is a finding. Something left out or accepted earlier was accepted for that change: a gate that sees this one build on it reports it as a risk, `Left out earlier:`, for a person to accept again.
- **An entry expires by itself.** Its paths are gone, its commit is not in the history, the section it was taken from was edited, or its condition is met: `until 2027-06-01`, `until <path> changes`. Any other condition is a sentence the gates are asked about. An expired entry is still given to the change that touches it, marked, and the final gate carries a condition until a person reads it again. `gantry doctor` runs the check.
- **It is the project's.** A table you review in pull requests and edit by hand; the paths can be any files, code or not.

It does not find two entries that contradict each other, and it is not a search over everything the project ever wrote: it is a short list of what must not be undone by accident.

## The core and the domain pack

What the harness knows about software is in one file, `.harness/pack/pack.py`: the gates, the work modes, scopes and risk triggers a change is classified with, what puts a change in the DESIGN lane, what reverting a commit does not undo, the signals read from the changed files, and the rules that decide which gates a change needs. `route.py` loads it and knows nothing else about the domain. The plan, the lanes, the order of the stages, the record of the gates, the risks a person accepts, the learned rules, the decisions and the final gate are the same for every pack.

A pack is a Python module with no imports from the harness. The names `route.py` reads are listed at the end of the software pack; `tests/packs/notes/pack.py` is the smallest one, three gates for short texts, and `tests/test_pack.py` runs a change through it from the plan to the final gate. A plan records the pack it was written for, and one written for another pack is refused.

- **It is code, so it is protected like the scripts.** `.harness/pack/` is part of the harness: an agent's edit is denied, and a change that edits it carries a condition at the final gate.
- **Not yet separated:** the contracts of the gates (`.harness/agents/`), the skills, the scan of added lines, mutation testing and the Probe gate's way of starting an application are still the software ones, and some messages of the core still use software words. There is one pack to install; choosing one at install time comes with the second.

## Are the skills worth reading? A linter for them

```bash
gantry skills --project ~/code/my-app            # the installed catalogue, and any skill you added to .agents/skills
gantry skills --path ./my-skills --verbose       # any directory of skills, every skill named
```

A skill is text an agent pays for each time it reads it, and a skill nothing names is never read. The linter checks structure, with no model:

| Finding | Meaning |
|---|---|
| `long` | `SKILL.md` is over 500 lines. Keep the procedure there; move detail to `references/`, read on demand. |
| `no-steps` | The procedure is not written as numbered steps. |
| `no-command` | No code block and no inline code: nothing concrete to run or produce. |
| `no-recovery` | No heading says what to do when a step fails or the work is blocked. |
| `unreachable` | No agent, contract or reachable skill names it. |
| `description` | An entry-point skill's description, which sits in every session, is over 60 words. |
| `frontmatter` | Name or description missing, or the name is not the directory's. |

It reports and exits zero; `--strict` exits non-zero on any finding, for a project that wants its own skills held to the rules.

The catalogue Gantry ships does not meet them yet, and says so: of 114 skills, 94 are over 500 lines, 46 have no numbered steps and 37 no failure heading. Those findings are recorded in `tests/skill-lint-baseline.json`; a test fails when a skill gains a finding or a long one grows, so the catalogue can only get shorter. Whether a shorter skill reviews as well as the long one is a question for a measured run, not for the linter.

## Project scope

```text
fullstack
backend
frontend
architecture
infrastructure
mixed
```

This is advisory context for routing, **not a hard gate suppressor**.

A frontend project can still activate Security or Infrastructure if the actual change creates those risks.

## Project stage: MVP or product

```bash
gantry install --runtime claude --stage mvp        # proving an idea
gantry install --runtime claude --stage product    # people depend on it
```

The harness measures the risk of each change; how much process the project carries is a person's decision. A stage sets the optional parts at once:

| | `mvp` | `product` |
|---|---|---|
| Delivery profile (what the hooks refuse) | `lean` | `standard` |
| Review receipts checked in CI | off | on |
| Mutation testing of the change | off | on |
| Git hooks that refuse a secret | on | on |

- **What a stage never relaxes:** the secret scan, the project's own checks, and the gates a change's risk routes. An MVP change that touches authentication still gets the Security gate, and the Final Pre-PR Gate is the same in both.
- **A flag for one option wins:** `--stage product --no-mutation` is a product without mutation testing, and `gantry doctor` says where the installation differs from its stage.
- **Promotion:** installing with `--stage product` over an `mvp` turns the options on; `gantry doctor` then lists what product expects and the project lacks (no CI step for receipts, no test command for mutation, no written conventions).
- **No stage:** `gantry init` also offers `custom`, which asks for each option, and an installation made without `--stage` stays as it was.

The harness keeps no record of what an MVP skipped: a change reviewed without receipts or mutation testing is not reviewed again on promotion.

## Delivery profiles

```text
lean
standard
```

The profile decides how much the hooks refuse; the routing and the Final Pre-PR Gate are the same in both. `lean` denies only edits to the harness and committing a secret. `standard` also denies weakening a check, launching a gate after the review stopped, and opening or merging a pull request before its gate passes. A `strict` profile existed and did the same as `standard`; it is still accepted and installed as `standard`.

## Quality, security, performance, scalability

Every change is judged for the same four things, and the Final Pre-PR Gate says for each one who judged it:

```text
PRE_PR_PASS
  pillar: quality: validator PASS, backend-code-review PASS, qa PASS, detail-analyst PASS, reviewer PASS
  pillar: security: added lines scanned for secrets and risky patterns; security PASS
  pillar: performance: added lines scanned for queries in loops and unbounded reads; no specialist gate ran, no PERFORMANCE trigger was declared or detected
  pillar: scalability: no specialist gate ran, no PERFORMANCE or INFRASTRUCTURE trigger was declared or detected
```

| Pillar | On every change | When the risk calls for it |
|---|---|---|
| Quality | The project's own checks (Validator), a code review, the Detail Analyst and the Reviewer | QA, when behavior, data integrity, compatibility or user impact changes; mutation testing of the added lines, when the project turned it on |
| Security | A scan of every added line: a secret blocks, a risky pattern routes the Security gate | The Security gate (STRIDE, OWASP Top 10, CWE Top 25, OWASP ASVS), on a `SECURITY` trigger |
| Performance | A scan of every added line of runtime code: a query or request inside a loop, or a list read without a limit, routes the Performance gate | The Performance gate, on a `PERFORMANCE` trigger: a target, a measured regression, data growth, a sensitive path |
| Scalability | The same scan: both patterns are costs that grow with the data | The Performance gate for load and capacity, the Infrastructure gate for how it is deployed and scaled |

The lines go into the pull request unchanged, and into the review receipt when the project keeps them. A pillar that no specialist judged is stated, not left out: the person reading the pull request decides whether that is right for this change. The performance rules are two, on purpose: they are the patterns a line of code shows by itself. A slow algorithm, a missing index or a heavy bundle is not something a rule over added lines can see, so those are reviewed when the agent or the person declares the trigger. A finding is a reason to look, not a verdict: `route.py plan --dismiss "PERFORMANCE=why"` drops it with a written reason, and tests, scripts, seeds and migrations are not scanned for it.

## Would the tests notice? Mutation testing of the change

Tests that execute a line do not necessarily check what it decides. With mutation testing on, the review changes each line the change adds, one small change at a time, and runs the project's own tests against it:

```bash
./gantry.sh install --runtime claude --mutation --project .
python3 .harness/bin/mutate.py
```

```text
MUTATION: SURVIVORS (0 of 1 mutants killed)
  survived: src/pricing.py:6 `>=` changed to `>`
  next: for each survivor, add the test that fails on that change, or say in the pull request why the change makes no difference; then run this again
```

Here the tests tried a total of 99 and of 101; nothing tried 100, so nothing would notice the boundary moving. A survivor is a condition at the Final Pre-PR Gate, not a blocker: a mutant can be equivalent to the original, and a person or QA decides. The quality line of the gate carries the count (`mutation: 4 of 5 changes to the added lines were caught by the tests`).

- **What is mutated:** only added lines of runtime code, never tests, scripts or migrations. Operators: comparison boundaries, equality, `&&`/`||`, a removed negation, `true`/`false`, `+ - *`. Strings, imports and types are left alone.
- **What judges it:** the test command recorded in `.harness/project.yaml`. It is not an argument, so the agent being judged does not choose it, and the tests must pass before any mutation.
- **Bounded:** at most `--max` mutants (12), spread over the added lines, within `--budget` seconds (600). What was not run is said in the same line, and is a condition at the final gate. A line inside a string that runs over several lines, such as a SQL query, is not mutated.
- **Safe to interrupt:** the file is saved before each mutant and put back after it. If a run is killed, the next run or `mutate.py restore` puts it back, and the final gate blocks while a mutant is in the code.
- **A result is for one version:** edit the change, including adding the missing test, and the gate asks for a new run.

It is off unless you turn it on, because it costs test runs: about a dozen per review. It measures whether the tests check what the new lines decide; it does not find defects the operators do not model. In the review cases of this repository it kills every mutant of the change with the planted tenant leak, because the leak is not a boundary or a negation.

## Guardrails

A guardrail is something the harness guarantees whatever the agent decides. None of them is decided by a model: each is a rule over the files, the routing plan and the recorded gate results, so it fires the same way every time. Which ones apply to a change follows its risk: the lane and the triggers choose them, as they choose the reviewers.

`python3 .harness/bin/route.py guardrails` prints the list:

```text
ANY
  the harness's files and routing state are not edited by the agent
    every runtime: the final gate rejects a routing plan or a report that was changed by hand, and carries a condition naming any harness file the change edits, however it was edited
    with hooks: the edit is denied, and so is a shell command that plainly writes the file (a redirect, tee, rm, mv, cp, sed -i)
SPECIFY
  how much is settled before building follows the risk, not the size
    every runtime: `route.py lane`; `route.py plan` computes the lane again from the change itself
  a risky change is treated as hard to undo unless someone says in writing how it is undone
    every runtime: `--undo` is recorded in the plan and printed by the final gate; it is not accepted when a migration in the change drops or rewrites stored data, a SECURITY change touches the code that decides who may do what, or a gate recorded with `--hard-to-undo` which entry of the list is true of it
  a specification has its criteria, and each criterion is delivered by a slice
    every runtime: `spec.py check`
  a design is approved by a person
    every runtime: the final gate carries a condition until `spec.py approve` was run on what the specification decides as it is now: every section but Problem and Open questions, whose edits it notes instead
    with hooks: `spec.py approve` asks the person to confirm; a reviewing agent cannot run it
BUILD
  a failing check is fixed in the code, not by weakening the check
    every runtime: the final gate carries a condition naming any lint, type, test or CI configuration the change edits
    with hooks: the edit and `--no-verify` are denied (not in the lean profile)
  the project's own format, lint, type, test and build commands pass on the version that is reviewed
    every runtime: `check.py` runs the commands recorded in .harness/project.yaml and ties the result to the change's digest; `check.py status` prints it again without running anything; the final gate blocks on one that failed on the current version
  a refactoring is judged by tests that passed before the code was touched
    every runtime: `refactor.py pin` refuses once runtime code is changed, runs the tests and records every test file; the final gate carries a condition for a pinned test edited or removed since, and for a version the tests were not run on
  a secret does not leave in the change
    every runtime: `scan.py` reads every added line; the final gate blocks on a credential in a provider's format or a private key, and carries a condition for anything that may be one; with the git hooks installed, git refuses the commit and the push whoever runs them
    with hooks: `git commit` and `git push` are denied while one is there
  code that needs a security reviewer gets one
    every runtime: a risky pattern in the added lines adds the SECURITY trigger to the routing plan, which routes the Security gate
  code that needs a performance reviewer gets one
    every runtime: a query or request inside a loop, or a list read without a limit, in the added lines adds the PERFORMANCE trigger to the routing plan, which routes the Performance gate; `route.py plan --dismiss` drops it with a written reason, which the final gate carries as a condition for a person
  the tests of a change would notice if its lines were wrong, when the project turned mutation testing on
    every runtime: `mutate.py` changes each added line and runs the project's tests; the final gate carries a condition for every change the tests did not notice, and for a version that was not mutated; it blocks while a mutant is left in the code
  a mistake this project already made is looked for where it was made
    every runtime: a rule in docs/learned.md adds its risk trigger to the routing plan of any change that touches its paths, and the routed gate reads the lesson; the final gate carries a condition when a change edits the rules
    with hooks: an agent's edit of the rules is denied (not in the lean profile), and `learn.py add` asks the person to confirm
REVIEW
  what the project decided, accepted or left out reaches the change that touches it, and is not followed once it stopped holding
    every runtime: a row of docs/decisions.md names its paths, the commit it was recorded at and when it expires; `route.py plan` puts in the plan the rows the change touches, at most 8, and the gates read them; one whose paths, commit, source or condition no longer hold is given marked as expired, and the final gate carries a condition for it
    with hooks: an agent's edit of the file is denied (not in the lean profile), and `decide.py add` and `decide.py remove` ask the person to confirm
  a change of behavior is used while it runs, not only read, when the project says how its application is started
    every runtime: the Probe gate is required for a SPEC or DESIGN change with a behavior or data risk once a person confirmed the `run:` block of .harness/project.yaml; `review.py` starts the application with temporary data, records every request, and gives the gate no result when it made none; without the block the final gate notes that nobody used the application
    with hooks: the gate can only run `curl` against the address it was given
  a reviewer reports and does not fix; a report is what the reviewer wrote
    every runtime: the final gate rejects a report changed after its result was recorded
    with hooks: a reviewer can write only its own report, and nobody else can write it
  each gate runs on the model its job and the change's risk call for, when the project maps tiers to models
    every runtime: `route.py plan` records a tier per gate and `next:` names the model to launch
    with hooks: the gate is launched on that model whatever was asked
  the review stops at the first stage that does not pass
    every runtime: `route.py next`; the final gate stays blocked
    with hooks: launching a later gate is denied (not in the lean profile)
  the Validator rejects a change for a check that fails, not for what it thinks of the code
    every runtime: `route.py gate` refuses its rejection while every check the project lists passes on that version; what it saw by reading is recorded as a trigger, and the gate that owns that risk judges it
  a risk a gate sees outside its own scope is not lost under its pass
    every runtime: `route.py gate --trigger` records it; the router asks for the plan to be rerun with it, and the final gate carries a condition while no routed gate has judged it
  a risk the specification leaves out is accepted by a person, not by the agent that wrote it
    every runtime: `route.py gate --risk` records what a gate saw, and a specification may list its own under `## Accepted risks`; the final gate carries a condition for each until `route.py accept` or `spec.py approve` was run
    with hooks: both commands ask the person to confirm; a reviewing agent cannot run them
  a result counts only for the version of the change it judged
    every runtime: results are tied to a digest of the change; an edit makes them stale
RELEASE
  a pull request is opened only after every required gate passed
    every runtime: `route.py ready` exits non-zero
    with hooks: `gh pr create` is denied (not in the lean profile)
  what is merged is the version that was reviewed, when the project keeps review receipts
    every runtime: `route.py ready` writes a receipt named after the change's digest, committed with the change; `route.py verify`, run in CI, fails when the pull request's content has none
  a change that moves data, schema or infrastructure ships with a written rollout: order, verification, undo
    every runtime: `release.py check` blocks without a `## Rollout` section in the specification
    with hooks: `gh pr merge`, and `git merge` into the main branch, are denied while it blocks (not in the lean profile)
  a change users will notice is in the changelog, when the project keeps one
    every runtime: `release.py check` carries a condition
OPERATE
  what happened after shipping is written down, and a failure names the risk nobody declared
    every runtime: `release.py record` appends to docs/releases.md; nothing forces it to be run
```

The security scan (`python3 .harness/bin/scan.py`) reads only the lines the change adds. A credential in a format a provider issues, or a private key, blocks the final gate; a line marked `gantry:allow` becomes a condition a person confirms. A value that may be a credential is a condition. One the file already held before the change (a fixture token used in one more test) is not asked about again. A risky code pattern (dynamic code execution, unescaped markup, queries or shell commands built from strings, unsafe deserialization, disabled TLS verification, weak hashes, wildcard CORS) is not a verdict: it adds the `SECURITY` trigger, so the Security gate, which works from STRIDE, the OWASP Top 10, the CWE Top 25 and OWASP ASVS, reviews the change. In Terraform files (`.tf`, `.tfvars`) the risky settings are an inbound network rule open to any address, public storage, a permission for any action or any principal, encryption turned off, and a database reachable from the internet; an outbound rule to anywhere is not reported. A Terraform state file in a change is a condition, because state holds every managed secret in plain text. The same scan reads added lines of runtime code for a query or request inside a loop and for a list read without a limit; either adds the `PERFORMANCE` trigger, so the Performance gate reviews the change.

"Every runtime" is what holds on any tool, because the router computes it. "With hooks" is what a runtime with command hooks adds by refusing the action when it is attempted; today that is Claude Code. A hook is a first barrier, not a boundary: it reads the plain ways a shell command writes a file, and a script or a variable can still do it, which is why each guardrail also has a check at the final gate.

## The same result in any tool

The harness is the fixed point; the agent tool is interchangeable. What decides a change's fate is computed by scripts that are the same everywhere, so two tools working on the same change get the same routing, the same gates and the same verdict. Three layers enforce it, from the widest to the narrowest:

| Layer | Acts on | What it enforces | Turn on with |
|---|---|---|---|
| CI | Whatever is about to be merged, whoever wrote it | The content was reviewed and passed (`route.py verify`) | `--receipts`, and one CI step |
| git | Every commit and push in this clone, by any tool or person | No secret leaves in the change | `--git-hooks` |
| The tool's own hooks | The agent, at the moment it acts | Everything in the "with hooks" lines above | Installed by default on Claude Code |

The first two do not depend on the tool, which is what makes the result uniform on Codex, Cursor, OpenCode and Oh My Pi, where there is no tool hook. Git hooks live in each clone and are not versioned: `gantry upgrade` installs them in a fresh clone and `gantry doctor` says when they are missing. A project that already has a hook (husky, lefthook, pre-commit) keeps it and is told the one line to call from it. A push is never refused for lacking a review, because work in progress is pushed all the time; the review is enforced where the change is merged. `git commit --no-verify` skips a git hook, which is why the final gate and CI check the same things again.

## Safety

The installer:

- preserves unrelated runtime configuration;
- manages one bounded block in `AGENTS.md`;
- tracks every installed harness-owned file and its SHA-256;
- refuses to overwrite unmanaged files without `--force`;
- refuses to overwrite locally modified harness files without `--force`;
- supports `plan`/dry-run;
- supports `doctor`;
- supports runtime-by-runtime uninstall;
- can purge shared core/skills after all runtimes are removed.

## CLI

```text
gantry init        guided install; --yes accepts what it proposes
gantry install     the same without questions; --runtime is required
gantry plan        what install would change
gantry upgrade     bring the installation to this version, keeping its choices
gantry doctor      check the installation and say how to fix it
gantry status      what is installed
gantry inspect     what the project is; --write saves it
gantry skills      lint skills: length, steps, failure handling, reachability
gantry check       run the project's format, lint, type, test and build commands; --status reads the last result
gantry uninstall   remove runtimes; --purge-shared removes everything
```

## Architecture

Two diagrams show how the parts call each other and the path of a change from the request to the pull request: [docs/diagrams](docs/diagrams/README.md).

```text
                            Gantry
                              │
                 shared portable installation
                    .harness/
                  .agents/skills/
                      AGENTS.md
                              │
       ┌──────────┬───────────┼──────────┬──────────┐
       ↓          ↓           ↓          ↓          ↓
    Claude      Codex       Cursor    OpenCode     OMP
   .claude/    .codex/     .cursor/   .opencode/  .omp/
```

Runtime adapters execute the same routing, handoff, blocking, re-review and Final Pre-PR contracts.

## Development

```bash
pip install "PyYAML>=6.0"
python3 tests/check_distribution.py   # structural integrity of distribution/
python3 tests/smoke_test.py           # install / doctor / uninstall round trip
python3 tests/test_cli.py             # guided install, upgrade and doctor
python3 tests/test_detect.py          # project detection
python3 tests/test_spec.py            # specification check
python3 tests/test_scan.py            # security scan of added lines
python3 tests/test_mutate.py          # mutation testing of added lines
python3 tests/test_check.py           # the project's own checks, run once per version
python3 tests/test_refactor.py        # refactoring with pinned tests
python3 tests/test_review.py          # the program that runs the review, against a stand-in for Claude Code
python3 tests/test_skill_lint.py      # skill linter, and the catalogue against its baseline
python3 tests/test_release.py         # release gate and release record
python3 tests/test_learn.py           # rules learned from incidents
python3 tests/test_decide.py          # decisions, accepted risks and what was left out, given to later changes
python3 tests/test_pack.py            # the core with a pack that has nothing of software in it
python3 tests/test_eval_scoring.py    # scenario scorer
python3 tests/test_route.py           # deterministic router
python3 tests/test_hook.py            # pre-tool-use guard
```

`evals/` runs the routing scenarios against a real agent runtime; see [evals/README.md](evals/README.md).

Skills live once under `distribution/shared/skills/`. The installer renders them per runtime; do not add skill copies under `distribution/runtimes/`.

## Version

```text
1.0.0
```
