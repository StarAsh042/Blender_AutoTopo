"""Panel layout guard: the advanced block must be a closed subpanel."""
import os, sys
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TEST_DIR)
_PACKAGE_PARENT = os.path.dirname(_PROJECT_ROOT)
for _p in (_TEST_DIR, _PACKAGE_PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


BLENDER_TEST = True


def _run():
    import bpy
    import Blender_AutoTopology
    from Blender_AutoTopology.engines.base import get_engine
    from Blender_AutoTopology.ui.panels import AUTOTOPO_PT_MainPanel

    Blender_AutoTopology.register()
    print("=== advanced subpanel test ===")

    props = bpy.context.scene.auto_topo
    props.engine = "quadwild"
    engine_cls = get_engine("quadwild")
    specs = list(engine_cls.settings)
    adv = [s for s in specs if s.advanced]
    basic = [s for s in specs if not s.advanced]
    print("quadwild basic specs:", len(basic), "advanced specs:", len(adv))
    assert adv, "quadwild must declare advanced specs for this guard to mean anything"

    # The subpanel id must exist and be stable across redraws.
    src = open(os.path.join(_PROJECT_ROOT, "ui", "panels.py"), encoding="utf-8").read()
    assert "layout.panel(" in src, "advanced block must use layout.panel()"
    assert "default_closed=True" in src, "advanced subpanel must default to closed"
    print("layout.panel(default_closed=True) present")

    Blender_AutoTopology.unregister()
    print("=== ADVANCED SUBPANEL TEST PASSED ===")


def test_advanced_subpanel():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()