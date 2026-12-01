"""Failure classification shared by engines, operators and tests.

These two types are the contract between an engine (which knows *why* a run
failed) and the presentation layer (which owns the wording). They live in
their own module, deliberately free of Blender imports, because
``engines/base.py`` pulls in ``numpy`` and ``utils.mesh_io`` (and therefore
``bmesh``) through ``engines/evaluation.py``. Putting the contract here keeps
it usable from a plain Python process, which is exactly what the pure-Python
tests are.
"""

from __future__ import annotations

from enum import Enum


class ErrorKind(Enum):
    """Why a remesh run failed, as a value rather than a substring."""

    # The user-facing message for a failure is chosen from this value (see
    # ui/operators.py::_ERROR_MESSAGES), so rewording an engine's Chinese
    # error text can no longer silently change, or break, what the user is
    # told. Engines report the kind they mean; the presentation layer owns
    # the wording.
    #
    # UNKNOWN is the default for a RetopoResult, so a failure that forgets to
    # classify itself still produces a message (keeping the original text as
    # a one-line summary) instead of turning into a bare unknown error.

    CANCELLED = "cancelled"
    INTEGRITY_FAILED = "integrity_failed"
    LIBRARY_MISSING = "library_missing"
    ENGINE_EXIT_CODE = "engine_exit_code"
    TIMEOUT = "timeout"
    DISCONNECTED_SHELLS = "disconnected_shells"
    EXECUTABLE_MISSING = "executable_missing"
    NUMPY_MISSING = "numpy_missing"
    OUTPUT_CREATE_FAILED = "output_create_failed"
    INVALID_INPUT = "invalid_input"
    UNKNOWN_ENGINE = "unknown_engine"
    NO_OUTPUT = "no_output"
    UNKNOWN = "unknown"


class CancelRequested(InterruptedError):
    """Raised by an engine when the user cancelled the run."""

    # Subclasses InterruptedError so every existing ``except InterruptedError``
    # clause that already caught the previous cancel signal keeps working
    # unchanged; the class identity is what new code should test instead of a
    # message string.
