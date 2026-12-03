"""Mirror-axis guard (item 1).

Measures the property the user actually asked for: generated topology that
runs parallel to the mirror axis. The measured route is "bisect to one half,
remesh, mirror the output", not "mirror the input" -- mirroring the input was
measured to change nothing (0.204 -> 0.200).
"""
import os, sys, math
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TEST_DIR)
_PACKAGE_PARENT = os.path.dirname(_PROJECT_ROOT)
for _p in (_TEST_DIR, _PACKAGE_PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


BLENDER_TEST = True


def _axis_parallel(mesh_data, axis_idx, tol_deg=15.0):
    """Fraction of edges within tol_deg of the mirror plane."""
    import numpy as np
    v = mesh_data.vertices
    seen, dirs = set(), []
    for f in mesh_data.faces:
        n = len(f)
        for i in range(n):
            a, b = int(f[i]), int(f[(i + 1) % n])
            k = (min(a, b), max(a, b))
            if k in seen:
                continue
            seen.add(k)
            d = v[b] - v[a]
            length = np.linalg.norm(d)
            if length > 1e-9:
                dirs.append(np.abs(d) / length)
    if not dirs:
        return 0.0
    cos_n = np.array(dirs)[:, axis_idx]
    return float((cos_n < math.sin(math.radians(tol_deg))).sum()) / len(dirs)


def _symmetric(mesh_data, axis_idx):
    import numpy as np
    v = mesh_data.vertices.copy()
    v[:, axis_idx] *= -1.0
    keys = set(map(tuple, np.round(mesh_data.vertices, 4)))
    hits = sum(1 for p in map(tuple, np.round(v, 4)) if p in keys)
    return hits / len(keys)


def _run():
    import numpy as np
    import bpy
    import Blender_AutoTopology
    from Blender_AutoTopology.utils.mesh_io import (
        MeshData, _bisect_to_half, blender_to_mesh_data, mirror_mesh_data,
        seam_vertices)
    from Blender_AutoTopology.engines.base import get_engine

    Blender_AutoTopology.register()
    print("=== mirror axis test ===")

    # -- geometry of the mirror itself --
    md = MeshData()
    md.vertices = np.array([[1.0, 0.0, 0.0], [2.0, 1.0, 0.0], [2.0, 0.0, 1.0]],
                           dtype=np.float64)
    md.faces = np.array([[0, 1, 2]], dtype=np.int64)
    md.sharp_edges = {(0, 1)}

    out = mirror_mesh_data(md, "X")
    assert (out.n_verts, out.n_faces) == (6, 2), (out.n_verts, out.n_faces)
    assert np.allclose(out.vertices[:3], md.vertices), "original half changed"
    expect = md.vertices.copy(); expect[:, 0] *= -1
    assert np.allclose(out.vertices[3:], expect), "mirror half wrong"
    assert list(out.faces[1]) == [5, 4, 3], "winding must flip on reflection"
    assert len(out.sharp_edges) == 2, out.sharp_edges
    print("mirror geometry exact, winding flipped")

    for bad in ("Q", "", "x"):
        try:
            mirror_mesh_data(md, bad)
        except ValueError:
            continue
        raise AssertionError("axis %r must raise" % (bad,))
    print("unknown axis rejected")

    # -- half cut puts the seam on the plane --
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.0)
    obj = bpy.context.active_object
    full = blender_to_mesh_data(obj)
    half = _bisect_to_half(full, "X")
    assert half is not None and half.validate()
    assert half.n_verts < full.n_verts, "half cut kept everything"
    assert half.vertices[:, 0].min() > -1e-6, "half cut kept the -X side"
    seam = seam_vertices(half, "X")
    assert len(seam) > 0, "half cut produced no seam vertices"
    print("half cut: %d/%d -> %d/%d, seam %d" % (
        full.n_verts, full.n_faces, half.n_verts, half.n_faces, len(seam)))

    # -- the measured claim: half remesh + mirror doubles axis alignment --
    eng_cls = get_engine("quadwild")
    if not eng_cls.is_available():
        print("quadwild unavailable, skipping alignment measurement")
    else:
        eng = eng_cls()
        r_full = eng.run(full, 300, {"sharp_angle_threshold": 90.0})
        base = _axis_parallel(r_full.output_mesh, 0)

        r_half = eng.run(half, 150, {"sharp_angle_threshold": 90.0})
        merged = mirror_mesh_data(r_half.output_mesh, "X")
        got = _axis_parallel(merged, 0)

        print("align plain=%.3f mirrored=%.3f" % (base, got))
        # Assert the RATIO only. Two runs on this machine measured
        # 0.225 -> 0.481 and 0.231 -> 0.466, but CI produced 0.213 -> 0.363,
        # so QuadWild is not deterministic enough for an absolute floor -- an
        # earlier 0.40 floor failed CI at 0.363 while the route was working
        # exactly as intended. What is stable across all three runs is the
        # ratio (x2.14, x2.01, x1.70), which is what the route actually
        # buys: dropping the half-cut falls back to ~1.0.
        assert got > base * 1.5, (
            "mirror route must substantially raise axis alignment: "
            "%.3f -> %.3f (x%.2f)" % (base, got, got / base if base else 0))

        sym = _symmetric(merged, 0)
        print("symmetry plain=%.3f mirrored=%.3f" % (
            _symmetric(r_full.output_mesh, 0), sym))
        assert sym > 0.99, "mirrored output must be symmetric: %.3f" % sym

    # -- seam welding must join the two halves into one surface --
    from Blender_AutoTopology.utils.mesh_io import weld_mirror_seam
    if eng_cls.is_available():
        unmerged = mirror_mesh_data(r_half.output_mesh, "X")
        welded = weld_mirror_seam(unmerged, "X")
        print("weld: %d -> %d verts, %d -> %d faces" % (
            unmerged.n_verts, welded.n_verts,
            unmerged.n_faces, welded.n_faces))
        assert welded.n_verts < unmerged.n_verts, (
            "welding must merge the duplicated seam vertices")
        assert welded.validate(), "welded mesh must pass validate()"
        # Two halves become one shell only if no vertex is left duplicated
        # across the plane, which is the whole point of the weld.
        dup = len(welded.vertices) - len(set(
            map(tuple, np.round(welded.vertices, 6))))
        assert dup == 0, "welded mesh still has %d duplicate vertices" % dup
        print("welded seam, 0 duplicate vertices")

        # Welding must be a no-op on an already welded mesh.
        again = weld_mirror_seam(welded, "X")
        assert again.n_verts == welded.n_verts, again.n_verts
        print("weld is idempotent")

    props = bpy.context.scene.auto_topo
    assert props.mirror_axis == "NONE", props.mirror_axis
    assert props.mirror_merge is True
    print("defaults: axis = %s, merge = %s" % (props.mirror_axis, props.mirror_merge))

    Blender_AutoTopology.unregister()
    print("=== MIRROR AXIS TEST PASSED ===")


def test_mirror_axis():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()