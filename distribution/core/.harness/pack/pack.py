#!/usr/bin/env python3
"""The software pack: what the harness reviews when the work is software.

A domain pack says which gates exist, the words a change is classified with, and the rules that decide which gates
a change needs. `route.py` reads it from `.harness/pack/pack.py` and knows nothing else about the domain: the plan,
the lanes, the order of the stages, the record of the gates, the risks a person accepts and the final gate are the
same for every pack.

What a pack gives (the names `route.py` reads are listed at the end of this file):

- the gates, in the order they are listed in a plan, and which one reports the checks, which are specialists, which
  integrate and which is last;
- work modes, scopes and risk triggers, and which of them put a change in the DESIGN lane;
- what reverting a commit does not undo, and how to see it in the changed files;
- signals read from the changed files;
- `gates(work_mode, scopes, triggers, lane, checks_passed, runnable)`: {gate: (applicability, reason, trigger source)}.

Standard library only. It imports nothing from the harness.
"""
from __future__ import annotations

import re
from pathlib import Path

AGENTS = (
    "validator",
    "backend-code-review",
    "backend-architecture-review",
    "frontend-code-review",
    "frontend-architecture-review",
    "qa",
    "probe",
    "performance",
    "security",
    "infrastructure",
    "detail-analyst",
    "reviewer",
)
SPECIALISTS = AGENTS[1:10]
# The gate that uses the running application. It is the only one that needs something started for it, so it runs only
# where a program does that (review.py, on these runtimes) and the project says how; a plan written before it existed
# does not list it.
PROBE = "probe"
PROBE_RUNTIMES = ("claude",)
PROBE_TRIGGERS = ("BEHAVIORAL", "DATA_INTEGRITY", "MIGRATION", "COMPATIBILITY", "USER_IMPACT")
# Gates whose answer depends on the code and the accepted behavior, not on how the design is written down.
JUDGE_CODE = ("backend-code-review", "frontend-code-review", "qa", "probe", "performance", "security")
ARCHITECTURE_REVIEWS = ("backend-architecture-review", "frontend-architecture-review")
# Gates that keep a passing result after an edit to what they do not judge. Decided from the paths and the sections that
# were edited, never from what anyone says about the edit. The gates that read everything are not here.
KEEPABLE = JUDGE_CODE + ARCHITECTURE_REVIEWS

