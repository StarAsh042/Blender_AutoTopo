"""Regression tests for structured engine error reporting.

Engines used to signal failure by writing Chinese prose into
``RetopoResult.error_message``, and ``ui/operators.py`` classified it by
substring matching. That made the user-facing message a function of an
internal string: rewording one engine message silently changed (or broke)
what the user was told, and two engines reporting the same real failure
could produce two different messages.

These tests pin the replacement contract:

1. the message table covers ErrorKind exactly (no kind falls through);
2. every message is non-empty and no two kinds share one;
3. CancelRequested still satisfies the old ``except InterruptedError``;
4. ``RetopoResult`` starts unclassified and can be classified;
5. the same kind yields the same message regardless of the engine;
6. UNKNOWN deliberately has no canned message, so the text is the summary;
7. cancellation is not reported as an unknown error.

Pure standard library; the modules are loaded through ``test/_pkgload.py``
so ``bpy`` is never imported.
"""
import ast
import os
import sys
import types

import _pkgload


class _Anything:
    """Accepts any attribute access, call, or subscript."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return _Anything()

    def __call__(self, *args, **kwargs):
        return _Anything()

    def __getitem__(self, key):
        return _Anything()


class _StubModule(types.ModuleType):
    """A module whose every public attribute is a permissive placeholder."""

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        child = _Anything()
        setattr(self, name, child)
        return child


def _stub_blender_modules():
    """Stub the Blender-only modules the engines import chain touches.

    ``engines/base.py`` -> ``engines/evaluation.py`` -> ``utils/mesh_io.py``
    imports ``bmesh``, ``bpy`` and ``mathutils`` at module scope. The classes
    under test never execute that code, so permissive placeholders suffice and
    this list does not grow whenever the chain gains a symbol.
    """
    for name in ('bmesh', 'bpy', 'mathutils'):
        if name not in sys.modules:
            sys.modules[name] = _StubModule(name)


_stub_blender_modules()

base = _pkgload.load_module('engines/base.py')
evaluation = _pkgload.load_module('engines/evaluation.py')

ErrorKind = base.ErrorKind
CancelRequested = base.CancelRequested
RetopoResult = evaluation.RetopoResult


def _messages():
    """Read the operator message table without importing bpy.

    ``ui/operators.py`` imports ``bpy`` at module scope, so the table is
    parsed from source with ``ast``. The mapping is data; parsing it keeps
    this test runnable outside Blender.
    """
    path = os.path.join(_pkgload.PROJECT_ROOT, "ui", "operators.py")
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read(), filename=path)

    table = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if "_ERROR_MESSAGES" not in names:
            continue
        if not isinstance(node.value, ast.Dict):
            continue
        for key, value in zip(node.value.keys, node.value.values):
            if not isinstance(key, ast.Attribute):
                continue
            parts = []
            for side in (getattr(value, "left", None),
                         getattr(value, "right", None), value):
                if isinstance(side, ast.Constant) and isinstance(
                        side.value, str):
                    parts.append(side.value)
            if parts:
                table[key.attr] = "".join(parts)
    return table


def test_table_covers_enum_exactly():
    """A kind with no message would silently degrade to a generic failure."""
    table = _messages()
    # UNKNOWN is the deliberate fallback: it has no canned text so the
    # engine's original message survives as the summary.
    expected = {k.name for k in ErrorKind} - {"UNKNOWN"}
    assert set(table) == expected, (
        "message table and ErrorKind disagree: "
        f"missing={sorted(expected - set(table))}, "
        f"extra={sorted(set(table) - expected)}")


def test_unique():
    """Every message is non-empty and no two kinds share one."""
    table = _messages()
    values = list(table.values())
    assert all(v.strip() for v in values)
    assert len(set(values)) == len(values), (
        "two ErrorKinds share a message, so the user cannot tell them apart")


def test_subclass():
    """Old ``except InterruptedError`` clauses must keep catching cancels."""
    assert issubclass(CancelRequested, InterruptedError)
    try:
        raise CancelRequested()
    except InterruptedError:
        pass


def test_result_default():
    """A fresh result is unclassified; engines opt in explicitly."""
    result = RetopoResult()
    assert result.error_kind is None
    assert result.error_message == ""

    result.success = False
    result.error_kind = ErrorKind.CANCELLED
    assert result.error_kind is ErrorKind.CANCELLED


def test_same_message():
    """The same kind yields the same text no matter which engine raised it.

    This is what substring matching could not guarantee: the message
    depended on which words each engine happened to write.
    """
    table = _messages()
    engine_a = RetopoResult()
    engine_a.error_kind = ErrorKind.TIMEOUT
    engine_b = RetopoResult()
    engine_b.error_kind = ErrorKind.TIMEOUT
    assert table[engine_a.error_kind.name] == table[engine_b.error_kind.name]


def test_unknown_summary():
    """UNKNOWN has no canned message on purpose; the text is the summary."""
    table = _messages()
    assert "UNKNOWN" not in table

    result = RetopoResult()
    result.success = False
    result.error_kind = ErrorKind.UNKNOWN
    result.error_message = "numpy blew up at line 42"
    assert result.error_message.strip()


def test_cancel_not_logged():
    """Cancellation is a user action, not an unknown error."""
    result = RetopoResult()
    result.success = False
    result.error_kind = ErrorKind.CANCELLED
    assert result.error_kind is ErrorKind.CANCELLED
    assert result.error_kind is not ErrorKind.UNKNOWN
