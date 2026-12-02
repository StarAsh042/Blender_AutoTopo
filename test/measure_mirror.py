"""Measure: (a) output symmetry, (b) half-remesh then mirror alignment."""
import os, sys, math
_T = os.path.dirname(os.path.abspath(__file__))
_R = os.path.dirname(_T); _P = os.path.dirname(_R)
for _p in (_T, _P):
    if _p not in sys.path: sys.path.insert(0, _p)

import numpy as np
import bmesh
import bpy
import Blender_AutoTopo
from Blender_AutoTopo.utils.mesh_io import blender_to_mesh_data, mirror_mesh_data
from Blender_AutoTopo.engines.base import get_engine


def edge_align(md, axis_idx, tol_deg=15.0):
    v = md.vertices
    seen, dirs = set(), []
    for f in md.faces:
        n = len(f)
        for i in range(n):
            a, b = int(f[i]), int(f[(i + 1) % n])
            k = (min(a, b), max(a, b))
            if k in seen: continue
            seen.add(k)
            d = v[b] - v[a]
            L = np.linalg.norm(d)
            if L < 1e-9: continue
            dirs.append(np.abs(d) / L)
    if not dirs: return 0.0, 0
    c = np.array(dirs)[:, axis_idx]
    lim = math.sin(math.radians(tol_deg))
    return float((c < lim).sum()) / len(dirs), len(dirs)


def sym_err(md, axis_idx):
    v = md.vertices.copy()
    v[:, axis_idx] *= -1.0
    keys = set(map(tuple, np.round(md.vertices, 4)))
    hits = sum(1 for p in map(tuple, np.round(v, 4)) if p in keys)
    return hits / len(keys)


def half_mesh(md, axis_idx):
    """Keep the half on the +axis side, cut exactly at the plane."""
    import bpy as _bpy
    me = _bpy.data.meshes.new("halfsrc")
    me.from_pydata([tuple(v) for v in md.vertices], [],
                   [tuple(int(i) for i in f) for f in md.faces])
    me.update()
    bm = bmesh.new(); bm.from_mesh(me)
    no = [0.0, 0.0, 0.0]; no[axis_idx] = 1.0
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-6,
                           plane_co=(0, 0, 0), plane_no=no, clear_inner=True)
    bm.to_mesh(me); bm.free()
    out = blender_to_mesh_data_mesh(me)
    _bpy.data.meshes.remove(me)
    return out


def blender_to_mesh_data_mesh(me):
    from Blender_AutoTopo.utils.mesh_io import MeshData
    md = MeshData()
    md.vertices = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    faces = []
    for p in me.polygons:
        idx = list(p.vertices)
        for i in range(1, len(idx) - 1):
            faces.append((idx[0], idx[i], idx[i + 1]))
    md.faces = np.array(faces, dtype=np.int64)
    return md


def run(md, target):
    eng_cls = get_engine("quadwild")
    return eng_cls().run(md, target, {"sharp_angle_threshold": 90.0})


def _run():
    Blender_AutoTopo.register()
    print("=== SYMMETRY + HALF ROUTE ===")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0)
    obj = bpy.context.active_object
    data = blender_to_mesh_data(obj)

    r1 = run(data, 300)
    print("plain    faces=%d sym=%.3f align=%.3f/%d" % (
        r1.output_mesh.n_faces, sym_err(r1.output_mesh, 0), *edge_align(r1.output_mesh, 0)))

    mir = mirror_mesh_data(data, "X")
    r2 = run(mir, 600)
    print("mirrored faces=%d sym=%.3f align=%.3f/%d" % (
        r2.output_mesh.n_faces, sym_err(r2.output_mesh, 0), *edge_align(r2.output_mesh, 0)))

    half = half_mesh(data, 0)
    print("half input verts/faces:", half.n_verts, half.n_faces)
    r3 = run(half, 150)
    if r3 is not None:
        h = r3.output_mesh
        print("half     faces=%d align=%.3f/%d" % (h.n_faces, *edge_align(h, 0)))
        rejoined = mirror_mesh_data(h, "X")
        print("half+mirror faces=%d sym=%.3f align=%.3f/%d" % (
            rejoined.n_faces, sym_err(rejoined, 0), *edge_align(rejoined, 0)))

    Blender_AutoTopo.unregister()
    print("=== DONE ===")


_run()