WORK_MODES = {
    "DISCOVERY": "Understanding an existing system or requirement. No implementation gates.",
    "ARCHITECTURE_ONLY": "Requirements or architecture work with no implementation.",
    "IMPLEMENTATION": "Production code, configuration or tests are being changed.",
    "REVIEW_ONLY": "Reviewing existing implementation without modifying it.",
    "REMEDIATION": "Fixing known findings, including adding missing test evidence.",
    "MIGRATION": "Schema, platform or architecture migration where old and new states coexist.",
    "RELEASE_ONLY": "Deployment, release or configuration work with no new application behavior.",
}
SCOPES = {
    "DOCUMENTATION": "Documentation only.",
    "REQUIREMENTS": "Requirements or acceptance criteria.",
    "SOFTWARE_ARCHITECTURE": "System-level choices: boundaries, data ownership, events, topology.",
    "BACKEND": "Domain or application behavior, HTTP/API implementation, persistence, server-side authorization.",
    "FRONTEND": "UI behavior, hooks and state, frontend adapters, browser interactions.",
    "FULL_STACK": "One accepted behavior crosses frontend and backend. Not merely because the repository has both.",
    "DATA": "Data model or data ownership.",
    "DATABASE": "Schema, constraints, indexes, queries at the database level.",
    "API_CONTRACT": "A request or response shape other components depend on.",
    "EVENTING": "Events, queues, asynchronous messaging.",
    "SECURITY": "The change is itself security work.",
    "PERFORMANCE": "The change is itself performance work.",
    "INFRASTRUCTURE": "IaC, cloud or PaaS, Kubernetes, runtime configuration, IAM or network.",
    "CI_CD": "Build, test or deploy workflow mechanics.",
    "DEPLOYMENT": "How and where the system is deployed.",
    "MIGRATION": "Old and new states coexist, or staged compatibility matters.",
    "OBSERVABILITY": "Logging, metrics, tracing, alerting.",
    "TEST_ONLY": "Production behavior is unchanged; only tests or evidence are modified.",
    "CONFIGURATION": "Application configuration.",
    "DEPENDENCY": "Third-party dependency added, removed or upgraded.",
}
TRIGGERS = {
    "BEHAVIORAL": (
        "new user or business behavior; changed validation; changed state transition; error or recovery behavior; "
        "multi-step workflow; browser-only interaction; changed test evidence for existing behavior",
        "QA",
    ),
    "ARCHITECTURE": (
        "new module or service boundary; new port or adapter abstraction; new shared or global state ownership; "
        "new transaction owner; new event architecture; new deployment topology; new compatibility seam",
        "the Architecture Review of the affected layer",
    ),
    "SECURITY": (
        "the change alters how the system decides who may do what: authentication or authorization logic, "
        "a tenant-isolation rule, a privilege or role; or it opens something new: a public entry point, a webhook, "
        "file upload or download, a redirect or callback, a third-party script or provider, rendering of "
        "user-generated HTML, IAM or network exposure; or it newly stores, logs or sends sensitive or personal "
        "data or a secret. Not merely because the code runs behind authentication or reads tenant-scoped data: "
        "a validated parameter added to an existing protected endpoint, with its access rules unchanged, is not a trigger",
        "Security",
    ),
    "DATA_INTEGRITY": (
        "database write semantics; financial or destructive operation; idempotency; concurrency; lost-update risk; "
        "schema constraint; data ownership",
        "QA",
    ),
    "MIGRATION": (
        "schema migration; dual read or write; backfill; compatibility facade; old and new version coexistence; "
        "platform migration",
        "Backend Architecture Review, QA and Infrastructure",
    ),
    "PERFORMANCE": (
        "accepted latency, throughput, Core Web Vitals, bundle or memory target; measured regression; "
        "large data growth; load or capacity requirement; known performance-sensitive path. "
        "Not merely because the code contains a loop",
        "Performance",
    ),
    "INFRASTRUCTURE": (
        "IaC; CI/CD; cloud runtime; Kubernetes; new environment variable or secret; deployment strategy; "
        "health or readiness; backup or recovery; autoscaling",
        "Infrastructure",
    ),
    "COMPATIBILITY": (
        "public API change; event or schema version; mixed-version deployment; client and server rollout order; "
        "backward compatibility",
        "QA",
    ),
    "USER_IMPACT": (
        "critical path; revenue or entitlement; destructive action; authentication; accessibility-critical interaction",
        "QA",
    ),
    "OPERABILITY": (
        "background job; queue or worker; reconciliation; alerting; runbook; startup or shutdown",
        "nothing by itself; Infrastructure becomes conditional",
    ),
}
LAYERS = ("backend", "frontend")

DESIGN_TRIGGERS = ("ARCHITECTURE", "SECURITY", "DATA_INTEGRITY", "MIGRATION", "COMPATIBILITY")
# What reverting the commit does not undo. `--undo` is for a change where none of these is true.
HARD_TO_UNDO = {
    "ACCESS": "it changes who may do what, how someone proves who they are, or a control that protects the system",
    "STORED_DATA": "it deletes, rewrites or converts data that already exists",
    "NEW_DATA": "once it is used, the previous version would misread or lose what the new one wrote",
    "CALLERS": "it removes or changes something that callers outside this repository already use; adding to it is not this",
    "OUTSIDE": "it does something outside the system that cannot be called back: moves money, sends messages, shows data to someone "
               "who could not see it before; a file or an answer given to someone who may already read that data is not this",
    "FOUNDATION": "it settles what later work is built on: the framework, the database, a service boundary, the way tenants are separated",
}

# Statements in a migration that destroy or rewrite what is stored, in SQL and in the common migration libraries.
DESTRUCTIVE = re.compile(
    r"\bDROP\s+(?:TABLE|COLUMN|SCHEMA|DATABASE)\b|\bTRUNCATE\b|\bDELETE\s+FROM\b|\bUPDATE\s+(?!SET\b)[\w.\"`\[\]]+\s+SET\b"
    r"|\bRENAME\s+(?:TO|COLUMN)\b|\bALTER\s+COLUMN\s+\S+\s+(?:SET\s+DATA\s+)?TYPE\b"
    r"|\b(?:drop_table|drop_column|rename_table|remove_column|rename_column|change_column|dropTable|dropColumn|removeColumn"
    r"|renameTable|renameColumn|RemoveField|DeleteModel|RenameField|RenameModel|AlterField)\b", re.I)
