# -*- coding: utf-8 -*-
"""Compare the WORLD and OBJECT mirror spaces on a moved, rotated object.

Run: blender -b --factory-startup --python test/probe_mirror_space.py
Prints SPACE lines (one per space) and SYM lines (symmetry + winding).

The two spaces must produce different geometry on a moved object. If they
do not, the space argument is not reaching the mirror math.

Symmetry is measured in the frame the mirror ran in: world axes for WORLD,
object-local axes for OBJECT. Measuring a world-space mirror in local
coordinates reports 0.5 on a correct result, because the local X axis is
no longer the mirror axis.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, os.path.dirname(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402
import bpy  # noqa: E402
from mathutils import Euler  # noqa: E402

import Blender_AutoTopology  # noqa: E402
from Blender_AutoTopology.utils.mesh_io import (  # noqa: E402
    blender_to_mesh_data,
    symmetrize_mesh_data,
)


def _make_cube():
    """A cube turned and moved, so the two mirror spaces differ."""
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    obj = bpy.context.active_object
    obj.location = (3.0, 0.0, 0.0)
    obj.rotation_euler = Euler((0.0, 0.0, 0.6), 'XYZ')
    bpy.context.view_layer.update()
    return obj


def _to_frame(vertices, matrix_world, space):
    """Vertices in the frame the mirror ran in."""
    verts = np.asarray(vertices, dtype=np.float64)
    if space == 'OBJECT':
        return verts
    m = np.array(matrix_world, dtype=np.float64)
    return verts @ m[:3, :3].T + m[:3, 3]


def _symmetry(verts, axis):
    """Fraction of vertices whose mirror image is also a vertex."""
    idx = {"X": 0, "Y": 1, "Z": 2}[axis]
    mirrored = verts.copy()
    mirrored[:, idx] *= -1.0
    keys = set(map(tuple, np.round(verts, 4)))
    hits = sum(1 for p in map(tuple, np.round(mirrored, 4)) if p in keys)
    return hits / max(len(keys), 1)


def _signed_volume(mesh_data, verts):
    """Signed volume of the result; negative means the winding was flipped.

    The centroid rule does not work here. A WORLD mirror of an off-centre
    object yields two disconnected shells, and the centroid sits between
    them, so half the faces look "inward" on a perfectly valid mesh. The
    divergence-theorem volume is positive for outward winding however many
    shells there are.
    """
    faces = list(getattr(mesh_data, "_quad_faces", [])) + \
        list(getattr(mesh_data, "_tri_faces", []))
    if not faces:
        faces = [tuple(int(x) for x in row) for row in np.asarray(mesh_data.faces)]
    total = 0.0
    for face in faces:
        for j in range(1, len(face) - 1):
            a, b, c = verts[face[0]], verts[face[j]], verts[face[j + 1]]
            total += float(np.dot(a, np.cross(b, c))) / 6.0
    return total


def _run():
    Blender_AutoTopology.register()
    print("=== mirror space test ===")
    obj = _make_cube()
    base = blender_to_mesh_data(obj)
    matrix_world = obj.matrix_world.copy()
    results = {}
    for space in ('WORLD', 'OBJECT'):
        sym = symmetrize_mesh_data(
            base, 'X', space=space, matrix_world=matrix_world)
        assert sym is not None and sym.validate(), '%s: invalid result' % space
        frame = _to_frame(sym.vertices, matrix_world, space)
        lo, hi = frame.min(axis=0), frame.max(axis=0)
        ratio = _symmetry(frame, 'X')
        volume = _signed_volume(sym, frame)
        print('SPACE %s verts=%d faces=%d centre=%.4f,%.4f,%.4f size=%.4f'
              % (space, sym.n_verts, sym.n_faces,
                 (lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, (lo[2] + hi[2]) / 2.0,
                 hi[0] - lo[0]))
        print('SYM %s ratio=%.4f volume=%.4f' % (space, ratio, volume))
        assert ratio >= 0.99, '%s: symmetry ratio %.3f' % (space, ratio)
        assert volume > 0.0, '%s: signed volume %.3f, winding flipped' % (
            space, volume)
        results[space] = (sym.n_verts, sym.n_faces, tuple(np.round(lo, 4)))
    assert results['WORLD'] != results['OBJECT'], \
        'WORLD and OBJECT produced identical geometry; space is not wired'
    print('SPACE differs=yes')
    Blender_AutoTopology.unregister()
    print("=== MIRROR SPACE TEST PASSED ===")


if __name__ == "__main__":
    _run()