"""Mesh data conversion between Blender Mesh and NumPy arrays."""

import numpy as np
from typing import Tuple, Optional, Dict, Any
import bmesh
import bpy
from mathutils import Matrix, Vector

from ..utils.logger import logger
from ..utils.math_utils import loop_normals_are_trustworthy, plan_loop_normal_repair


class MeshData:
    """Container for mesh data in NumPy format."""

    def __init__(self):
        self.vertices: np.ndarray = np.zeros((0, 3), dtype=np.float64)
        self.faces: np.ndarray = np.zeros((0, 3), dtype=np.int64)
        self.normals: np.ndarray = np.zeros((0, 3), dtype=np.float64)
        self.sharp_edges: set = set()  # Set of (v0, v1) tuples with v0 < v1
        self.vertex_colors: Optional[np.ndarray] = None
        self.uvs: Optional[np.ndarray] = None
        self.edge_keys: Optional[np.ndarray] = None

    @property
    def n_verts(self) -> int:
        return len(self.vertices)

    @property
    def n_faces(self) -> int:
        return len(self.faces)

    def validate(self) -> bool:
        """Check if mesh data is valid."""
        if self.n_verts == 0:
            logger.error("Mesh has no vertices")
            return False
        if self.n_faces == 0:
            logger.error("Mesh has no faces")
            return False
        # Check face indices are in range (handles both int arrays and object arrays)
        if self.faces.dtype == object:
            max_idx = max(max(int(x) for x in face) for face in self.faces)
        else:
            max_idx = int(self.faces.max())
        if max_idx >= self.n_verts:
            logger.error("Face indices out of range")
            return False
        if self.vertices.shape[1] != 3:
            logger.error("Vertices must be (N, 3)")
            return False
        return True


def blender_to_mesh_data(obj: bpy.types.Object) -> MeshData:
    """Convert a Blender mesh object to MeshData.

    Args:
        obj: Blender mesh object (must be of type 'MESH')

    Returns:
        MeshData containing the mesh in NumPy format
    """
    if obj.type != 'MESH':
        raise TypeError(f"Object '{obj.name}' is not a mesh (type: {obj.type})")

    mesh_data = MeshData()

    # Triangulate through Blender's cached loop_triangles instead of a
    # bmesh copy. The bmesh path cost ~243 ms on a 50k-face mesh, of which
    # bmesh.ops.triangulate alone was ~110 ms; loop_triangles keeps the
    # same vertex indices and brings extraction under the 200 ms budget.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.data

    mesh.calc_loop_triangles()
    loop_tris = mesh.loop_triangles

    # Extract vertices using foreach_get (much faster than Python loop)
    n_verts = len(mesh.vertices)
    mesh_data.vertices = np.zeros((n_verts, 3), dtype=np.float64)
    mesh.vertices.foreach_get('co', mesh_data.vertices.ravel())

    # Extract triangle faces directly from loop_triangles
    n_faces = len(loop_tris)
    mesh_data.faces = np.zeros((n_faces, 3), dtype=np.int64)
    loop_tris.foreach_get('vertices', mesh_data.faces.ravel())

    # Extract vertex normals using foreach_get
    mesh_data.normals = np.zeros((n_verts, 3), dtype=np.float64)
    mesh.vertices.foreach_get('normal', mesh_data.normals.ravel())

    # Extract sharp edges
    mesh_data.sharp_edges = set()
    n_edges = len(mesh.edges)
    edge_verts = np.zeros((n_edges, 2), dtype=np.int64)
    mesh.edges.foreach_get('vertices', edge_verts.ravel())
    edge_sharp = np.zeros(n_edges, dtype=bool)
    mesh.edges.foreach_get('use_edge_sharp', edge_sharp)
    # Vectorized: normalize each sharp edge to (min, max) and build the
    # set in one shot instead of a per-edge Python loop.
    if bool(edge_sharp.any()):
        sel = edge_verts[edge_sharp]
        lo = np.minimum(sel[:, 0], sel[:, 1]).tolist()
        hi = np.maximum(sel[:, 0], sel[:, 1]).tolist()
        mesh_data.sharp_edges = set(zip(lo, hi))
    mesh_data.edge_keys = edge_verts

    # NOTE: per-loop UV / vertex-colour extraction was removed here. It was
    # O(n_loops) in Python and no downstream consumer ever read
    # `mesh_data.uvs` / `mesh_data.vertex_colors` (audit finding #24),
    # so it was pure cost on large meshes.

    logger.info(
        f"Imported mesh: {n_verts} vertices, {n_faces} faces, "
        f"{len(mesh_data.sharp_edges)} sharp edges"
    )

    return mesh_data


