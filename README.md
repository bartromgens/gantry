# Gantry

Gantry takes small web app projects from a GitHub issue to verified production, with AI agents doing most of the work. It holds everything projects share: how to create one, the contract each must satisfy, and the central workflows that run CI, deploys, monitoring and agent tasks.

- [spec.md](spec.md): how an agent creates a new project.
- [contract.md](contract.md): the interface every project must satisfy.
- [docs/brief.md](docs/brief.md): the build brief and design decisions.
- [docs/log.md](docs/log.md): running log of decisions and problems.

## Layout

| Path | Contents | Phase |
| --- | --- | --- |
| `spec.md`, `contract.md` | Project spec and contract | 1 |
| `conformance/` | `check.py`, which verifies a project against the contract, and its tests | 1 |
| `templates/` | `AGENTS.md` and PR template for projects; caller workflows from phase 3 | 1, 3 |
| `.github/workflows/` | `self-ci.yml` now; the reusable workflows from phase 3 | 1, 3–5 |
| `changes/` | Numbered change instructions for existing projects | 7 |
| `actions/`, `scripts/`, `server/` | Composite actions, scripts, VPS provisioning | 3–5 |
| `scenarios/`, `evals/` | Failure scenarios and agent eval tickets | 4–5 |

Directories are added in the phase that first fills them.

## Development

```bash
uv sync
uv run pre-commit install
uv run pytest
uv run mypy
uv run pre-commit run --all-files   # actionlint, shellcheck, ruff
```

Check a project against the contract:

```bash
uv run python conformance/check.py ../<project>
```
