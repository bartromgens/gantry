"""Verify a project against gantry's contract.md.

Usage: python conformance/check.py <project-dir> [--gantry-root <dir>]

Prints one line per failed contract item and exits 1 if any failed.
"""

import argparse
import ast
import json
import re
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

GANTRY_ROOT = Path(__file__).resolve().parent.parent

MAKE_TARGETS = ("install", "fix", "check", "test", "e2e", "smoke")
SETTINGS_ENV_VARS = (
    "DATABASE_URL",
    "DJANGO_SECRET_KEY",
    "ALLOWED_HOSTS",
    "SENTRY_DSN",
    "SENTRY_ENVIRONMENT",
    "GIT_SHA",
)
MYPY_PLUGINS = ("mypy_django_plugin.main", "mypy_drf_plugin.main")
AGENTS_MAX_LINES = 100


@dataclass(frozen=True)
class Failure:
    item: str
    message: str

    def __str__(self) -> str:
        return f"FAIL {self.item}: {self.message}"


@dataclass(frozen=True)
class Project:
    root: Path
    gantry_root: Path
    settings: dict[str, Any]

    @property
    def has_frontend(self) -> bool:
        return self.settings.get("frontend", True) is not False


Check = Callable[[Project], list[Failure]]


def missing_files(project: Project, item: str, paths: list[str]) -> list[Failure]:
    return [
        Failure(item, f"missing {path}") for path in paths if not (project.root / path).exists()
    ]


def load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text())


def load_jsonc(path: Path) -> Any:
    """Parse JSON with comments, as Angular writes tsconfig.json."""
    text = path.read_text()
    out = []
    i = 0
    while i < len(text):
        char = text[i]
        if char == '"':
            end = i + 1
            while text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            out.append(text[i : end + 1])
            i = end + 1
        elif text.startswith("//", i):
            i = text.find("\n", i) if "\n" in text[i:] else len(text)
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
        else:
            out.append(char)
            i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def check_layout(project: Project) -> list[Failure]:
    failures = missing_files(
        project, "L1", ["backend/pyproject.toml", "backend/uv.lock", "backend/manage.py"]
    )
    if project.has_frontend:
        failures += missing_files(
            project, "L2", ["frontend/package.json", "frontend/package-lock.json"]
        )
    failures += missing_files(project, "L3", ["e2e/package.json", "e2e/package-lock.json"])
    failures += missing_files(project, "L4", [".python-version"])
    if project.has_frontend:
        failures += missing_files(project, "L4", ["frontend/.nvmrc"])
    failures += missing_files(project, "L5", ["Makefile"])
    failures += missing_files(project, "L6", ["Dockerfile"])
    failures += missing_files(project, "L7", ["docker-compose.yml"])
    failures += missing_files(project, "L8", ["docker-compose.prod.yml"])
    failures += missing_files(project, "L9", ["Caddyfile"])
    failures += missing_files(project, "L10", [".gantry.yml", ".gantry-version"])
    failures += missing_files(project, "L12", [".github/pull_request_template.md", "renovate.json"])
    return failures


def check_agents_md(project: Project) -> list[Failure]:
    agents = project.root / "AGENTS.md"
    claude = project.root / "CLAUDE.md"
    if not agents.is_file():
        return [Failure("L11", "missing AGENTS.md")]
    failures = []
    lines = len(agents.read_text().splitlines())
    if lines >= AGENTS_MAX_LINES:
        failures.append(
            Failure("L11", f"AGENTS.md has {lines} lines; keep it under {AGENTS_MAX_LINES}")
        )
    if not claude.is_symlink() or claude.readlink() != Path("AGENTS.md"):
        failures.append(Failure("L11", "CLAUDE.md must be a symlink to AGENTS.md"))
    return failures


def check_compose(project: Project) -> list[Failure]:
    path = project.root / "docker-compose.yml"
    if not path.is_file():
        return []
    services = (load_yaml(path) or {}).get("services") or {}
    return [
        Failure("L7", f"docker-compose.yml has no service '{name}'")
        for name in ("db", "migrate", "web")
        if name not in services
    ]


