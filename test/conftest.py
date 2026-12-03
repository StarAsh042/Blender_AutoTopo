"""Pytest bootstrap for the Blender AutoTopo test suite.

Why this file lives in ``test/`` and not at the project root: the
project root *is* the ``Blender_AutoTopology`` package (it has an
``__init__.py`` that does ``import bpy`` at module scope). A
``conftest.py`` at the root would be imported by pytest as
``Blender_AutoTopology.conftest``, which executes that ``__init__`` and
crashes outside Blender. ``test/`` has no ``__init__.py``, so this
conftest is imported as a plain top-level module.

Responsibilities:

* Inject the **parent** of the package directory into ``sys.path`` so
  ``import Blender_AutoTopology`` resolves (the addon is the package).
* Tag ``BLENDER_TEST`` / ``SLOW_TEST`` modules with the matching markers
  and skip the bpy-dependent ones when ``bpy`` is unavailable.
"""

import importlib.util
import os
import re
import sys
import warnings

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))            # .../Blender_AutoTopology/test
_PACKAGE_PARENT = os.path.dirname(os.path.dirname(_HERE))     # .../BlenderPlugin

if _PACKAGE_PARENT not in sys.path:
    sys.path.insert(0, _PACKAGE_PARENT)


def _bpy_available() -> bool:
    """True only when a real ``bpy`` module can be imported."""
    try:
        return importlib.util.find_spec("bpy") is not None
    except (ImportError, ValueError):
        return False


_BLENDER_SKIP_REASON = (
    "requires Blender background mode (bpy); run with: "
    "blender --background --python <test file>"
)


_CI_YML = os.path.join(
    os.path.dirname(_HERE), ".github", "workflows", "ci.yml")


def _ci_blender_matrix():
    """File names listed in the Windows Blender test matrix in ci.yml.

    Parsed with a regex rather than a YAML library: only the quoted
    ``"test/xxx.py"`` entries inside ``$tests = @( ... )`` matter, and this
    keeps the check dependency-free in every environment pytest runs.
    """
    with open(_CI_YML, "r", encoding="utf-8") as f:
        text = f.read()
    block = re.search(r"\$tests\s*=\s*@\((.*?)\)", text, re.S)
    if block is None:
        pytest.fail(f"找不到 ci.yml 里的 Blender 测试矩阵：{_CI_YML}")
    return set(re.findall(r"\"(test/[^\"]+\.py)\"", block.group(1)))


def _blender_test_modules():
    """``test/<name>.py`` modules that declare ``BLENDER_TEST = True``.

    ``blender_install_smoke.py`` is excluded: it does not start with
    ``test_`` and is run by its own CI step, not the matrix.
    """
    out = set()
    for name in os.listdir(_HERE):
        if not (name.startswith("test_") and name.endswith(".py")):
            continue
        path = os.path.join(_HERE, name)
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            if re.search(r"^BLENDER_TEST\s*=\s*True", f.read(), re.M):
                out.add("test/" + name)
    return out


def _check_blender_matrix_coverage():
    """A marked Blender test missing from ci.yml is a collection error."""
    matrix = _ci_blender_matrix()
    marked = _blender_test_modules()
    missing = sorted(marked - matrix)
    if missing:
        raise pytest.UsageError(
            "这些测试标了 BLENDER_TEST=True 却不在 ci.yml 的 Windows "
            f"Blender 测试矩阵里，永远不会被执行：{missing}。"
        )


def pytest_collection_modifyitems(config, items):
    _check_blender_matrix_coverage()
    has_bpy = _bpy_available()
    for item in items:
        module = getattr(item, "module", None)
        if module is None:
            continue
        if getattr(module, "BLENDER_TEST", False):
            item.add_marker(pytest.mark.blender)
            if not has_bpy:
                item.add_marker(pytest.mark.skip(reason=_BLENDER_SKIP_REASON))
        if getattr(module, "SLOW_TEST", False):
            item.add_marker(pytest.mark.slow)


# numpy major/minor line the runtime baseline (Blender 3.4.1) ships.
# ``requirements-dev.txt`` pins ``numpy==1.26.4`` for CI reproducibility.
# A dev venv may carry a newer line, so a mismatch is reported as a
# *warning* only — never a hard failure.
_EXPECTED_NUMPY = (1, 26)


@pytest.fixture(scope="session", autouse=True)
def _warn_on_numpy_version_mismatch():
    try:
        import numpy
    except ImportError:  # pragma: no cover - numpy is a hard dev dep
        yield
        return

    parts = []
    for piece in numpy.__version__.split(".")[:2]:
        digits = "".join(c for c in piece if c.isdigit())
        parts.append(int(digits) if digits else -1)
    if tuple(parts) != _EXPECTED_NUMPY:
        warnings.warn(
            f"numpy {numpy.__version__} != runtime baseline "
            f"{_EXPECTED_NUMPY[0]}.{_EXPECTED_NUMPY[1]}.x "
            "(Blender 4.5.16 bundles 1.26.4); engine output may differ. "
            "This is a warning, not a failure.",
            UserWarning,
            stacklevel=1,
        )
    yield
