# Thin wrappers: all gate logic lives in scripts/gates.py.
# Without make (Windows): uv run python scripts/gates.py [--only ...] [--fix]
GATES := uv run python scripts/gates.py

.PHONY: gates test fmt lint typecheck
gates:
	$(GATES)
test:
	$(GATES) --only tests
fmt:
	$(GATES) --fix --only format,lint
lint:
	$(GATES) --only lint
typecheck:
	$(GATES) --only types
