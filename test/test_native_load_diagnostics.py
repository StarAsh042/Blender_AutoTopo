"""Diagnostics for native library load failures (P1).

Asserts the behavior users can observe: one warning naming the DLL file and
the exception type, and a non-empty last_error() the panel can display.
Pure ctypes + numpy, no bpy required.
"""
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import _pkgload  # noqa: E402

native = _pkgload.load_module("utils/native.py")


@pytest.fixture(autouse=True)
def _reset_native():
    """Keep module-level load cache from leaking between tests and modules."""
    native.release()
    yield
    native.release()


def _stub_boundary(monkeypatch):
    """File exists, integrity passes; only the load step will vary."""
    monkeypatch.setattr(native.os.path, "isfile", lambda path: True)
    monkeypatch.setattr(native.integrity, "verify_file", lambda path: True)


def _capture_warnings(monkeypatch):
    calls = []
    monkeypatch.setattr(native.logger, "warning", lambda *a, **k: calls.append((a, k)))
    return calls


def test_cdll_failure_records_file_and_type(monkeypatch):
    name = native._lib_filenames()[0]
    _stub_boundary(monkeypatch)
    calls = _capture_warnings(monkeypatch)

    def boom(path):
        raise OSError("bad dll")

    monkeypatch.setattr(native.ctypes, "CDLL", boom)

    assert native.is_available() is False
    assert len(calls) == 1, calls
    reason = native.last_error()
    assert reason, "last_error() must be non-empty after a failed load"
    assert name in reason, reason
    assert "OSError" in reason, reason


def test_configure_failure_records_file_and_type(monkeypatch):
    name = native._lib_filenames()[0]
    _stub_boundary(monkeypatch)
    calls = _capture_warnings(monkeypatch)
    monkeypatch.setattr(native.ctypes, "CDLL", lambda path: object())

    def bad_configure(lib):
        raise RuntimeError("autotopo_native ABI mismatch")

    monkeypatch.setattr(native, "_configure", bad_configure)

    assert native.is_available() is False
    assert len(calls) == 1, calls
    reason = native.last_error()
    assert name in reason, reason
    assert "RuntimeError" in reason, reason


def test_successful_load_clears_reason(monkeypatch):
    _stub_boundary(monkeypatch)
    calls = _capture_warnings(monkeypatch)
    monkeypatch.setattr(native.ctypes, "CDLL", lambda path: object())
    monkeypatch.setattr(native, "_configure", lambda lib: None)

    assert native.is_available() is True
    assert native.last_error() == ""
    assert calls == []


def test_release_clears_reason(monkeypatch):
    name = native._lib_filenames()[0]
    _stub_boundary(monkeypatch)
    _capture_warnings(monkeypatch)

    def boom(path):
        raise OSError("bad dll")

    monkeypatch.setattr(native.ctypes, "CDLL", boom)
    assert native.is_available() is False
    assert native.last_error()

    native.release()
    assert native.last_error() == ""
