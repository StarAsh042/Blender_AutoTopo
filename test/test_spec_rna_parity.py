"""Parity between the engine ``SettingSpec`` list and the RNA properties.

``ui/properties.py`` has to spell every parameter out as a literal
``bpy.props`` declaration, because a ``PropertyGroup`` only converts them
inside a real class body. The engine classes declare the same parameters
as :class:`SettingSpec` objects, which the panel uses as the source of
truth for label, default and range.

That makes two hand-maintained lists of the same thing. Before this test
the only thing keeping them aligned was a comment. A default changed on
one side and not the other silently gave the panel one value and the
engine another.

This test pins the overlap: for every parameter an engine declares, the
RNA property must exist with the same key, the same default, and the same
range. The RNA-only properties are allowed and enumerated below, so
adding one is a deliberate edit rather than an accident.

Pure standard library: the engine side is loaded through
``test/_pkgload.py`` (no ``bpy``), and the RNA side is parsed out of
``ui/properties.py`` with :mod:`ast`, so this runs outside Blender.
"""
import ast
import os
import sys
import types

import _pkgload


class _Anything:
    """Accepts any attribute access, call, or subscript."""

    def __getattr__(self, name):
        return _Anything()

    def __call__(self, *args, **kwargs):
        return _Anything()

    def __getitem__(self, key):
        return _Anything()


class _StubModule(types.ModuleType):
    """A module whose every public attribute is a permissive placeholder."""

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        child = _Anything()
        setattr(self, name, child)
        return child


def _stub_blender_modules():
    """Stub the Blender-only modules the engine import chain touches.

    ``engines/base.py`` -> ``engines/evaluation.py`` -> ``utils/mesh_io.py``
    imports ``bmesh``, ``bpy`` and ``mathutils`` at module scope. Nothing
    here executes that code, so permissive placeholders suffice.
    """
    for name in ("bmesh", "bpy", "mathutils"):
        if name not in sys.modules:
            sys.modules[name] = _StubModule(name)


_stub_blender_modules()

# Loaded at module scope on purpose. ``load_module`` registers the
# package placeholders in ``sys.modules``; doing it here keeps pytest from
# importing the real ``Blender_AutoTopology/__init__.py`` (which needs bpy)
# later during collection.
_BASE = _pkgload.load_module("engines/base.py")
for _name in ("autoremesher_engine", "quadriflow_engine", "quadwild_engine"):
    _pkgload.load_module("engines/%s.py" % _name)


#: RNA properties that no engine declares. They are shared settings and
#: internal UI state, not engine parameters, so they are expected.
RNA_ONLY = {
    "engine",
    "is_processing",
    "last_result_info",
    "mirror_axis",
    "mirror_space",
    "progress",
    "sharp_angle_threshold",
    "status_message",
    "step_name",
    "target_face_count",
}

#: Measured on the current tree. Changing the parameter surface forces an
#: update here, which is the point: the numbers are the contract.
EXPECTED_SPEC_KEYS = 33
EXPECTED_RNA_KEYS = 43
EXPECTED_OVERLAP = 33


def _properties_path() -> str:
    return os.path.join(_pkgload.PROJECT_ROOT, "ui", "properties.py")


def _rna_declarations():
    """``{name: (call_name, keyword_dict)}`` for the PropertyGroup."""
    with open(_properties_path(), "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=_properties_path())

    cls = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "AutoTopoProperties":
            cls = node
            break
    assert cls is not None, "AutoTopoProperties class not found"

    # Blender declares these as ``name: FloatProperty(...)``. That is an
    # annotated assignment where the annotation *is* the call and the
    # value is absent, so the call lives on ``stmt.annotation`` and
    # ``stmt.value`` is None.
    out = {}
    for stmt in cls.body:
        if not isinstance(stmt, ast.AnnAssign):
            continue
        if not isinstance(stmt.target, ast.Name):
            continue
        call = stmt.annotation if stmt.value is None else stmt.value
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        func_name = getattr(func, "id", None) or getattr(func, "attr", None)
        if not func_name or not func_name.endswith("Property"):
            continue
        kwargs = {}
        for kw in call.keywords:
            if kw.arg is None:
                continue
            try:
                kwargs[kw.arg] = ast.literal_eval(kw.value)
            except ValueError:
                kwargs[kw.arg] = ast.unparse(kw.value)
        out[stmt.target.id] = (func_name, kwargs)
    return out


def _engine_specs():
    return {spec.key: spec for spec in _BASE.all_setting_specs()}


def test_every_spec_key_has_an_rna_property():
    specs = _engine_specs()
    rna = _rna_declarations()
    missing = sorted(set(specs) - set(rna))
    assert not missing, (
        "engine parameters without an RNA property (the panel cannot draw "
        "or read them): %s" % missing
    )


def test_rna_keys_that_no_engine_declares_are_enumerated():
    specs = _engine_specs()
    rna = _rna_declarations()
    extra = sorted(set(rna) - set(specs))
    assert set(extra) == RNA_ONLY, (
        "RNA properties outside the engine specs changed. If the change is "
        "deliberate, update RNA_ONLY in this file. Got: %s" % extra
    )


def test_defaults_match():
    specs = _engine_specs()
    rna = _rna_declarations()
    mismatched = []
    for key, spec in sorted(specs.items()):
        if key not in rna:
            continue
        kwargs = rna[key][1]
        rna_default = kwargs.get("default")
        if rna_default != spec.default:
            mismatched.append((key, spec.default, rna_default))
    assert not mismatched, (
        "default differs between SettingSpec and RNA "
        "(key, spec_default, rna_default): %s" % mismatched
    )


def test_numeric_bounds_match():
    specs = _engine_specs()
    rna = _rna_declarations()
    mismatched = []
    for key, spec in sorted(specs.items()):
        if key not in rna:
            continue
        kwargs = rna[key][1]
        for attr in ("min", "max"):
            spec_value = getattr(spec, attr, None)
            rna_value = kwargs.get(attr)
            # A missing bound means "unbounded" on both sides.
            if spec_value is None and rna_value is None:
                continue
            if spec_value != rna_value:
                mismatched.append((key, attr, spec_value, rna_value))
    assert not mismatched, (
        "numeric bound differs between SettingSpec and RNA "
        "(key, attr, spec_value, rna_value): %s" % mismatched
    )


def test_measured_shape_is_unchanged():
    """The three counts the plan recorded, so a change is never silent."""
    specs = _engine_specs()
    rna = _rna_declarations()
    assert len(specs) == EXPECTED_SPEC_KEYS
    assert len(rna) == EXPECTED_RNA_KEYS
    assert len(set(specs) & set(rna)) == EXPECTED_OVERLAP