def _read_loop_normals(mesh) -> np.ndarray:
    """Return the normals Blender will actually shade with, one per loop.

    Reads ``corner_normals``, the only read path that agrees with the shaded
    result. The legacy pair, ``calc_normals_split()`` plus
    ``loops.foreach_get("normal")``, intermittently reported uninitialised
    memory or stale zeros on a mesh that had just been written, so the repair
    below wrote that garbage back into the mesh (issue #8). Blender 4.1 removed
    that legacy path, so on 4.5 ``corner_normals`` is the only source.

    Call this only once the object is linked and the view layer updated: before
    that even ``corner_normals`` is empty.
    """
    return np.array([tuple(c.vector) for c in mesh.corner_normals], dtype=np.float64)


# World-origin mirror planes. Index into a vertex column because the mirror
# is a sign flip on one coordinate axis.

_MIRROR_AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}


def mirror_mesh_data(mesh_data: "MeshData", axis: str) -> "MeshData":
    """Mirror ``mesh_data`` across the world-origin plane normal to ``axis``.

    Returns a new :class:`MeshData` holding the original geometry plus its
    mirror image. Two different uses rely on this:

    * Mirroring the *input* makes the snapshot symmetric but was measured NOT
      to make the output flow axis-parallel (15-degree parallel ratio on a UV
      sphere: 0.204 plain vs 0.200 mirrored, i.e. no change), because the
      engine still explores the whole surface and its field is not
      symmetry-constrained.
    * Mirroring the *output* of a half remesh does produce both: the seam
      lands exactly on the plane so the result is symmetric, and the flow
      follows the cut boundary, giving 0.466 measured. That is the route
      :func:`mirror_retopology` uses.

    Only ``vertices``, ``faces`` and ``normals`` are mirrored. ``sharp_edges``
    indices are duplicated with an offset, and ``uvs`` / ``vertex_colors`` are
    dropped: they are per-corner attributes whose mirroring depends on the UV
    layout, and the retopology does not read them.

    The plane is the world origin. It is not the 3D cursor, deliberately: a
    cursor-relative plane would silently move with an unrelated bit of UI
    state and the user could not tell from the panel which plane was used.
    """
    if axis not in _MIRROR_AXIS_INDEX:
        raise ValueError(f"unknown mirror axis: {axis!r}")

    idx = _MIRROR_AXIS_INDEX[axis]
    out = MeshData()

    verts = np.asarray(mesh_data.vertices, dtype=np.float64)
    mirror = verts.copy()
    mirror[:, idx] = -mirror[:, idx]
    out.vertices = np.vstack([verts, mirror])

    n = len(verts)
    faces = np.asarray(mesh_data.faces, dtype=np.int64)
    # Mirroring reverses winding: flip each face so its normal still points
    # outward after the reflection. Without this the mirrored half shades
    # inside-out and the engine sees inconsistent orientation.
    out.faces = np.vstack([faces, faces[:, ::-1] + n])

    normals = np.asarray(mesh_data.normals, dtype=np.float64)
    if normals.size:
        mirror_n = normals.copy()
        mirror_n[:, idx] = -mirror_n[:, idx]
        out.normals = np.vstack([normals, mirror_n])

    edges = set()
    for a, b in mesh_data.sharp_edges:
        edges.add((min(a, b), max(a, b)))
        ma, mb = a + n, b + n
        edges.add((min(ma, mb), max(ma, mb)))
    out.sharp_edges = edges

    return out


