# 0001 — Packaging and environments with uv

| | |
|---|---|
| Status | Proposed |
| Date | 2026-12-07 |

## Context
CMT must install the same way on the Owner's Windows machine, in GitHub Actions (amd64) and in the ARM64 Docker image for the Raspberry Pi. Builds have to be reproducible, CI must refuse a lockfile that drifts from `pyproject.toml`, and the process should be fast and simple enough for a single maintainer ([context §7](../context.md#7-technology-stack) lists "uv + `pyproject.toml`" as Proposed, with an ADR in Phase 0).

## Decision
- Use **uv** (pinned to 0.12.x in CI and in the Docker image) with a standard `pyproject.toml` (PEP 621).
- Commit a cross-platform `uv.lock`. CI runs `uv sync --locked` and the Docker build runs `uv sync --locked --no-dev`; both fail if the lock is stale.
- Development tools live in the `dev` dependency group. Runtime dependencies stay minimal and each one is a Lane A change.
- The package builds with the `uv_build` backend from the `src/card_market_tracker/` layout and installs the `cmt` entry point.
- Python 3.12 is pinned through `.python-version` and `requires-python = ">=3.12,<3.13"`.

## Alternatives
- **pip + pip-tools:** a mature and well-known toolchain, but it needs several tools (venv, pip-compile, pip-sync), produces a lock per platform, and is slower. Rejected for the extra moving parts.
- **Poetry:** has a lockfile and a single tool, but uses its own resolver and metadata conventions, and installs are slower in CI and on ARM64. Rejected: no gain over uv for this project.
- **PDM / Hatch:** capable tools, but with smaller ecosystems and no advantage that justifies a second option.
- **Conda (the Owner already has Anaconda):** heavy, aimed at scientific stacks, a poor fit for slim Docker images. Rejected.

## Consequences
- One tool covers creating the environment, locking, installing and running (`uv run`), with the same commands locally, in CI and in Docker.
- The lock covers every platform. Locking does not prove ARM64 installs: `uv lock` accepts sdist-only packages. The real check is the native arm64 Docker build in CI.
- The project depends on Astral's uv. Lock-format changes come with uv upgrades, so updating uv is a deliberate change.
- The `uv_build` backend is fetched by version range at build time and is not hash-pinned (residual risk in the [threat model](../threat-model/THREAT_MODEL.md)).
- Contributors need uv installed. Plain `pip install .` still works through the PEP 517 backend.

## Revisit conditions
- uv stops being maintained, changes its licence, or breaks the lockfile format with no migration path.
- A required dependency cannot be resolved or installed by uv on ARM64.
- The project needs a feature uv lacks, such as private indexes with a kind of authentication uv cannot handle.
