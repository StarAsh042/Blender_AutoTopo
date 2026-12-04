# -*- coding: utf-8 -*-
"""猴头走插件完整管线（镜像 + 三引擎拓扑）的数字门与线框验收。

用法：
  blender -b --factory-startup --python-exit-code 1 --python test/verify_suzanne_pipeline.py
"""
import os, sys, json, time, math, traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_PARENT = os.path.dirname(_ROOT)
for _p in (_HERE, _PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    import scipy  # noqa: F401
except ImportError:
    sys.path.append(r"C:\Program Files (x86)\Python\lib\site-packages")

import bpy
import bmesh
from mathutils import Vector

OUT = os.path.join(_ROOT, "deliverables", "suzanne_wire")
os.makedirs(OUT, exist_ok=True)

ENGINES = ("autoremesher", "quadriflow", "quadwild")
DEADLINE = 360.0  # per engine seconds, generous for native solver


def clear_scene():
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)


def make_suzanne():
    clear_scene()
    bpy.ops.mesh.primitive_monkey_add(size=1.0, location=(0, 0, 0))
    obj = bpy.context.active_object
    obj.name = "Suzanne_source"
    return obj


def audit_mesh(obj):
    """Return numeric topology audit for a Blender mesh object."""
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    boundary = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    nonmanifold = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    loose_v = sum(1 for v in bm.verts if not v.link_edges)
    loose_e = sum(1 for e in bm.edges if not e.link_faces)
    degenerate = sum(1 for f in bm.faces if f.calc_area() <= 1e-10)
    # Signed volume via tetrahedron fan around origin (triangulated copy)
    tri = bmesh.new()
    tri.from_mesh(me)
    bmesh.ops.triangulate(tri, faces=list(tri.faces))
    vol = 0.0
    for f in tri.faces:
        vs = [v.co for v in f.verts]
        if len(vs) == 3:
            vol += vs[0].dot(vs[1].cross(vs[2])) / 6.0
    tri.free()
    bm.free()
    # Symmetry: nearest-neighbor distance between vertices and their
    # mirrored counterparts. Engines resample vertices, so exact pairing is
    # meaningless; a tolerant ratio is the observable behavior.
    import numpy as np
    co = np.array([[v.co.x, v.co.y, v.co.z] for v in me.vertices], dtype=float)
    mir = co.copy()
    mir[:, 0] *= -1.0
    diag = float(np.linalg.norm(co.max(axis=0) - co.min(axis=0)))
    best = np.full(len(co), 1e9)
    for i in range(0, len(co), 64):
        d = np.linalg.norm(co[i:i+64, None, :] - mir[None, :, :], axis=2)
        best[i:i+64] = d.min(axis=1)
    return {
        "sym_mean_d": round(float(best.mean()), 5),
        "sym_max_d": round(float(best.max()), 5),
        "sym_ratio_1pct": round(float((best < diag * 0.01).mean()), 4),
        "sym_ratio_2pct": round(float((best < diag * 0.02).mean()), 4),
        "verts": len(me.vertices),
        "faces": len(me.polygons),
        "boundary_edges": boundary,
        "nonmanifold_edges": nonmanifold,
        "loose_verts": loose_v,
        "loose_edges": loose_e,
        "degenerate_faces": degenerate,
        "signed_volume": round(vol, 6),
    }


def render_wire(obj, engine):
    """Render front/side/iso wireframe views using a Wireframe modifier."""
    sc = bpy.context.scene
    for ob in bpy.data.objects:
        ob.hide_render = (ob.name != obj.name)
    sc.render.engine = 'BLENDER_WORKBENCH'
    sc.render.resolution_x = 900
    sc.render.resolution_y = 700
    sc.render.resolution_percentage = 100
    sc.display.shading.type = 'SOLID'
    sc.display.shading.light = 'FLAT'
    sc.display.shading.color_type = 'SINGLE'
    sc.display.shading.single_color = (0.95, 0.95, 0.95)
    sc.world.color = (0.10, 0.11, 0.13)
    wf = obj.modifiers.new("audit_wireframe", 'WIREFRAME')
    wf.thickness = 0.006
    wf.use_replace=True; wf.use_even_offset=False
    cam_data = bpy.data.cameras.new("wire_cam")
    cam = bpy.data.objects.new("wire_cam", cam_data)
    bpy.context.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = 2.6
    target = Vector((0, 0, 0))
    views = {
        "front": (0.0, -5.0, 0.0),
        "side": (5.0, 0.0, 0.0),
        "iso": (3.6, -4.8, 3.0),
    }
    made = []
    for name, loc in views.items():
        cam.location = loc
        cam.rotation_euler = (target - cam.location).to_track_quat('-Z', 'Y').to_euler()
        sc.render.filepath = os.path.join(OUT, "%s_%s.png" % (engine, name))
        bpy.ops.render.render(write_still=True)
        made.append(sc.render.filepath)
    obj.modifiers.remove(wf)
    bpy.data.objects.remove(cam, do_unlink=True)
    return made


def run_engine(engine, ops_mod):
    props = bpy.context.scene.auto_topo
    props.engine = engine
    props.mirror_axis = 'X'
    props.mirror_space = 'OBJECT'
    props.target_face_count = 1000
    obj = make_suzanne()
    r = bpy.ops.autotopo.retopologize()
    assert r == {'FINISHED'}, "retopologize returned %r for %s" % (r, engine)
    t0 = time.time()
    while time.time() - t0 < DEADLINE and props.is_processing:
        ret = ops_mod._poll_timer()
        if ret is None:
            break
        time.sleep(0.2)
    result = {
        "engine": engine,
        "finished": not props.is_processing,
        "status": props.status_message,
        "elapsed": round(time.time() - t0, 2),
        "last_result_info": props.last_result_info,
    }
    if props.is_processing:
        result["audit"] = None
    else:
        found = [o for o in bpy.data.objects if o.name.endswith('_retopo')]
        if not found:
            result["audit"] = None
            result["error"] = "no _retopo object created"
        else:
            out = found[-1]
            result["audit"] = audit_mesh(out)
            result["wireframes"] = render_wire(out, engine)
    return result


def main():
    import importlib
    mod = importlib.import_module('Blender_AutoTopology')
    mod.register()
    import Blender_AutoTopology.ui.operators as ops_mod
    results = []
    for eng in ENGINES:
        try:
            res = run_engine(eng, ops_mod)
        except Exception as e:
            res = {"engine": eng, "error": repr(e), "traceback": traceback.format_exc()}
        results.append(res)
        print("ENGINE_RESULT " + json.dumps(res, ensure_ascii=False))
    mod.unregister()
    with open(os.path.join(OUT, "audit.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2)
    print("VERIFY_DONE " + json.dumps({"engines": len(results),
          "with_audit": sum(1 for r in results if r.get("audit"))}))


if __name__ == "__main__":
    main()