"""Closed run outcomes and stop reasons (ADR-0005, run lifecycle)."""

from __future__ import annotations

from enum import StrEnum


class RunOutcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED_DISABLED = "SKIPPED_DISABLED"
    ABORTED_SHUTDOWN = "ABORTED_SHUTDOWN"


class StopReason(StrEnum):
    SHUTDOWN = "SHUTDOWN"
    REQUEST_BUDGET = "REQUEST_BUDGET"
    TIME_BUDGET = "TIME_BUDGET"