def check_makefile(project: Project) -> list[Failure]:
    path = project.root / "Makefile"
    if not path.is_file():
        return []
    targets = set(re.findall(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", path.read_text(), re.M))
    return [
        Failure("M1", f"Makefile has no target '{target}'")
        for target in MAKE_TARGETS
        if target not in targets
    ]


def check_settings_py(project: Project) -> list[Failure]:
    path = project.root / "backend/config/settings.py"
    if not path.is_file():
        return [Failure("R2", "missing backend/config/settings.py")]
    tree = ast.parse(path.read_text())
    failures = []

    middleware: list[str] | None = None
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "MIDDLEWARE" for t in node.targets)
            and isinstance(node.value, ast.List | ast.Tuple)
        ):
            middleware = [
                e.value
                for e in node.value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            ]
    if not middleware:
        failures.append(Failure("R2", "no MIDDLEWARE list found in settings.py"))
    elif not middleware[0].endswith(".HealthzMiddleware"):
        failures.append(
            Failure("R2", f"first MIDDLEWARE entry is {middleware[0]}, not HealthzMiddleware")
        )

    strings = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    failures += [
        Failure("E1", f"settings.py does not read {name}")
        for name in SETTINGS_ENV_VARS
        if name not in strings
    ]
    return failures


def check_dockerfile(project: Project) -> list[Failure]:
    path = project.root / "Dockerfile"
    if not path.is_file():
        return []
    text = path.read_text()
    failures = []
    if not re.search(r"^\s*ARG\s+GIT_SHA\b", text, re.M):
        failures.append(Failure("R3", "Dockerfile does not declare ARG GIT_SHA"))
    if not re.search(r"^\s*ENV\s+GIT_SHA[=\s]", text, re.M):
        failures.append(Failure("R3", "Dockerfile does not set ENV GIT_SHA"))
    return failures


def check_prod_compose(project: Project) -> list[Failure]:
    path = project.root / "docker-compose.prod.yml"
    if not path.is_file():
        return []
    config = load_yaml(path) or {}
    services = config.get("services") or {}
    if set(services) != {"web", "db"}:
        return [Failure("P1", f"services must be 'web' and 'db', found {sorted(services)}")]
    web = services["web"] or {}
    db = services["db"] or {}
    failures = []
    if not config.get("name"):
        failures.append(Failure("P1", "docker-compose.prod.yml must set the project name"))
    image = str(web.get("image", ""))
    if not (image.startswith("ghcr.io/") and image.endswith(":${GIT_SHA}")):
        failures.append(Failure("P1", f"web image must be ghcr.io/...:${{GIT_SHA}}, got '{image}'"))
    env_file = web.get("env_file")
    env_files = env_file if isinstance(env_file, list) else [env_file]
    if ".env" not in env_files:
        failures.append(Failure("P1", "web must use env_file: .env"))
    if "gantry" not in (web.get("networks") or {}):
        failures.append(Failure("P1", "web must join the gantry network"))
    network = (config.get("networks") or {}).get("gantry") or {}
    if network.get("external") is not True:
        failures.append(Failure("P1", "the gantry network must be external"))

    db_image = str(db.get("image", ""))
    if not db_image.startswith(("postgres:", "postgis/postgis:")):
        failures.append(
            Failure("P1", f"db image must be postgres or postgis/postgis, got '{db_image}'")
        )
    if "gantry" in (db.get("networks") or {}):
        failures.append(Failure("P1", "db must not join the gantry network"))
    if not any(str(v).startswith("db:") for v in db.get("volumes") or []):
        failures.append(Failure("P1", "db must keep its data in the named volume 'db'"))
    if (db.get("labels") or {}).get("gantry.backup") != "postgres":
        failures.append(Failure("P1", "db must have the label gantry.backup: postgres"))
    if "POSTGRES_PASSWORD" not in str((db.get("environment") or {}).get("POSTGRES_PASSWORD", "")):
        failures.append(Failure("P1", "db must take POSTGRES_PASSWORD from .env"))
    return failures


def check_caddyfile(project: Project) -> list[Failure]:
    path = project.root / "Caddyfile"
    if not path.is_file():
        return []
    text = path.read_text()
    failures = []
    if "reverse_proxy" not in text:
        failures.append(Failure("P2", "Caddyfile has no reverse_proxy"))
    # Telemetry takes the file's first word as the domain. A missing domain is G1's failure.
    domain = project.settings.get("domain")
    if domain and text.split()[:2] != [domain, "{"]:
        failures.append(
            Failure("P2", f"Caddyfile must start with '{domain} {{', the domain in .gantry.yml")
        )
    return failures


