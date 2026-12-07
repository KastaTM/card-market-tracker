# Technical debt

Deliberate debt only, with the fields of [context §13.10](context.md#1310-engineering-artifacts). A bare TODO in code is not enough.

| ID | Title | Phase | Reason | Impact | Module | Exit condition | Revisit horizon |
|---|---|---|---|---|---|---|---|
| TD-001 | Package not installable yet (`[tool.uv] package = false`) | P00 | No build backend until the CLI needs an entry point; tests import from `src/` via pytest `pythonpath` | `import card_market_tracker` works only under pytest | packaging | INC-00-04 adds the build backend and `cmt` entry point; the package imports from `uv run python` | INC-00-04 |
| TD-002 | Coverage gate is overall only | P00 | No domain code yet; `scripts/gates.py` is the only measured code | Gate-script lines inflate the overall figure; the §13.9 rules "≥ 90 % for normalization/domain" and "never lower than `main`" are not enforced | gates | `scripts/gates.py` enforces per-package ≥ 90 % and a no-regression check against `main` | Before the first domain code (P1) |
| TD-003 | Secret scan passes every file on one command line | P00 | Simple and correct while the repo is small (~45 files, ~1.3 KB of paths) | On Windows the ~32 KB command-line limit breaks the gate at roughly 1,000 files | gates | `secrets_check` batches paths or reads a file list | When the repo passes ~500 files |