# Where a migration file starts to say how it is undone: that half is supposed to drop things.
UNDO_HALF = re.compile(r"^\s*(?:def\s+(?:downgrade|down)\b|(?:export\s+)?(?:async\s+)?function\s+down\b|exports\.down\b"
                       r"|(?:public\s+)?async\s+down\b|export\s+const\s+down\b|--\s*(?:\+goose\s+down|migrate:down|\+migrate\s+down))", re.I | re.M)
UNDO_FILE = re.compile(r"(^|/)(undo|down|rollback|revert)s?/|[._-](undo|down|rollback)\.\w+$", re.I)
ACCESS_CODE = re.compile(r"(^|/)(auth|authn|authz|authentication|authorization|permissions?|rbac|acl|oauth)(/|\.\w+$)", re.I)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|[._-](test|spec)\.\w+$", re.I)
NOT_BUILDING = ("DISCOVERY", "REVIEW_ONLY")

DEEP_AGENTS = ("security", "backend-architecture-review", "frontend-architecture-review", "reviewer")

# Changes that cannot simply be merged: something has to happen in order, be verified and be undoable.
ROLLOUT_TRIGGERS = ("MIGRATION", "INFRASTRUCTURE", "DATA_INTEGRITY")
ROLLOUT_MODES = ("MIGRATION", "RELEASE_ONLY")

# Signals read from the changed files. They are added to the plan even when the
# classification omits them, so a small diff cannot hide them; each can only be
# dropped with an explicit, recorded --dismiss.
PATH_SIGNALS = (
    ("MIGRATION", "schema or migration file changed",
     lambda p: "/migrations/" in f"/{p}" or p.endswith((".sql", "schema.prisma")) or "/alembic/" in f"/{p}"),
    ("INFRASTRUCTURE", "CI/CD, container or infrastructure file changed",
     lambda p: p.startswith(".github/workflows/") or p.endswith((".tf", ".tfvars"))
     or Path(p).name in ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", ".gitlab-ci.yml", "Jenkinsfile")
     or p.startswith(("k8s/", "kubernetes/", "helm/", "terraform/", "infra/"))),
)

# What every change is judged for: (pillar, the gates that judge it, the triggers that route the ones that are not
# always there). Quality is judged on every change; the security scan runs on every change; the specialists for
# security, performance and scalability run when the change's risk calls for them. The final gate says which did.
PILLARS = (
    ("quality", ("validator", "backend-code-review", "frontend-code-review", "qa", "probe", "detail-analyst", "reviewer"), ()),
    ("security", ("security",), ("SECURITY",)),
    ("performance", ("performance",), ("PERFORMANCE",)),
    ("scalability", ("performance", "infrastructure"), ("PERFORMANCE", "INFRASTRUCTURE")),
)

IMPLEMENTING = ("IMPLEMENTATION", "REMEDIATION", "MIGRATION", "RELEASE_ONLY")
NO_CODE = ("DISCOVERY", "ARCHITECTURE_ONLY")
BACKEND_SIDE = ("BACKEND", "FULL_STACK", "DATABASE", "DATA", "EVENTING", "MIGRATION", "SOFTWARE_ARCHITECTURE")
FRONTEND_SIDE = ("FRONTEND", "FULL_STACK")
QA_TRIGGERS = ("BEHAVIORAL", "DATA_INTEGRITY", "MIGRATION", "COMPATIBILITY", "USER_IMPACT")
INFRA_SCOPES = ("INFRASTRUCTURE", "CI_CD", "DEPLOYMENT")

# --------------------------------------------------------------------------- routing rules