def _bisect_to_half(mesh_data: "MeshData", axis: str) -> Optional["MeshData"]:
    """Cut ``mesh_data`` at the plane and keep the positive half."""
    import bmesh

    idx = _MIRROR_AXIS_INDEX[axis]
    me = bpy.data.meshes.new("_autotopo_half")
    try:
        me.from_pydata(
            [tuple(v) for v in mesh_data.vertices], [],
            [tuple(int(i) for i in f) for f in mesh_data.faces],
        )
        me.update()
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            normal = [0.0, 0.0, 0.0]
            normal[idx] = 1.0
            bmesh.ops.bisect_plane(
                bm,
                geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                dist=1e-6,
                plane_co=(0.0, 0.0, 0.0),
                plane_no=tuple(normal),
                clear_inner=True,
            )
            bm.to_mesh(me)
        finally:
            bm.free()
        return _mesh_to_mesh_data(me)
    finally:
        bpy.data.meshes.remove(me)


def _mesh_to_mesh_data(me) -> "MeshData":
    """Convert a ``bpy.types.Mesh`` to :class:`MeshData` (triangulated)."""
    out = MeshData()
    out.vertices = np.array([tuple(v.co) for v in me.vertices], dtype=np.float64)
    me.calc_loop_triangles()
    tris = np.array(
        [tuple(t.vertices) for t in me.loop_triangles], dtype=np.int64)
    out.faces = tris.reshape(-1, 3)
    return out


def seam_vertices(mesh_data: "MeshData", axis: str, tol: float = 1e-6):
    """Indices of vertices lying on the mirror plane, for a weld pass."""
    idx = _MIRROR_AXIS_INDEX[axis]
    return np.where(np.abs(mesh_data.vertices[:, idx]) <= tol)[0]





def weld_mirror_seam(mesh_data: "MeshData", axis: str, tol: float = 1e-5) -> "MeshData":
    """Merge the duplicate vertices :func:`mirror_mesh_data` leaves on the seam.

    The mirror duplicates every vertex, so the ones that sat exactly on the
    plane end up as two coincident copies. Left alone the two halves form two
    separate shells that touch but do not share topology, which shows up as a
    visible seam and breaks any later edge-loop or subdivision work.

    Only vertices within ``tol`` of the plane are candidates, so interior pairs
    that happen to coincide are not welded by accident.
    """
    idx = _MIRROR_AXIS_INDEX[axis]
    verts = mesh_data.vertices
    if verts.size == 0:
        return mesh_data

    on_plane = np.where(np.abs(verts[:, idx]) <= tol)[0]
    if on_plane.size < 2:
        return mesh_data

    # Group the on-plane vertices by full position, keeping the first seen.
    keys = {}
    remap = np.arange(len(verts), dtype=np.int64)
    for i in on_plane:
        key = tuple(np.round(verts[i], 6))
        first = keys.get(key)
        if first is None:
            keys[key] = int(i)
        else:
            remap[i] = first

    merged_count = int((remap != np.arange(len(verts))).sum())
    if merged_count == 0:
        return mesh_data

    faces = remap[mesh_data.faces]
    # A face with two corners on the same vertex collapses; drop it rather than
    # emitting a degenerate face, which Blender would reject.
    keep = np.array([len(set(row.tolist())) == row.size for row in faces])

    # Compact: drop the vertices nothing references any more.
    used = np.unique(faces[keep]) if keep.any() else np.array([], dtype=np.int64)
    new_index = np.full(len(verts), -1, dtype=np.int64)
    new_index[used] = np.arange(len(used), dtype=np.int64)

    out = MeshData()
    out.vertices = (verts[used] if used.size
                    else np.zeros((0, 3), dtype=np.float64))
    out.faces = (new_index[faces[keep]] if keep.any()
                 else np.zeros((0, 3), dtype=np.int64))
    if mesh_data.normals is not None and len(mesh_data.normals) == len(verts):
        out.normals = mesh_data.normals[used] if used.size else None
    logger.info(
        f"接缝焊接：轴 {axis}，合并 {merged_count} 个顶点，"
        f"丢弃 {int((~keep).sum())} 个退化面"
    )
    return out


