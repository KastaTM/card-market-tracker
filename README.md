# Card Market Tracker (CMT)

A personal market-intelligence platform for the Pokémon TCG (EU/Spain, EUR). It discovers products, monitors retail and market prices, keeps its own price history and sends alerts. It runs 24/7 on a Raspberry Pi (ARM64, Docker). It never buys or sells.

- [`AGENTS.md`](AGENTS.md) — agent map: roles, read order, rules, commands.
- [`docs/context.md`](docs/context.md) — source of truth: scope, domain, architecture, roadmap, operating model.
- [`docs/STATUS.md`](docs/STATUS.md) — current phase and next action.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```
uv sync                                  # install (CI uses: uv sync --locked)
uv run python scripts/gates.py           # all gates -> gates.json + gates.md (same as: make gates)
uv run python scripts/gates.py --fix --only format,lint   # same as: make fmt
uv run cmt --version
uv run cmt healthcheck                   # JSON status; exit 0 healthy, 1 unhealthy, 2 config error
```

More commands: the Commands table in `AGENTS.md`.