def route(work_mode: str, scopes: list[str], triggers: list[dict]) -> dict[str, tuple[str, str, str]]:
    """Return {agent: (applicability, reason, trigger_source)}."""
    scope_set = set(scopes)
    dims = {t["dimension"] for t in triggers}
    implementing = work_mode in IMPLEMENTING
    no_code = work_mode in NO_CODE
    review_only = work_mode == "REVIEW_ONLY"
    test_only = "TEST_ONLY" in scope_set
    docs_only = scope_set <= {"DOCUMENTATION", "REQUIREMENTS"}
    backend = bool(scope_set & {"BACKEND", "FULL_STACK"})
    frontend = bool(scope_set & set(FRONTEND_SIDE))
    backend_side = bool(scope_set & set(BACKEND_SIDE))

    def layers_of(dimension: str) -> set[str]:
        """Layers a trigger applies to; an unqualified trigger applies to every layer in scope."""
        found: set[str] = set()
        for trigger in triggers:
            if trigger["dimension"] == dimension:
                found |= {trigger["layer"]} if trigger.get("layer") else set(LAYERS)
        return found

    out: dict[str, tuple[str, str, str]] = {}

    # Validator
    if no_code:
        out["validator"] = ("NOT_APPLICABLE", f"{work_mode} work has no implementation to check mechanically.", "")
    elif docs_only:
        out["validator"] = ("NOT_TRIGGERED", "Documentation-only change.", "")
    elif review_only:
        out["validator"] = ("CONDITIONAL", "Review of existing code; run only if mechanical evidence is requested.", "REVIEW_ONLY")
    else:
        out["validator"] = ("REQUIRED", "Implementation, tests or configuration changed; mechanical checks run first.", work_mode)

    # Code reviews
    for agent, in_scope, label in (
        ("backend-code-review", backend, "backend"),
        ("frontend-code-review", frontend, "frontend"),
    ):
        if not in_scope:
            out[agent] = ("NOT_APPLICABLE", f"No {label} scope in this change.", "")
        elif no_code:
            out[agent] = ("NOT_APPLICABLE", f"{work_mode} work has no {label} implementation to review.", "")
        elif test_only:
            out[agent] = ("NOT_TRIGGERED", f"Test-only change; {label} production behavior is unchanged.", "")
        elif docs_only:
            out[agent] = ("NOT_TRIGGERED", "Documentation-only change.", "")
        elif review_only:
            out[agent] = ("CONDITIONAL", f"Review-only work; run if a {label} code review was requested.", "REVIEW_ONLY")
        else:
            out[agent] = ("REQUIRED", f"{label.capitalize()} production behavior changed.", label.upper())

    # Architecture reviews
    architecture_layers = layers_of("ARCHITECTURE")
    for agent, in_scope, layer in (
        ("backend-architecture-review", backend_side, "backend"),
        ("frontend-architecture-review", frontend, "frontend"),
    ):
        if not in_scope:
            out[agent] = ("NOT_APPLICABLE", f"No {layer} scope in this change.", "")
        elif layer == "backend" and "MIGRATION" in dims and not no_code:
            out[agent] = ("REQUIRED", "Migration seam: compatibility and data ownership need architecture review.", "MIGRATION")
        elif layer in architecture_layers:
            if no_code:
                out[agent] = ("CONDITIONAL", "Design work; validate with architecture skills, review once implemented.", "ARCHITECTURE")
            else:
                out[agent] = ("REQUIRED", f"Architecture trigger on the {layer} layer.", "ARCHITECTURE")
        elif layer == "backend" and "DATA_INTEGRITY" in dims and not no_code:
            out[agent] = ("CONDITIONAL", "Data-integrity risk; required only if transaction or data ownership changed.", "DATA_INTEGRITY")
        else:
            out[agent] = ("NOT_TRIGGERED", f"No architecture trigger on the {layer} layer.", "")

    # QA
    qa_dims = sorted(dims & set(QA_TRIGGERS))
    if no_code:
        out["qa"] = ("NOT_APPLICABLE", f"{work_mode} work has no implemented behavior to test.", "")
    elif review_only:
        out["qa"] = ("CONDITIONAL", "Review-only work; run if test-evidence review was requested.", "REVIEW_ONLY")
    elif test_only:
        out["qa"] = ("REQUIRED", "Test evidence changed; QA judges whether it is sufficient and meaningful.", "TEST_ONLY")
    elif qa_dims:
        out["qa"] = ("REQUIRED", "Accepted behavior or its risk profile changed.", "+".join(qa_dims))
    else:
        out["qa"] = ("NOT_TRIGGERED", "No behavioral, data-integrity, migration, compatibility or user-impact trigger.", "")

    # Probe: decided in `required_gates`, which knows the lane and whether the application can be started.
    out[PROBE] = ("NOT_TRIGGERED", "Nothing starts the application for this change.", "")

    # Performance
    if "PERFORMANCE" in dims:
        state = "CONDITIONAL" if no_code else "REQUIRED"
        out["performance"] = (state, "Performance trigger declared.", "PERFORMANCE")
    else:
        out["performance"] = ("NOT_TRIGGERED", "No performance target, measured regression, or performance-sensitive path.", "")

    # Security
    if "SECURITY" in dims:
        state = "CONDITIONAL" if work_mode == "DISCOVERY" else "REQUIRED"
        out["security"] = (state, "Security trigger declared; change size does not reduce this.", "SECURITY")
    else:
        out["security"] = ("NOT_TRIGGERED", "No trust-boundary, authorization, tenancy, secret or sensitive-data trigger.", "")

    # Infrastructure
    infra_sources = sorted((dims & {"INFRASTRUCTURE", "MIGRATION"}) | (scope_set & set(INFRA_SCOPES)))
    if infra_sources:
        state = "CONDITIONAL" if no_code else "REQUIRED"
        out["infrastructure"] = (state, "Infrastructure, CI/CD, deployment or migration-rollout concern.", "+".join(infra_sources))
    elif "OPERABILITY" in dims:
        out["infrastructure"] = ("CONDITIONAL", "Operability concern; required only if runtime or deployment changes.", "OPERABILITY")
    else:
        out["infrastructure"] = ("NOT_TRIGGERED", "No infrastructure, CI/CD, deployment or migration trigger.", "")

    # Detail Analyst and Reviewer
    if implementing and not test_only and not docs_only:
        out["detail-analyst"] = ("REQUIRED", "Cross-artifact completeness before Reviewer.", "PRE_PR_READINESS")
    else:
        out["detail-analyst"] = ("CONDITIONAL", "Run only if spec, test or documentation propagation is in question.", "")
    if implementing and not docs_only:
        out["reviewer"] = ("REQUIRED", "Integrates gate results before the Final Pre-PR Gate.", "PRE_PR_READINESS")
    elif no_code:
        out["reviewer"] = ("NOT_TRIGGERED", f"{work_mode} work is not moving toward a pull request.", "")
    else:
        out["reviewer"] = ("CONDITIONAL", "Run if the work is moving toward the pre-PR path.", "")
    return out