def _repair_unrepresentable_loop_normals(mesh) -> int:
    """Give loops whose stored normal came back zero their face normal instead.

    Blender before 4.1 stores a custom split normal as a short2 offset from the
    loop's own reference normal, so a normal exactly opposite that reference is
    the singularity of the encoding and decodes as a zero vector. On 4.1+ the
    same thing happens when the vertex normal we were handed is zero because the
    vertex only touches faces the build dropped. Either way the loop has no
    direction and shades as a hole, which is the "degenerate" look reported on
    3.4 (issue #8).

    Runs after the custom normals are written and reads back what Blender
    actually stored, so it touches only loops that lost their normal. Every
    other loop keeps exactly the normal the engine produced.

    Returns the number of loops repaired.
    """
    stored = _read_loop_normals(mesh)
    if not loop_normals_are_trustworthy(stored):
        # Nothing trustworthy to repair against: leave the mesh exactly as it is
        # rather than writing a value we could not read.
        return 0
    face_normals = np.zeros((len(mesh.polygons), 3), dtype=np.float64)
    mesh.polygons.foreach_get("normal", face_normals.ravel())
    face_areas = np.zeros(len(mesh.polygons), dtype=np.float64)
    mesh.polygons.foreach_get("area", face_areas)

    face_of_loop = np.zeros(len(mesh.loops), dtype=np.int64)
    for p in mesh.polygons:
        face_of_loop[p.loop_start:p.loop_start + p.loop_total] = p.index

    repaired, count = plan_loop_normal_repair(
        stored, face_of_loop, face_normals, face_areas
    )
    if count == 0:
        return 0  # the broken loops all sit on faces with no direction either

    mesh.normals_split_custom_set([tuple(v) for v in repaired.tolist()])
    logger.warning(
        "Repaired %d loop normal(s) Blender could not store on '%s'",
        count, mesh.name,
    )
    return count


def _is_zero_area(vertices: np.ndarray, face: Tuple[int, ...]) -> bool:
    """True when a polygon encloses no area, so it has no normal direction.

    Uses Newell's method, which sums the cross products of consecutive edges.
    For a quad that is folded flat the two fan triangles cancel exactly, and a
    plain fan cross product would report area that the polygon does not have.
    """
    acc = np.zeros(3, dtype=np.float64)
    count = len(face)
    for i in range(count):
        x0, y0, z0 = vertices[face[i]]
        x1, y1, z1 = vertices[face[(i + 1) % count]]
        acc[0] += (y0 - y1) * (z0 + z1)
        acc[1] += (z0 - z1) * (x0 + x1)
        acc[2] += (x0 - x1) * (y0 + y1)
    return float(acc[0] ** 2 + acc[1] ** 2 + acc[2] ** 2) == 0.0


