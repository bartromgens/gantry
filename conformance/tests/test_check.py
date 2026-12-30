from pathlib import Path

import pytest

import check


def items(project: Path, gantry_root: Path) -> set[str]:
    return {failure.item for failure in check.run(project, gantry_root)}


def replace(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_valid_project_passes(project: Path, gantry_root: Path) -> None:
    assert check.run(project, gantry_root) == []


def test_main_exit_codes(project: Path, gantry_root: Path) -> None:
    assert check.main([str(project), "--gantry-root", str(gantry_root)]) == 0
    (project / "Caddyfile").unlink()
    assert check.main([str(project), "--gantry-root", str(gantry_root)]) == 1


@pytest.mark.parametrize(
    ("path", "item"),
    [
        ("backend/uv.lock", "L1"),
        ("frontend/package-lock.json", "L2"),
        ("e2e/package-lock.json", "L3"),
        ("frontend/.nvmrc", "L4"),
        (".python-version", "L4"),
        ("Makefile", "L5"),
        ("Dockerfile", "L6"),
        ("docker-compose.yml", "L7"),
        ("docker-compose.prod.yml", "L8"),
        ("Caddyfile", "L9"),
        (".gantry-version", "L10"),
        ("AGENTS.md", "L11"),
        ("renovate.json", "L12"),
        ("backend/config/settings.py", "R2"),
        ("frontend/tsconfig.json", "Q2"),
        ("e2e/tests/home.spec.ts", "T1"),
    ],
)
def test_missing_file_fails(project: Path, gantry_root: Path, path: str, item: str) -> None:
    (project / path).unlink()
    assert item in items(project, gantry_root)


def test_without_frontend_skips_frontend_items(project: Path, gantry_root: Path) -> None:
    replace(project / ".gantry.yml", "frontend: true", "frontend: false")
    for path in ("frontend/package.json", "frontend/.nvmrc", "frontend/tsconfig.json"):
        (project / path).unlink()
    assert check.run(project, gantry_root) == []


def test_claude_md_must_be_symlink(project: Path, gantry_root: Path) -> None:
    (project / "CLAUDE.md").unlink()
    (project / "CLAUDE.md").write_text("# Agent rules\n")
    assert items(project, gantry_root) == {"L11"}


def test_agents_md_too_long(project: Path, gantry_root: Path) -> None:
    (project / "AGENTS.md").write_text("rule\n" * 100)
    assert items(project, gantry_root) == {"L11"}


def test_compose_needs_migrate_service(project: Path, gantry_root: Path) -> None:
    replace(project / "docker-compose.yml", "  migrate:\n    build: .\n", "")
    assert items(project, gantry_root) == {"L7"}


def test_missing_make_target(project: Path, gantry_root: Path) -> None:
    replace(project / "Makefile", "smoke:\n", "smoke-test:\n")
    assert items(project, gantry_root) == {"M1"}


def test_make_variable_is_not_a_target(project: Path, gantry_root: Path) -> None:
    replace(project / "Makefile", "smoke:\n", "smoke := 1\n")
    assert items(project, gantry_root) == {"M1"}


def test_healthz_middleware_must_be_first(project: Path, gantry_root: Path) -> None:
    replace(
        project / "backend/config/settings.py",
        '    "api.middleware.HealthzMiddleware",\n    "django.middleware.security.SecurityMiddleware",\n',
        '    "django.middleware.security.SecurityMiddleware",\n    "api.middleware.HealthzMiddleware",\n',
    )
    assert items(project, gantry_root) == {"R2"}


def test_settings_must_read_env_vars(project: Path, gantry_root: Path) -> None:
    replace(project / "backend/config/settings.py", '"SENTRY_DSN"', '"DSN"')
    failures = check.run(project, gantry_root)
    assert [str(f) for f in failures] == ["FAIL E1: settings.py does not read SENTRY_DSN"]


def test_dockerfile_needs_git_sha(project: Path, gantry_root: Path) -> None:
    replace(project / "Dockerfile", "ENV GIT_SHA=${GIT_SHA}\n", "")
    assert items(project, gantry_root) == {"R3"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (":${GIT_SHA}", ":latest"),
        ("env_file: .env", "env_file: prod.env"),
        ("external: true", "external: false"),
        ("      gantry:\n        aliases: [canary]\n", ""),
        ("services:\n", "services:\n  cache:\n    image: redis:8\n"),
        ("name: canary\n", ""),
        ("image: postgres:18", "image: mysql:9"),
        ("      - db:/var/lib/postgresql\n", "      - ./data:/var/lib/postgresql\n"),
        ("      gantry.backup: postgres\n", "      other: label\n"),
        ("POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?}", "POSTGRES_PASSWORD: hunter2"),
        ("    labels:\n", "    networks: [gantry]\n    labels:\n"),
    ],
)
def test_prod_compose(project: Path, gantry_root: Path, old: str, new: str) -> None:
    replace(project / "docker-compose.prod.yml", old, new)
    assert items(project, gantry_root) == {"P1"}


