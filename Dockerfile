# Card Market Tracker image: multi-arch (linux/amd64, linux/arm64), non-root.
# Base images are pinned by digest (multi-arch index); update digests deliberately.

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12.10@sha256:2bb3ebca0a796a155094a27773d290c4b074572e6107f171d88d086682fd2500 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first (cached layer), then the project itself, both from the lockfile.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN groupadd --system --gid 10001 cmt \
    && useradd --system --uid 10001 --gid cmt --no-create-home --home-dir /nonexistent cmt \
    && mkdir /data && chown 10001:10001 /data
# The virtualenv stays owned by root: the app cannot modify its own code.
COPY --from=builder /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CMT_DATA_DIR=/data
WORKDIR /app
# Source budgets and schedules, read relative to WORKDIR (ADR-0006); root-owned, read-only.
COPY config/ ./config/
USER 10001:10001
VOLUME ["/data"]
HEALTHCHECK --interval=60s --timeout=10s --start-period=10s --retries=3 CMD ["cmt", "healthcheck"]
# The scheduler (ADR-0006, closes TD-005). Until `cmt db upgrade` has run it stays in a
# not-ready wait and logs `scheduler.not_ready`; it never exits on a failed check.
CMD ["cmt", "run"]
