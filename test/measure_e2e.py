"""End-to-end mirror route: operator half remesh -> mirrored output."""
import os, sys, math, time
_T = os.path.dirname(os.path.abspath(__file__))
_R = os.path.dirname(_T); _P = os.path.dirname(_R)
for _p in (_T, _P):
    if _p not in sys.path: sys.path.insert(0, _p)

import numpy as np
import bpy
import Blender_AutoTopo
from Blender_AutoTopo.utils.mesh_io import _bisect_to_half, mirror_mesh_data
from Blender_AutoTopo.utils.mesh_io import blender_to_mesh_data
from Blender_AutoTopo.engines.base import get_engine


def align(md, idx, tol=15.0):
    v = md.vertices; seen=set(); dirs=[]
    for f in md.faces:
        n=len(f)
        for i in range(n):
            a,b=int(f[i]),int(f[(i+1)%n]); k=(min(a,b),max(a,b))
            if k in seen: continue
            seen.add(k); d=v[b]-v[a]; L=np.linalg.norm(d)
            if L>1e-9: dirs.append(np.abs(d)/L)
    c=np.array(dirs)[:,idx]; return float((c<math.sin(math.radians(tol))).sum())/len(dirs), len(dirs)


def sym(md, idx):
    v=md.vertices.copy(); v[:,idx]*=-1
    keys=set(map(tuple,np.round(md.vertices,4)))
    return sum(1 for p in map(tuple,np.round(v,4)) if p in keys)/len(keys)


def _run():
    Blender_AutoTopo.register()
    props = bpy.context.scene.auto_topo
    print("=== E2E MIRROR ===")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0)
    obj = bpy.context.active_object
    full = blender_to_mesh_data(obj)
    print("input:", full.n_verts, full.n_faces)

    eng = get_engine("quadwild")()

    # baseline: whole mesh, no mirror
    props.mirror_axis = "NONE"
    r0 = eng.run(full, 300, {"sharp_angle_threshold": 90.0})
    a0, n0 = align(r0.output_mesh, 0)
    print("baseline  faces=%-4d sym=%.3f align=%.3f/%d" % (
        r0.output_mesh.n_faces, sym(r0.output_mesh,0), a0, n0))

    # mirror route: bisect -> half remesh -> mirror output
    props.mirror_axis = "X"
    half = _bisect_to_half(full, "X")
    print("half input:", half.n_verts, half.n_faces)
    r1 = eng.run(half, 150, {"sharp_angle_threshold": 90.0})
    merged = mirror_mesh_data(r1.output_mesh, "X")
    a1, n1 = align(merged, 0)
    print("mirrored  faces=%-4d sym=%.3f align=%.3f/%d" % (
        merged.n_faces, sym(merged,0), a1, n1))

    print("ALIGN_GAIN %.3f -> %.3f (x%.2f)" % (a0, a1, a1/a0 if a0 else 0))
    print("SYMMETRY baseline=%.3f mirrored=%.3f" % (sym(r0.output_mesh,0), sym(merged,0)))
    Blender_AutoTopo.unregister()
    print("=== DONE ===")


_run()