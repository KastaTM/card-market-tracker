# Testing strategy

Refines [context §13.9](context.md#139-definition-of-ready-and-done) (gates, coverage) and [§13.10](context.md#1310-engineering-artifacts) (contract tests, fixtures). Test layout per [§11](context.md#11-repository-structure): `tests/{unit,integration,contract,regression,fixtures}/`.

- Test first; every increment brief names its tests.
- Fixtures are small, deterministic and sanitized; every bug caused by external input leaves a regression fixture.
- All gates run through `scripts/gates.py` (from INC-00-02), locally and in CI.