def mesh_data_to_blender(
    mesh_data: MeshData,
    name: str = "AutoTopo_Output",
    collection: Optional[bpy.types.Collection] = None,
    matrix_world: Optional["Matrix"] = None,
) -> bpy.types.Object:
    """Convert MeshData to a Blender mesh object using bmesh.

    ``mesh_data.vertices`` is in the source object's *local* space, because
    ``blender_to_mesh_data`` extracts local coordinates. Pass the source
    object's ``matrix_world`` as ``matrix_world`` so the result lands on top
    of the input instead of at the world origin at unit scale.

    Args:
        mesh_data: MeshData containing the output mesh
        name: Name for the new object
        collection: Target collection (uses active collection if None)
        matrix_world: Transform to give the new object; identity if None

    Returns:
        The newly created Blender object
    """
    if not mesh_data.validate():
        raise ValueError("Invalid mesh data, cannot create Blender mesh")

    n_verts = mesh_data.n_verts

    # Use bmesh for reliable mesh creation
    bm = bmesh.new()

    # Add vertices
    bm_verts = []
    for v in mesh_data.vertices:
        bm_verts.append(bm.verts.new(v.tolist()))

    # Add faces — support mixed tri/quad faces
    # Prefer _quad_faces/_tri_faces if available (from quad extraction pipeline)
    quad_faces = getattr(mesh_data, '_quad_faces', None)
    tri_faces = getattr(mesh_data, '_tri_faces', None)

    if quad_faces is not None and tri_faces is not None:
        # Use preserved quad/tri info from pipeline
        all_output_faces = list(quad_faces) + list(tri_faces)
    else:
        # Fallback: use mesh_data.faces (may be mixed tri/quad object array)
        all_output_faces = []
        for f in mesh_data.faces:
            all_output_faces.append(tuple(int(x) for x in f))

    skipped_faces = 0
    for face_verts in all_output_faces:
        if _is_zero_area(mesh_data.vertices, face_verts):
            # bmesh accepts a sliver whose corners are collinear, but it has no
            # direction to shade with. On 4.1+ that leaves a zero-length custom
            # normal that even the repair below cannot fix, because the face has
            # no normal to lend it. It covers no pixels, so drop it.
            skipped_faces += 1
            continue
        try:
            bm.faces.new([bm_verts[i] for i in face_verts])
        except ValueError:
            # Degenerate or duplicate face: skip it, but count it so the
            # reported face count matches the geometry we actually built.
            skipped_faces += 1

    if skipped_faces:
        logger.warning(
            "Skipped %d degenerate/duplicate faces out of %d while building '%s'",
            skipped_faces, len(all_output_faces), name,
        )

    # Smooth shading: a retopologized surface is meant to read as one smooth
    # shell. Without this every polygon is flat-shaded, which both looks
    # faceted and overrides the custom normals we write below.
    for face in bm.faces:
        face.smooth = True

    # Write bmesh to a new Blender mesh
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    # Set sharp edges
    for edge in mesh.edges:
        v0, v1 = edge.vertices
        key = (min(v0, v1), max(v0, v1))
        if key in mesh_data.sharp_edges:
            edge.use_edge_sharp = True

    # Set vertex normals if available
    if mesh_data.normals is not None and len(mesh_data.normals) == n_verts:
        # Blender 4.1 removed Mesh.use_auto_smooth and made custom split
        # normals always take effect, so there is no flag left to set.
        normals_list = [tuple(n.tolist()) for n in mesh_data.normals]
        mesh.normals_split_custom_set_from_vertices(normals_list)

    # Create object
    obj = bpy.data.objects.new(name, mesh)

    # Vertices are in the source object's local space, so the result needs the
    # source transform or it lands at the origin at unit scale.
    if matrix_world is not None:
        obj.matrix_world = matrix_world

    # Link to collection
    if collection is None:
        collection = bpy.context.collection
    collection.objects.link(obj)

    if mesh_data.normals is not None and len(mesh_data.normals) == n_verts:
        # Only now can the stored normals be read back. Before the object is
        # linked and evaluated, Blender reports either uninitialised memory or an
        # empty cache -- on 3.6 that made this repair read garbage and write it
        # into the mesh. See issue #8.
        bpy.context.view_layer.update()
        _repair_unrepresentable_loop_normals(mesh)

    logger.info(
        f"Created Blender object '{name}': "
        f"{n_verts} vertices, {len(mesh.polygons)} faces"
    )
    return obj


def obj_to_mesh_data(filepath: str) -> MeshData:
    """Load an OBJ file into MeshData with mixed tri/quad support.

    N-gons (>4 verts) are fan-triangulated into the triangle list.
    Fills ``_quad_faces`` / ``_tri_faces`` so that
    ``mesh_data_to_blender`` outputs mixed faces correctly.

    Args:
        filepath: Path to the OBJ file

    Returns:
        MeshData with vertices, faces and quad/tri face lists
    """
    from ..engines.obj_io import read_obj
    from ..utils.math_utils import compute_vertex_normals

    vertices, faces = read_obj(filepath)

    quad_faces = []
    tri_faces = []
    for face in faces:
        if len(face) == 4:
            quad_faces.append(face)
        elif len(face) == 3:
            tri_faces.append(face)
        elif len(face) > 4:
            # Fan triangulation for n-gons
            for j in range(1, len(face) - 1):
                tri_faces.append((face[0], face[j], face[j + 1]))

    result = MeshData()
    result.vertices = vertices
    all_faces = quad_faces + tri_faces
    result.faces = (
        np.array(all_faces, dtype=object) if all_faces
        else np.array([], dtype=object)
    )
    result._quad_faces = quad_faces
    result._tri_faces = tri_faces

    # Compute vertex normals via triangulated faces
    tri_for_normals = []
    for f in quad_faces:
        tri_for_normals.append((f[0], f[1], f[2]))
        tri_for_normals.append((f[0], f[2], f[3]))
    tri_for_normals.extend(tri_faces)
    if tri_for_normals:
        tri_arr = np.array(tri_for_normals, dtype=np.int64)
        result.normals = compute_vertex_normals(vertices, tri_arr)

    return result


