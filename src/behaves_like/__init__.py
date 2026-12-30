"""behaves-like: conformance testing for command-line programs.

Runs a reference command and a candidate command on the same generated test inputs, masks
only the nondeterminism it has measured, compares observable behavior, shrinks every
divergence to a minimal reproducer and reports a class-weighted score.
"""

__version__ = "0.1.0"

from behaves_like.api import (
    Finding,
    Report,
    compare,
    explore,
    grade,
    minimize,
    replay,
)
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.suite import Suite

__all__ = [
    "Case",
    "Finding",
    "Observation",
    "Report",
    "RunConfig",
    "Suite",
    "__version__",
    "compare",
    "explore",
    "grade",
    "minimize",
    "replay",
]
