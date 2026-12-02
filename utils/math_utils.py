"""Math utilities for vector computations on triangle meshes.

All functions are numpy-vectorized: they run on meshes with
hundreds of thousands of faces, so per-face Python loops are not an
option here.
"""

import numpy as np
from typing import Tuple, Optional


def compute_face_normals(
    vertices: np.ndarray,
    faces: np.ndarray
) -> np.ndarray:
    """Compute per-face normals.

    Args:
        vertices: (N, 3) vertex positions
        faces: (M, 3) triangle face indices

    Returns:
        normals: (M, 3) per-face unit normals
    """
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-12)
    return normals / norms


def _usable_triangles(
    faces: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Drop triangles that carry no usable surface direction.

    A zero-area triangle has no normal, and a triangle that appears twice is
    still one surface. Counting either one twice is what cancels a vertex out:
    the QuadWild output on a 950k-face scan contained 774 overlapping triangles
    (227 of them wound opposite), which left 779 of 6864 vertex normals summing
    to exactly (0, 0, 0). Blender 3.4 stores such a normal literally and shades
    the surface wrong -- the regression behind issue #8. Trimesh filters invalid
    faces out of its vertex-normal accumulation for the same reason.

    Duplicate detection keeps the first winding it sees, so direction survives.
    """
    keep = face_areas > 0.0
    faces, face_normals, face_areas = faces[keep], face_normals[keep], face_areas[keep]

    if len(faces) > 1:
        _unique, first = np.unique(np.sort(faces, axis=1), axis=0, return_index=True)
        if len(first) != len(faces):
            first = np.sort(first)
            faces, face_normals, face_areas = faces[first], face_normals[first], face_areas[first]

    return faces, face_normals, face_areas


def compute_vertex_normals(
    vertices: np.ndarray,
    faces: np.ndarray,
    face_normals: Optional[np.ndarray] = None
) -> np.ndarray:
    """Compute per-vertex normals (area-weighted average of face normals).

    Degenerate and duplicate triangles are dropped first so a vertex only
    averages real surface: see ``_usable_triangles``. The remaining vertices
    with no usable normal sit on geometry with no area, which draws nothing.

    Args:
        vertices: (N, 3) vertex positions
        faces: (M, 3) triangle face indices
        face_normals: (M, 3) precomputed face normals (optional)

    Returns:
        normals: (N, 3) per-vertex unit normals
    """
    n_verts = len(vertices)
    if len(faces) == 0:
        return np.zeros((n_verts, 3), dtype=np.float64)
    if face_normals is None:
        face_normals = compute_face_normals(vertices, faces)

    # Area-weighted: weight by face area
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    face_areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)

    faces, face_normals, face_areas = _usable_triangles(
        faces, face_normals, face_areas
    )
    if len(faces) == 0:
        return np.zeros((n_verts, 3), dtype=np.float64)

    vert_normals = np.zeros((n_verts, 3), dtype=np.float64)
    weighted_normals = face_normals * face_areas[:, np.newaxis]

    for j in range(3):
        np.add.at(vert_normals, faces[:, j], weighted_normals)

    norms = np.linalg.norm(vert_normals, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-12)
    return vert_normals / norms


def loop_normals_are_trustworthy(normals: np.ndarray) -> bool:
    """True when a loop-normal read can be believed.

    A unit normal is at most 1 long, so anything far past that is uninitialised
    memory rather than data. On 3.6 ``loops.foreach_get("normal")`` returns
    exactly that for a mesh that was just written: values up to 1e38, or NaN.
    The repair must never treat such a buffer as geometry and write it back,
    which is what produced the broken 3.6 surface in issue #8.

    Args:
        normals: (L, 3) normals as read back from Blender.

    Returns:
        False when the buffer is visibly not a set of unit normals.
    """
    if len(normals) == 0:
        return True
    if not np.isfinite(normals).all():
        return False
    return float(np.linalg.norm(normals, axis=1).max()) <= 10.0


def plan_loop_normal_repair(
    stored: np.ndarray,
    face_of_loop: np.ndarray,
    face_normals: np.ndarray,
    face_areas: np.ndarray,
) -> Tuple[np.ndarray, int]:
    """Replace loop normals that came back zero with their face normal.

    Blender before 4.1 stores a custom split normal as a short2 offset from the
    loop's own reference normal, so a normal exactly opposite that reference is
    the singularity of the encoding and decodes as a zero vector. On 4.1+ the
    same thing happens when the vertex normal handed in was zero because the
    vertex only touches faces the build dropped. Either way the loop has no
    direction and shades as a hole, which is the "degenerate" look reported on
    Blender 3.4 in issue #8.

    Pure, because no synthetic mesh reproduces the singularity on demand: the
    only honest test is to feed it numbers Blender actually read back.

    Args:
        stored: (L, 3) normals as Blender read them back.
        face_of_loop: (L,) polygon index owning each loop.
        face_normals: (F, 3) polygon normals.
        face_areas: (F,) polygon areas.

    Returns:
        (repaired (L, 3) normals, number of loops changed). Loops on a
        zero-area face are left alone, since that face has no direction to
        lend them.
    """
    repaired = stored.copy()
    if len(repaired) == 0:
        return repaired, 0

    broken = np.linalg.norm(repaired, axis=1) <= 1e-6
    if not broken.any():
        return repaired, 0

    usable = broken & (face_areas[face_of_loop] > 0.0)
    count = int(usable.sum())
    if count:
        repaired[usable] = face_normals[face_of_loop[usable]]
    return repaired, count


def compute_dihedral_angles(
    vertices: np.ndarray,
    faces: np.ndarray,
    face_normals: Optional[np.ndarray] = None
) -> Tuple[np.ndarray, np.ndarray]:
    """Compute dihedral angles for all edges.

    Args:
        vertices: (N, 3) vertex positions
        faces: (M, 3) triangle face indices
        face_normals: (M, 3) precomputed face normals

    Returns:
        edge_keys: (E, 2) array of vertex index pairs for each edge
        angles: (E,) dihedral angles in radians
    """
    if face_normals is None:
        face_normals = compute_face_normals(vertices, faces)

    n_faces = len(faces)
    if n_faces == 0:
        return np.zeros((0, 2), dtype=np.int64), np.zeros(0)

    f = np.asarray(faces)

    # All 3M half-edges as (min, max) pairs + owning face index
    edge_cols = []
    for j in range(3):
        a = f[:, j]
        b = f[:, (j + 1) % 3]
        edge_cols.append(
            np.stack((np.minimum(a, b), np.maximum(a, b)), axis=1)
        )
    half_edges = np.concatenate(edge_cols, axis=0)
    half_edge_faces = np.tile(np.arange(n_faces), 3)

    # Sort by vertex pair: interior edges become adjacent duplicates
    order = np.lexsort((half_edges[:, 1], half_edges[:, 0]))
    he_sorted = half_edges[order]
    hf_sorted = half_edge_faces[order]

    same = np.all(he_sorted[1:] == he_sorted[:-1], axis=1)
    second = np.nonzero(same)[0] + 1
    if len(second) == 0:
        return np.zeros((0, 2), dtype=np.int64), np.zeros(0)
    first = second - 1

    n1 = face_normals[hf_sorted[first]]
    n2 = face_normals[hf_sorted[second]]
    cos_angle = np.clip(np.einsum('ij,ij->i', n1, n2), -1.0, 1.0)
    angles = np.arccos(cos_angle)

    return he_sorted[first], angles


def count_surface_shells(
    n_verts: int,
    edges: np.ndarray,
    max_iters: int = 256,
) -> Tuple[int, bool]:
    """Count disconnected surface shells (connected components of the edge graph).

    QuadWild's cost tracks the number of disconnected shells, not the vertex
    count: on one scanned asset, 97k verts in 20 shells finished in 211s while
    16k verts in 746 shells was still running after 420s. The engine needs this
    number before committing to a solve that cannot be interrupted.

    Vertices that belong to no edge are not part of any surface and are not
    counted, matching the face components bmesh reports for the same mesh.

    Args:
        n_verts: vertex count of the mesh
        edges: (E, 2) vertex index pairs
        max_iters: hooking rounds before giving up on full convergence. Long
            thin shells need many rounds: a 535k-vert scan still had 843
            shells at 32 rounds and only reached 797 at 100.

    Returns:
        (shell count, whether union-find converged within the budget).
        A False flag means the count is a lower bound.
    """
    if n_verts == 0 or len(edges) == 0:
        return 0, True

    edges = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    a = edges[:, 0]
    b = edges[:, 1]

    parent = np.arange(n_verts, dtype=np.int64)
    converged = False
    for _ in range(max_iters):
        pa = parent[a]
        pb = parent[b]
        new = parent.copy()
        # Hook each endpoint to the smaller of the two roots. ``minimum.at``
        # keeps the minimum across duplicate indices; plain ``parent[idx] = v``
        # would keep the last write and split components apart.
        np.minimum.at(new, a, pb)
        np.minimum.at(new, b, pa)
        # Pointer jumping halves every remaining chain per round.
        new = new[new]
        if np.array_equal(new, parent):
            converged = True
            break
        parent = new

    used = np.zeros(n_verts, dtype=bool)
    used[a] = True
    used[b] = True
    return int(len(np.unique(parent[used]))), converged


def compute_bounding_box(vertices: np.ndarray) -> Tuple[np.ndarray, float]:
    """Compute bounding box and diagonal length.

    Returns:
        center: (3,) bounding box center
        diagonal: bounding box diagonal length
    """
    bbox_min = vertices.min(axis=0)
    bbox_max = vertices.max(axis=0)
    center = 0.5 * (bbox_min + bbox_max)
    diagonal = np.linalg.norm(bbox_max - bbox_min)
    return center, diagonal


def angle_between_vectors(v1: np.ndarray, v2: np.ndarray) -> float:
    """Compute angle between two vectors in radians."""
    n1 = np.linalg.norm(v1)
    n2 = np.linalg.norm(v2)
    if n1 < 1e-12 or n2 < 1e-12:
        return 0.0
    cos_angle = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
    return np.arccos(cos_angle)
