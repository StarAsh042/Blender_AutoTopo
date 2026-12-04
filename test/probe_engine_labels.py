# -*- coding: utf-8 -*-
"""Print the engine dropdown labels and assert they name an algorithm school.

Run: blender -b --factory-startup --python test/probe_engine_labels.py
Prints one LABEL line per engine; the acceptance check greps those lines.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, os.path.dirname(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bpy  # noqa: E402

import Blender_AutoTopology  # noqa: E402
from Blender_AutoTopology.engines.base import engine_items  # noqa: E402

#: Words that describe a feeling, not an algorithm. The dropdown must not
#: use them: a user cannot compare "fast" against "high quality".
BANNED = ("快速", "高质量", "快", "高质")


def _run():
    Blender_AutoTopology.register()
    items = engine_items()
    assert len(items) == 3, "expected 3 engines, got %d" % len(items)
    for engine_id, label, _description in items:
        print("LABEL %s | %s" % (engine_id, label))
        for word in BANNED:
            assert word not in label, "engine %s label still carries %r: %s" % (
                engine_id, word, label)
        assert "·" in label, (
            "engine %s label is not <name> · <school>: %s" % (engine_id, label))
    Blender_AutoTopology.unregister()
    print("=== ENGINE LABEL TEST PASSED ===")


if __name__ == "__main__":
    _run()