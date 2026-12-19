"""Describe a project from its files: new or existing, its stack, and the commands that check it.

Nothing here runs project code or calls a model. The result is written to
`.harness/project.yaml` so that every agent starts from the same facts instead
of rediscovering them, and so that the commands that judge a change are not
chosen by the agent being judged.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SKIP_DIRS = {
    ".git", "node_modules", "vendor", "dist", "build", "out", "target", "coverage", ".venv", "venv",
    "__pycache__", ".next", ".turbo", ".cache", ".idea", ".vscode",
    ".harness", ".agents", ".claude", ".codex", ".cursor", ".opencode", ".omp",
}
LANGUAGES = {
    ".ts": "typescript", ".tsx": "typescript", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".py": "python", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".rb": "ruby",
    ".cs": "csharp", ".php": "php", ".swift": "swift",
}
TEST_FILE = re.compile(r"(\.|_)(test|spec)\.[a-z]+$|^test_.*\.py$|_test\.go$|Tests?\.(java|kt|cs)$")
# A project with this many source files or fewer is treated as new: there is no code to learn conventions from.
GREENFIELD_MAX_SOURCE_FILES = 3
MAX_FILES_SCANNED = 20000

NODE_LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"),
                  ("package-lock.json", "npm"))
NODE_FRAMEWORKS = {
    "react": "react", "next": "next", "vue": "vue", "svelte": "svelte", "@angular/core": "angular",
    "express": "express", "fastify": "fastify", "@nestjs/core": "nestjs", "hono": "hono",
    "@prisma/client": "prisma", "prisma": "prisma", "drizzle-orm": "drizzle", "typeorm": "typeorm",
    "vite": "vite", "tailwindcss": "tailwind", "vitest": "vitest", "jest": "jest",
    "@playwright/test": "playwright", "cypress": "cypress", "eslint": "eslint", "typescript": "typescript",
    "@biomejs/biome": "biome",
}
PYTHON_FRAMEWORKS = ("fastapi", "django", "flask", "sqlalchemy", "pydantic", "pytest", "ruff", "black", "mypy", "pyright")
PHP_PACKAGES = {
    "laravel/framework": "laravel", "symfony/framework-bundle": "symfony", "phpunit/phpunit": "phpunit", "pestphp/pest": "pest",
    "phpstan/phpstan": "phpstan", "larastan/larastan": "phpstan", "nunomaduro/larastan": "phpstan", "vimeo/psalm": "psalm",
    "laravel/pint": "pint", "friendsofphp/php-cs-fixer": "php-cs-fixer", "squizlabs/php_codesniffer": "phpcs",
}
RUBY_GEMS = ("rails", "sinatra", "rspec", "rspec-rails", "minitest", "rubocop", "sorbet", "standard")
NODE_SCRIPTS = {
    "test": ("test", "test:unit"),
    "lint": ("lint",),
    "typecheck": ("typecheck", "type-check", "check-types", "tsc"),
    "build": ("build",),
    # Only a script that checks: one named `format` usually rewrites the files, which a check must not do.
    "format": ("format:check", "format-check", "check-format", "check:format", "fmt:check", "prettier:check"),
}
# Building these checks their types: a project written in them has no separate type checker to run.
# `.harness/bin/check.py` keeps the same list, because it runs where this package is not installed.
CHECKED_BY_THE_COMPILER = {"go", "rust", "java", "kotlin", "csharp", "swift"}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e"}
# Directories two levels down are what a person means by "where things go" in most repositories.
LAYOUT_DEPTH = 2
LAYOUT_MAX = 8
DOC_FILES = ("README.md", "CONTRIBUTING.md", "ARCHITECTURE.md", "AGENTS.md", "CLAUDE.md", "docs/conventions.md",
             "docs/adr", "docs/architecture", "openspec")
CI_FILES = ((".github/workflows", "github-actions"), (".gitlab-ci.yml", "gitlab-ci"), (".circleci", "circleci"),
            ("Jenkinsfile", "jenkins"), ("azure-pipelines.yml", "azure-pipelines"), ("bitbucket-pipelines.yml", "bitbucket"))


def walk(root: Path):
    """Yield project files, skipping dependencies, build output and the harness itself."""
    seen = 0
    stack = [root]
    while stack:
        try:
            entries = sorted(stack.pop().iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name not in SKIP_DIRS:
                    stack.append(entry)
            elif entry.is_file():
                seen += 1
                if seen > MAX_FILES_SCANNED:
                    return
                yield entry


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def expected_checks(languages: list[str]) -> tuple[str, ...]:
    """The checks whose absence is worth reporting for a project in these languages."""
    compiled = bool(languages) and set(languages) <= CHECKED_BY_THE_COMPILER
    return ("test", "lint") if compiled else ("test", "lint", "typecheck")


def recorded_languages(text: str) -> list[str]:
    """The languages listed in the text of a saved `.harness/project.yaml`."""
    block = re.search(r"^languages:[ \t]*\n((?:[ \t]+-.*\n?)+)", text, re.M)
    return re.findall(r"-\s*[\"']?([\w+#]+)", block.group(1)) if block else []


def manifest_of(path: Path) -> dict:
    try:
        data = json.loads(read(path))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def workspace_patterns(root: Path, package: dict) -> list[str]:
    """The folders the workspace declares, as written: in package.json, or in pnpm-workspace.yaml."""
    declared = package.get("workspaces")
    if isinstance(declared, dict):  # yarn's long form
        declared = declared.get("packages")
    patterns = [p for p in declared if isinstance(p, str)] if isinstance(declared, list) else []
    pnpm = read(root / "pnpm-workspace.yaml") + "\n"
    inline = re.search(r"^packages:[ \t]*\[(.*?)\]", pnpm, re.M | re.S)
    if inline:
        patterns += re.findall(r"""[^\s,"']+""", inline.group(1))
    block = re.search(r"^packages:[ \t]*\n((?:[ \t]*(?:-.*|#.*)?\n)*)", pnpm, re.M)
    if block:
        patterns += re.findall(r"""^[ \t]*-[ \t]*["']?([^"'#\s]+)""", block.group(1), re.M)
    return patterns