def test_caddyfile_needs_reverse_proxy(project: Path, gantry_root: Path) -> None:
    (project / "Caddyfile").write_text("canary.example.com {\n}\n")
    assert items(project, gantry_root) == {"P2"}


REDIRECT = "old.example.com {\n\tredir https://canary.example.com{uri} permanent\n}\n"
SITE = "canary.example.com {\n\treverse_proxy canary:8000\n}\n"


def test_caddyfile_may_redirect_other_domains(project: Path, gantry_root: Path) -> None:
    (project / "Caddyfile").write_text(f"{SITE}\n{REDIRECT}")
    assert items(project, gantry_root) == set()


@pytest.mark.parametrize(
    "caddyfile",
    [
        SITE.replace("canary.example.com", "other.example.com"),
        SITE.replace("canary.example.com", "canary.example.com, www.example.com"),
        f"{REDIRECT}\n{SITE}",
        f"# The site\n{SITE}",
    ],
)
def test_caddyfile_starts_with_the_domain(project: Path, gantry_root: Path, caddyfile: str) -> None:
    (project / "Caddyfile").write_text(caddyfile)
    assert items(project, gantry_root) == {"P2"}


def test_smoke_tag_in_node_modules_does_not_count(project: Path, gantry_root: Path) -> None:
    (project / "e2e/tests/home.spec.ts").write_text("test('home', async () => {});\n")
    vendored = project / "e2e/node_modules/pkg/index.ts"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("// @smoke\n")
    assert items(project, gantry_root) == {"T1"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("strict = true", "strict = false"),
        ('"mypy_drf_plugin.main"', ""),
    ],
)
def test_mypy_config(project: Path, gantry_root: Path, old: str, new: str) -> None:
    replace(project / "backend/pyproject.toml", old, new)
    assert items(project, gantry_root) == {"Q1"}


def test_tsconfig_strict_templates(project: Path, gantry_root: Path) -> None:
    replace(
        project / "frontend/tsconfig.json", '"strictTemplates": true', '"strictTemplates": false'
    )
    assert items(project, gantry_root) == {"Q2"}


def test_jsonc_keeps_slashes_inside_strings(tmp_path: Path) -> None:
    path = tmp_path / "tsconfig.json"
    path.write_text('{"url": "https://example.com/*x*/", // comment\n "a": [1,],}')
    assert check.load_jsonc(path) == {"url": "https://example.com/*x*/", "a": [1]}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("review_rounds: 3", "review_rounds: 0"),
        ("diff_coverage: 80", "diff_coverage: 120"),
        ("frontend: true", "frontend: yes please"),
        ("smoke_user: SMOKE_USER", "smoke_user: ''"),
        ("domain: canary.example.com\n", ""),
    ],
)
def test_gantry_yml(project: Path, gantry_root: Path, old: str, new: str) -> None:
    replace(project / ".gantry.yml", old, new)
    assert items(project, gantry_root) == {"G1"}


def test_gantry_yml_must_be_mapping(project: Path, gantry_root: Path) -> None:
    (project / ".gantry.yml").write_text("- review_rounds\n")
    assert items(project, gantry_root) == {"G1"}


def test_gantry_version_format(project: Path, gantry_root: Path) -> None:
    (project / ".gantry-version").write_text("1\n")
    assert items(project, gantry_root) == {"G2"}


def test_gantry_version_not_ahead_of_changes(project: Path, gantry_root: Path) -> None:
    (gantry_root / "changes/0001-add-smoke-target.md").write_text("# 0001\n")
    (project / ".gantry-version").write_text("0001\n")
    assert check.run(project, gantry_root) == []
    (project / ".gantry-version").write_text("0002\n")
    assert items(project, gantry_root) == {"G2"}