def irreversible(root: Path, paths: list[str], triggers: list[dict]) -> list[str]:
    """What the changed files show that a revert would not undo."""
    found = []
    for path in paths:
        if not any(matches(path) for dimension, _, matches in PATH_SIGNALS if dimension == "MIGRATION"):
            continue
        if UNDO_FILE.search(path) or TEST_PATH.search(path) or not (root / path).is_file():
            continue
        text = (root / path).read_text(encoding="utf-8", errors="replace")
        half = UNDO_HALF.search(text)
        text = re.sub(r"/\*.*?\*/", " ", text[:half.start()] if half else text, flags=re.S)
        text = re.sub(r"(--|#|//).*", " ", text)
        statements = list(dict.fromkeys(" ".join(m.group(0).split()) for m in DESTRUCTIVE.finditer(text)))
        if statements:
            found.append(f"{path} changes or removes stored data ({', '.join(statements[:3])})")
    if any(t["dimension"] == "SECURITY" for t in triggers):
        access = [p for p in paths if ACCESS_CODE.search(p) and not TEST_PATH.search(p) and not p.endswith((".md", ".txt"))]
        if access:
            found.append("the code that decides who may do what changes (" + ", ".join(access[:3]) + ")")
    return found


def probing(work_mode: str, scopes: list[str], triggers: list[dict], lane_name: str, runnable: bool) -> tuple[str, str, str]:
    """Whether the change is used while it runs: a change of behavior behind an HTTP interface, in a project that says
    how it is started, on a runtime where a program starts it."""
    dims = sorted({t["dimension"] for t in triggers} & set(PROBE_TRIGGERS))
    scope_set = set(scopes)
    if work_mode not in IMPLEMENTING or scope_set <= {"DOCUMENTATION", "REQUIREMENTS"} or "TEST_ONLY" in scope_set \
            or not scope_set & {"BACKEND", "FULL_STACK"}:
        return "NOT_APPLICABLE", "No backend behavior was implemented in this change.", ""
    if lane_name not in ("SPEC", "DESIGN") or not dims:
        return "NOT_TRIGGERED", "No behavioral, data-integrity, migration, compatibility or user-impact risk in a SPEC or DESIGN change.", ""
    if not runnable:
        return "NOT_TRIGGERED", ("Nobody used the running application: .harness/project.yaml has no confirmed `run:` block, "
                                 "or this runtime has no program that starts it."), ""
    return "REQUIRED", "Behavior changed: the application is started and used from outside.", "+".join(dims)


