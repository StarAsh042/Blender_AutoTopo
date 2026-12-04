import bpy, bmesh
bm = bmesh.new()
bmesh.ops.create_icosphere(bm, subdivisions=1, radius=1.0)
bmesh.ops.bisect_plane(bm, geom=list(bm.verts)+list(bm.edges)+list(bm.faces), dist=1e-6, plane_co=(0,0,0), plane_no=(1,0,0), clear_inner=True, clear_outer=False)
h = (len(bm.verts), len(bm.faces))
bmesh.ops.symmetrize(bm, input=list(bm.verts)+list(bm.edges)+list(bm.faces), direction='X', dist=1e-6)
# verify strict symmetry: every vertex has a mirrored counterpart
pts = [(round(v.co.x,4),round(v.co.y,4),round(v.co.z,4)) for v in bm.verts]
ptset = set(pts)
sym = all((-x,y,z) in ptset for x,y,z in pts)
assert sym, 'not symmetric'
assert len(bm.faces) == 2*h[1], 'faces not doubled'
assert all(len(f.verts)>=3 for f in bm.faces), 'degenerate face'
print('SYM_OK', h, (len(bm.verts),len(bm.faces)))
bm.free()