def in_pattern(folder: str, pattern: str) -> bool:
    """Whether a folder is one the pattern names: `*` is one level, `**` any number of them."""
    parts = re.split(r"(\*\*/?|\*)", pattern.removeprefix("./").strip("/"))
    regex = "".join({"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(part, re.escape(part)) for part in parts)
    return re.fullmatch(regex, folder) is not None


def node_packages(root: Path, patterns: list[str]) -> dict[str, dict]:
    """{folder: manifest} of the packages inside the project: the declared workspaces or, with none declared, those up to
    two levels down. Installed dependencies are never among them: their manifests describe other projects."""
    folders = sorted(path.parent.relative_to(root).as_posix() for path in walk(root)
                     if path.name == "package.json" and path.parent != root)
    if patterns:
        wanted = [p for p in patterns if not p.startswith("!")]
        refused = [p[1:] for p in patterns if p.startswith("!")]
        folders = [f for f in folders if any(in_pattern(f, p) for p in wanted) and not any(in_pattern(f, p) for p in refused)]
    else:
        folders = [f for f in folders if f.count("/") < 2]
    return {folder: manifest_of(root / folder / "package.json") for folder in folders}


def scripts_of(package: dict) -> dict:
    return package["scripts"] if isinstance(package.get("scripts"), dict) else {}


def workspace_check(manager: str, check: str, names: tuple[str, ...], packages: dict[str, dict], found: dict) -> None:
    """A check that only the packages of a workspace declare, as one command run from the root."""
    name = next((n for n in names if any(n in scripts_of(p) for p in packages.values())), None)
    if not name:
        return
    having = [folder for folder, package in packages.items() if name in scripts_of(package)]
    if any("no test specified" in str(scripts_of(packages[folder])[name]) for folder in having):
        return
    command = None
    if manager == "npm":
        command = f"npm run {name} --workspaces --if-present"
    elif manager == "pnpm":
        command = f"pnpm -r run {name}"
    elif manager == "yarn" and len(having) == 1 and isinstance(packages[having[0]].get("name"), str):
        command = f"yarn workspace {packages[having[0]]['name']} run {name}"
    if command:
        found["checks"].setdefault(check, {"command": command, "source": f"script `{name}` in {', '.join(having)}"})
    else:
        found["notes"].append(f"script `{name}` exists in {', '.join(having)} but not at the root; "
                              f"add the command that runs it under checks as {check}")


def node(root: Path, found: dict) -> None:
    manifest = root / "package.json"
    if not manifest.is_file():
        return
    try:
        package = json.loads(read(manifest))
    except json.JSONDecodeError:
        found["notes"].append("package.json is not valid JSON; node commands were not detected")
        return
    if not isinstance(package, dict):
        return
    manager = next((name for lock, name in NODE_LOCKFILES if (root / lock).exists()), None)
    declared = str(package.get("packageManager") or "").split("@")[0]
    manager = manager or declared or "npm"
    found["package_managers"].append(manager)
    # A pnpm-workspace.yaml may hold only settings: it is a workspace when it names packages.
    patterns = workspace_patterns(root, package)
    found["workspaces"] = bool(patterns)
    packages = node_packages(root, patterns)
    dependencies: dict = {}
    for data in [package, *packages.values()]:
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            if isinstance(data.get(key), dict):
                dependencies.update(data[key])
    found["frameworks"] += sorted({label for name, label in NODE_FRAMEWORKS.items() if name in dependencies})
    scripts = scripts_of(package)
    run = f"{manager} run" if manager != "yarn" else "yarn"
    for check, names in NODE_SCRIPTS.items():
        name = next((n for n in names if n in scripts), None)
        if not name:
            if found["workspaces"]:
                workspace_check(manager, check, names, packages, found)
            continue
        if check == "test" and "no test specified" in str(scripts[name]):
            continue
        command = f"{manager} test" if name == "test" else f"{run} {name}"
        found["checks"].setdefault(check, {"command": command, "source": f"package.json script `{name}`"})


def mypy_has_targets(root: Path) -> bool:
    """Whether mypy's own configuration says what to check. A path on the command line would replace it."""
    for name, section in (("mypy.ini", "mypy"), (".mypy.ini", "mypy"), ("pyproject.toml", "tool.mypy"), ("setup.cfg", "mypy")):
        match = re.search(rf"^\[{re.escape(section)}\][^\n]*\n(.*?)(?=^\[|\Z)", read(root / name), re.M | re.S)
        if match:  # mypy reads only the first of these that configures it
            return bool(re.search(r"^\s*(?:files|packages|modules)\s*=", match.group(1), re.M))
    return False


def documented(root: Path, command: str) -> str | None:
    """The file where the project tells people, or its CI, to run this command."""
    files = [root / name for name in ("README.md", "CONTRIBUTING.md", ".pre-commit-config.yaml", ".gitlab-ci.yml")]
    files += sorted((root / ".github/workflows").glob("*.y*ml"))
    return next((path.relative_to(root).as_posix() for path in files if command in read(path)), None)


def python(root: Path, found: dict) -> None:
    sources = [name for name in ("pyproject.toml", "requirements.txt", "requirements-dev.txt", "setup.cfg", "setup.py")
               if (root / name).is_file()]
    if not sources:
        return
    text = "\n".join(read(root / name) for name in sources).lower()
    manager = ("uv" if (root / "uv.lock").exists() else "poetry" if (root / "poetry.lock").exists()
               else "pdm" if (root / "pdm.lock").exists() else "pip")
    found["package_managers"].append(manager)
    present = [name for name in PYTHON_FRAMEWORKS if re.search(rf"(^|[^a-z0-9_-]){name}([^a-z0-9_-]|$)", text)]
    found["frameworks"] += present
    prefix = {"uv": "uv run ", "poetry": "poetry run ", "pdm": "pdm run "}.get(manager, "")
    where = ", ".join(sources)
    if "pytest" in present:
        found["checks"].setdefault("test", {"command": f"{prefix}pytest", "source": f"pytest in {where}"})
    if "ruff" in present:
        found["checks"].setdefault("lint", {"command": f"{prefix}ruff check .", "source": f"ruff in {where}"})
    if "black" in present:
        found["checks"].setdefault("format", {"command": f"{prefix}black --check .", "source": f"black in {where}"})
    elif "ruff" in present:
        # Ruff lints without formatting in many projects, so its format check needs a sign that this one formats with it.
        sign = f"[tool.ruff.format] in {where}" if "[tool.ruff.format]" in text else \
            documented(root, "ruff format --check") or documented(root, "id: ruff-format")
        if sign:
            found["checks"].setdefault("format", {"command": f"{prefix}ruff format --check .", "source": sign})
    for checker, command in (("mypy", "mypy" if mypy_has_targets(root) else "mypy ."), ("pyright", "pyright")):
        if checker in present:
            found["checks"].setdefault("typecheck", {"command": f"{prefix}{command}", "source": f"{checker} in {where}"})


def others(root: Path, found: dict) -> None:
    if (root / "go.mod").is_file():
        found["package_managers"].append("go")
        found["checks"].setdefault("test", {"command": "go test ./...", "source": "go.mod"})
        found["checks"].setdefault("lint", {"command": "go vet ./...", "source": "go.mod"})
        found["checks"].setdefault("build", {"command": "go build ./...", "source": "go.mod"})
    if (root / "Cargo.toml").is_file():
        found["package_managers"].append("cargo")
        found["checks"].setdefault("test", {"command": "cargo test", "source": "Cargo.toml"})
        found["checks"].setdefault("lint", {"command": "cargo clippy -- -D warnings", "source": "Cargo.toml"})
        found["checks"].setdefault("build", {"command": "cargo build", "source": "Cargo.toml"})
        found["checks"].setdefault("format", {"command": "cargo fmt --check", "source": "Cargo.toml"})
    if (root / "pom.xml").is_file():
        found["package_managers"].append("maven")
        found["checks"].setdefault("test", {"command": "mvn -q test", "source": "pom.xml"})
    if (root / "build.gradle").is_file() or (root / "build.gradle.kts").is_file():
        found["package_managers"].append("gradle")
        wrapper = "./gradlew" if (root / "gradlew").is_file() else "gradle"
        found["checks"].setdefault("test", {"command": f"{wrapper} test", "source": "gradle build file"})
    makefile = read(root / "Makefile")
    for check in ("test", "lint", "typecheck", "build"):
        if re.search(rf"^{check}:", makefile, re.M):
            found["checks"].setdefault(check, {"command": f"make {check}", "source": f"Makefile target `{check}`"})
    for target in ("format-check", "fmt-check", "check-format"):
        if re.search(rf"^{target}:", makefile, re.M):
            found["checks"].setdefault("format", {"command": f"make {target}", "source": f"Makefile target `{target}`"})


def php(root: Path, found: dict) -> None:
    manifest = root / "composer.json"
    if not manifest.is_file():
        return
    try:
        package = json.loads(read(manifest))
    except json.JSONDecodeError:
        found["notes"].append("composer.json is not valid JSON; PHP commands were not detected")
        return
    if not isinstance(package, dict):
        return
    found["package_managers"].append("composer")
    required = {**(package.get("require") if isinstance(package.get("require"), dict) else {}),
                **(package.get("require-dev") if isinstance(package.get("require-dev"), dict) else {})}
    present = list(dict.fromkeys(label for name, label in PHP_PACKAGES.items() if name in required))
    found["frameworks"] += present
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    for check, names in (("test", ("test",)), ("lint", ("lint",)), ("typecheck", ("analyse", "analyze", "phpstan", "stan")),
                         ("format", ("format:check", "format-check", "cs:check", "pint:test"))):
        name = next((n for n in names if n in scripts), None)
        if name:
            found["checks"].setdefault(check, {"command": f"composer run-script {name}", "source": f"composer.json script `{name}`"})
    tools = (
        ("test", "laravel", "php artisan test", (root / "artisan").is_file()), ("test", "pest", "vendor/bin/pest", True),
        ("test", "phpunit", "vendor/bin/phpunit", True), ("typecheck", "phpstan", "vendor/bin/phpstan analyse", True),
        ("typecheck", "psalm", "vendor/bin/psalm", True), ("lint", "phpcs", "vendor/bin/phpcs", True),
        ("format", "pint", "vendor/bin/pint --test", True), ("format", "php-cs-fixer", "vendor/bin/php-cs-fixer fix --dry-run --diff", True),
    )
    for check, package_label, command, applies in tools:
        if package_label in present and applies:
            found["checks"].setdefault(check, {"command": command, "source": f"{package_label} in composer.json"})


def ruby(root: Path, found: dict) -> None:
    gemfile = read(root / "Gemfile")
    if not gemfile:
        return
    found["package_managers"].append("bundler")
    present = [gem for gem in RUBY_GEMS if re.search(rf"""^\s*gem\s+["']{re.escape(gem)}["']""", gemfile, re.M)]
    found["frameworks"] += present
    if "rspec" in present or "rspec-rails" in present:
        found["checks"].setdefault("test", {"command": "bundle exec rspec", "source": "rspec in Gemfile"})
    elif "rails" in present and (root / "bin/rails").is_file():
        found["checks"].setdefault("test", {"command": "bin/rails test", "source": "rails in Gemfile"})
    if "rubocop" in present:
        found["checks"].setdefault("lint", {"command": "bundle exec rubocop", "source": "rubocop in Gemfile"})
    elif "standard" in present:
        found["checks"].setdefault("lint", {"command": "bundle exec standardrb", "source": "standard in Gemfile"})
    if "sorbet" in present:
        found["checks"].setdefault("typecheck", {"command": "bundle exec srb tc", "source": "sorbet in Gemfile"})


def dotnet(root: Path, found: dict) -> None:
    solution = sorted(root.glob("*.sln")) or sorted(root.glob("*.csproj"))
    if not solution:
        return
    found["package_managers"].append("dotnet")
    source = solution[0].name
    found["checks"].setdefault("test", {"command": "dotnet test", "source": source})
    found["checks"].setdefault("build", {"command": "dotnet build", "source": source})
    found["checks"].setdefault("format", {"command": "dotnet format --verify-no-changes", "source": source})


def terraform(root: Path, found: dict) -> None:
    """Infrastructure as code is noted, not run: its commands need the tool, and often credentials, on every machine."""
    places = sorted({str(path.parent.relative_to(root)) for path in walk(root) if path.suffix == ".tf"})
    if not places:
        return
    found["frameworks"].append("terraform")
    where = places[0] if len(places) == 1 else f"{places[0]} and {len(places) - 1} more"
    found["notes"].append(f"Terraform files in {where}: where everyone has the tool, add `terraform fmt -check -recursive` and "
                          "`terraform validate` under checks; the security scan reads `.tf` changes either way")


def detect(project: Path) -> dict:
    """Return the project description. Deterministic for a given tree."""
    root = Path(project)
    counts: dict[str, int] = {}
    areas: dict[str, int] = {}
    source_files = test_files = beside = apart = 0
    for path in walk(root):
        language = LANGUAGES.get(path.suffix.lower())
        if not language:
            continue
        source_files += 1
        counts[language] = counts.get(language, 0) + 1
        parts = path.relative_to(root).parts
        area = "/".join(parts[:min(LAYOUT_DEPTH, len(parts) - 1)]) or "."
        areas[area] = areas.get(area, 0) + 1
        if TEST_FILE.search(path.name):
            test_files += 1
            if any(part in TEST_DIRS for part in parts[:-1]):
                apart += 1
            else:
                beside += 1
    tests = "none" if not test_files else "beside the code" if not apart else "in test directories" if not beside else "mixed"
    layout = [{"path": area, "source_files": n} for area, n in sorted(areas.items(), key=lambda item: (-item[1], item[0]))[:LAYOUT_MAX]]
    found: dict = {"package_managers": [], "frameworks": [], "checks": {}, "workspaces": False, "notes": []}
    node(root, found)
    python(root, found)
    php(root, found)
    ruby(root, found)
    dotnet(root, found)
    others(root, found)
    terraform(root, found)
    kind = "greenfield" if source_files <= GREENFIELD_MAX_SOURCE_FILES else "brownfield"
    missing = [check for check in expected_checks(sorted(counts)) if check not in found["checks"]]
    if kind == "brownfield" and missing:
        found["notes"].append("no command detected for: " + ", ".join(missing) + "; add it under checks or the Validator cannot run it")
    if kind == "brownfield" and not test_files:
        found["notes"].append("no test files found")
    return {
        "kind": kind,
        "source_files": source_files,
        "test_files": test_files,
        "languages": sorted(counts, key=lambda name: (-counts[name], name)),
        "package_managers": list(dict.fromkeys(found["package_managers"])),
        "frameworks": list(dict.fromkeys(found["frameworks"])),
        "workspaces": found["workspaces"],
        "tests": tests,
        "layout": layout,
        "docs": [name for name in DOC_FILES if (root / name).exists()],
        "ci": [label for path, label in CI_FILES if (root / path).exists()],
        "checks": {check: found["checks"][check] for check in ("test", "lint", "typecheck", "build", "format") if check in found["checks"]},
        "notes": found["notes"],
    }


RUN_HEADER = """# How the application is started for the Probe gate, which uses it while it runs. {port} is the port it must
# listen on; {data} is a directory that is empty at the start and deleted at the end: point the database at it.
# Nothing here is run until a person has read the commands and set `confirmed: true`.
"""


def run_proposal(root: Path, description: dict) -> dict | None:
    """A guess at how the project's HTTP application is started, for a person to correct and confirm. None when there is no sign of one."""
    managers = description.get("package_managers") or []
    package = manifest_of(root / "package.json")
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    if "start" in scripts:
        manager = next((name for name in ("pnpm", "yarn", "bun") if name in managers), "npm")
        return {"command": f"{manager} start", "ready": "/", "env": {"PORT": "{port}"}, "source": "start script in package.json"}
    for name in ("README.md", "Makefile", "Procfile", "Dockerfile", "pyproject.toml"):
        served = re.search(r"\buvicorn\s+([\w.]+:\w+)", read(root / name))
        if served:
            prefix = "uv run " if "uv" in managers else "poetry run " if "poetry" in managers else ""
            return {"command": f"{prefix}uvicorn {served.group(1)} --port {{port}}", "ready": "/", "env": {}, "source": f"uvicorn in {name}"}
    if (root / "go.mod").is_file() and (root / "main.go").is_file():
        return {"command": "go run .", "ready": "/", "env": {"PORT": "{port}"}, "source": "main.go"}
    return None


def render_run(proposal: dict) -> str:
    lines = [RUN_HEADER.rstrip("\n"), "run:", "  confirmed: false", f"  command: {quote(proposal['command'])}  # {proposal['source']}",
             f"  ready: {quote(proposal['ready'])}"]
    if proposal["env"]:
        lines.append("  env:")
        lines += [f"    {name}: {quote(value)}" for name, value in proposal["env"].items()]
    return "\n".join(lines) + "\n"


def run_block(text: str) -> str:
    """The `run:` block of a saved `.harness/project.yaml` with the comment above it, as written: a person owns it."""
    lines, kept, inside = text.splitlines(), [], False
    for index, line in enumerate(lines):
        if line.rstrip() == "run:":
            inside = True
            start = index
            while start > 0 and lines[start - 1].startswith("#") and lines[start - 1] in RUN_HEADER:
                start -= 1
            kept = lines[start:index + 1]
        elif inside and (line.startswith((" ", "#")) or not line.strip()):
            kept.append(line)
        elif inside:
            break
    return "\n".join(kept).rstrip() + "\n" if kept else ""


HEADER = """# Written by `gantry inspect --write` from the files of this project.
# Agents read it; they do not edit it. Correct a command here yourself when
# detection got it wrong, and rerun `gantry inspect --write` after changing
# the project's tooling (your corrections are overwritten, except the `run:` block).
"""


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render(description: dict) -> str:
    """Render the description as YAML that PyYAML and a person can both read."""
    lines = [HEADER.rstrip("\n")]
    for key in ("kind", "source_files", "test_files", "tests", "workspaces"):
        value = description[key]
        lines.append(f"{key}: {str(value).lower() if isinstance(value, bool) else quote(value) if isinstance(value, str) else value}")
    lines.append("layout: []" if not description["layout"] else "layout:")
    for area in description["layout"]:
        lines += [f"  - path: {quote(area['path'])}", f"    source_files: {area['source_files']}"]
    for key in ("languages", "package_managers", "frameworks", "docs", "ci", "notes"):
        items = description[key]
        lines.append(f"{key}: []" if not items else f"{key}:")
        lines += [f"  - {quote(item)}" for item in items]
    checks = description["checks"]
    lines.append("checks: {}" if not checks else "checks:")
    for name, check in checks.items():
        lines += [f"  {name}:", f"    command: {quote(check['command'])}", f"    source: {quote(check['source'])}"]
    return "\n".join(lines) + "\n"


def summary(description: dict) -> list[str]:
    """Lines for a person: what was found and what it means for the first run."""
    join = lambda items: ", ".join(items) or "none detected"
    lines = [
        f"Project: {description['kind']} ({description['source_files']} source files, {description['test_files']} test files)",
        f"  languages:        {join(description['languages'])}",
        f"  package managers: {join(description['package_managers'])}",
        f"  frameworks:       {join(description['frameworks'])}",
        f"  CI:               {join(description['ci'])}",
        f"  tests live:       {description['tests']}",
        f"  largest areas:    {join([area['path'] for area in description['layout'][:4]])}",
    ]
    for name in ("test", "lint", "typecheck", "build", "format"):
        check = description["checks"].get(name)
        if not check and name == "typecheck" and name not in expected_checks(description["languages"]):
            lines.append(f"  {name + ':':17} done by the compiler")
            continue
        lines.append(f"  {name + ':':17} {check['command'] + '  (' + check['source'] + ')' if check else 'not detected'}")
    lines += [f"  note: {note}" for note in description["notes"]]
    if "docs/conventions.md" not in description["docs"]:
        lines.append(
            "  next: run the harness-onboard skill to record this project's conventions from its code"
            if description["kind"] == "brownfield" else
            "  next: run the harness-onboard skill to settle the stack and conventions before the first feature"
        )
    return lines