def check_smoke_tests(project: Project) -> list[Failure]:
    e2e = project.root / "e2e"
    for path in e2e.rglob("*.ts"):
        if "node_modules" not in path.parts and "@smoke" in path.read_text():
            return []
    return [Failure("T1", "no Playwright test tagged @smoke in e2e/")]


def check_mypy(project: Project) -> list[Failure]:
    path = project.root / "backend/pyproject.toml"
    if not path.is_file():
        return []
    mypy = tomllib.loads(path.read_text()).get("tool", {}).get("mypy", {})
    failures = []
    if mypy.get("strict") is not True:
        failures.append(Failure("Q1", "mypy strict is not enabled in backend/pyproject.toml"))
    plugins = mypy.get("plugins", [])
    failures += [
        Failure("Q1", f"mypy plugin {plugin} is not configured")
        for plugin in MYPY_PLUGINS
        if plugin not in plugins
    ]
    return failures


def check_tsconfig(project: Project) -> list[Failure]:
    path = project.root / "frontend/tsconfig.json"
    if not project.has_frontend:
        return []
    if not path.is_file():
        return [Failure("Q2", "missing frontend/tsconfig.json")]
    config = load_jsonc(path)
    failures = []
    if config.get("compilerOptions", {}).get("strict") is not True:
        failures.append(Failure("Q2", "compilerOptions.strict is not true"))
    if config.get("angularCompilerOptions", {}).get("strictTemplates") is not True:
        failures.append(Failure("Q2", "angularCompilerOptions.strictTemplates is not true"))
    return failures


def check_gantry_yml(project: Project) -> list[Failure]:
    if not (project.root / ".gantry.yml").is_file():
        return []
    s = project.settings
    failures = []

    def is_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    if not (is_int(s.get("review_rounds")) and s["review_rounds"] >= 1):
        failures.append(Failure("G1", "review_rounds must be an integer >= 1"))
    if not (is_int(s.get("diff_coverage")) and 0 <= s["diff_coverage"] <= 100):
        failures.append(Failure("G1", "diff_coverage must be an integer from 0 to 100"))
    if not isinstance(s.get("frontend"), bool):
        failures.append(Failure("G1", "frontend must be true or false"))
    for key in ("sentry_project", "domain", "smoke_user"):
        if not (isinstance(s.get(key), str) and s[key]):
            failures.append(Failure("G1", f"{key} must be a non-empty string"))
    return failures


def check_gantry_version(project: Project) -> list[Failure]:
    path = project.root / ".gantry-version"
    if not path.is_file():
        return []
    version = path.read_text().strip()
    if not re.fullmatch(r"\d{4}", version):
        return [Failure("G2", f".gantry-version must be four digits, got '{version}'")]
    changes = [
        int(p.name[:4]) for p in (project.gantry_root / "changes").glob("[0-9][0-9][0-9][0-9]-*.md")
    ]
    latest = max(changes, default=0)
    if int(version) > latest:
        return [
            Failure("G2", f".gantry-version {version} is ahead of the newest change {latest:04d}")
        ]
    return []


CHECKS: list[Check] = [
    check_layout,
    check_agents_md,
    check_compose,
    check_makefile,
    check_settings_py,
    check_dockerfile,
    check_prod_compose,
    check_caddyfile,
    check_smoke_tests,
    check_mypy,
    check_tsconfig,
    check_gantry_yml,
    check_gantry_version,
]


def run(root: Path, gantry_root: Path = GANTRY_ROOT) -> list[Failure]:
    settings_path = root / ".gantry.yml"
    settings = (load_yaml(settings_path) if settings_path.is_file() else None) or {}
    if not isinstance(settings, dict):
        return [Failure("G1", ".gantry.yml must be a mapping")]
    project = Project(root=root, gantry_root=gantry_root, settings=settings)
    return [failure for check in CHECKS for failure in check(project)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project", type=Path)
    parser.add_argument("--gantry-root", type=Path, default=GANTRY_ROOT)
    args = parser.parse_args(argv)

    failures = run(args.project.resolve(), args.gantry_root.resolve())
    for failure in failures:
        print(failure)
    if failures:
        print(f"\n{len(failures)} contract item(s) failed. See contract.md.")
        return 1
    print("Project conforms to the gantry contract.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