def required_gates(work_mode: str, scopes: list[str], triggers: list[dict], lane_name: str, checks_passed: bool,
                   runnable: bool = False) -> dict[str, tuple[str, str, str]]:
    """The routing rules, and then less of them for a change that can be taken back.

    Outside the DESIGN lane every gate that judges the code or a declared risk still runs. What goes is the
    second look at what something else already answers for.
    """
    out = route(work_mode, scopes, triggers)
    out[PROBE] = probing(work_mode, scopes, triggers, lane_name, runnable)
    if lane_name in ("DESIGN", "NONE"):
        return out
    if out["validator"][0] == "REQUIRED" and checks_passed:
        out["validator"] = ("ALREADY_SATISFIED", "check.py ran every check the project lists on this version, and all pass.", "CHECKS")
    if out["detail-analyst"][0] == "REQUIRED":
        out["detail-analyst"] = ("NOT_TRIGGERED", f"{lane_name} lane: Reviewer checks that specification, tests and documentation agree.", "")
    without = route(work_mode, scopes, [t for t in triggers if t["dimension"] != "MIGRATION"])
    for agent in ("backend-architecture-review", "infrastructure"):
        if out[agent][0] == "REQUIRED" and without[agent][0] != "REQUIRED":
            out[agent] = ("NOT_TRIGGERED", "The migration can be undone; code review and QA judge it, the release gate asks for its rollout.", "")
    return out


# --------------------------------------------------------------------------- what route.py reads

NAME = "software"
GATES = AGENTS
FIRST = "validator"            # reports the project's checks; passes by itself when they all pass outside DESIGN
INTEGRATOR = "detail-analyst"  # reads the reports of the specialists
FINAL = "reviewer"             # reads every report, and says which reported risks are the same one
LIVE = PROBE                   # needs the application started for it
LIVE_RUNTIMES = PROBE_RUNTIMES
ADDED_LATER = (PROBE,)         # a plan written before these gates existed does not list them, and is still a plan
JUDGE_DESIGN = ARCHITECTURE_REVIEWS   # keep a result after an edit, except to the design
OWNS_ROLLOUT = "infrastructure"       # while it is in the plan, the other gates do not judge the rollout
DEEP = DEEP_AGENTS
MUTANTS = "qa"                 # is given the changes to the added lines that the tests did not notice
DESIGN_MODES = ("MIGRATION", "ARCHITECTURE_ONLY")
# What the scan of the added lines finds, as a risk trigger: {kind: (dimension, how the evidence starts)}.
SCAN_SIGNALS = {"risky": ("SECURITY", "the security scan found "), "slow": ("PERFORMANCE", "the scan found ")}
PILLAR_NOTES = {"security": "added lines scanned for secrets and risky patterns; ",
                "performance": "added lines scanned for queries in loops and unbounded reads; "}
CHECKS_PILLAR = "quality"      # the pillar the project's checks, pinned tests and mutation testing count for
WITHOUT_INTEGRATOR = ("The plan does not require Detail Analyst: check as well that the specification, the tests and "
                      "the documentation agree with the code.\n")
VOCABULARY_NOTES = ("Change size is not a trigger. A one-line change to an authorization check is a SECURITY trigger.",
                    'Qualify ARCHITECTURE with a layer when only one is affected: --trigger "ARCHITECTURE@backend=..."')
gates = required_gates
