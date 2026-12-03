# -*- coding: utf-8 -*-
"""sliver 清理验收：AutoRemesher 与 QuadWild 走完整插件管线。"""
import os,sys,json,time
_HERE=os.path.dirname(os.path.abspath(__file__)); _ROOT=os.path.dirname(_HERE)
for p in (_HERE,os.path.dirname(_ROOT)):
  if p not in sys.path: sys.path.insert(0,p)
try:
  import scipy
except ImportError:
  sys.path.append(r"C:\Program Files (x86)\Python\lib\site-packages")
import bpy,bmesh,numpy as np
from mathutils import Vector
def count_slivers(md, aspect_threshold=4.0, area_threshold=0.01):
  """Audit metric: triangles whose aspect ratio and area mark them as slivers."""
  tris=[tuple(int(i) for i in f) for f in getattr(md,'_tri_faces',[]) or []]
  if not tris:
    tris=[tuple(int(i) for i in f) for f in md.faces if len(f)==3]
  co=np.asarray(md.vertices); n=0
  for face in tris:
    p=co[list(face)]
    L=sorted(float(np.linalg.norm(p[(i+1)%3]-p[i])) for i in range(3))
    if L[2]/max(L[0],1e-9)>aspect_threshold:
      if float(np.linalg.norm(np.cross(p[1]-p[0],p[2]-p[0])))*0.5<area_threshold: n+=1
  return n

OUT=os.path.join(_ROOT,"deliverables","suzanne_wire"); os.makedirs(OUT,exist_ok=True)
ENGINES=("autoremesher","quadwild")

def audit(me):
  bm=bmesh.new(); bm.from_mesh(me)
  boundary=sum(1 for e in bm.edges if len(e.link_faces)==1)
  nonman=sum(1 for e in bm.edges if len(e.link_faces)>2)
  bm.free()
  co=np.array([[v.co.x,v.co.y,v.co.z] for v in me.vertices])
  mir=co.copy(); mir[:,0]*=-1
  best=np.full(len(co),1e9)
  for i in range(0,len(co),64):
    d=np.linalg.norm(co[i:i+64,None,:]-mir[None,:,:],axis=2); best[i:i+64]=d.min(1)
  diag=float(np.linalg.norm(co.max(0)-co.min(0)))
  return dict(verts=len(me.vertices),faces=len(me.polygons),boundary=boundary,
    nonman=nonman,sym1=round(float((best<diag*0.01).mean()),4),
    slivers=count_slivers(blender_to_mesh_data_from(me)))

def blender_to_mesh_data_from(me):
  from Blender_AutoTopology.utils.mesh_io import MeshData
  md=MeshData(); md.vertices=np.array([[v.co.x,v.co.y,v.co.z] for v in me.vertices])
  tris=[]; quads=[]
  for p in me.polygons:
    idx=tuple(p.vertices)
    (quads if len(idx)==4 else tris).append(idx)
  md.faces=np.array(quads+tris,dtype=object)
  md._quad_faces=quads; md._tri_faces=tris
  return md

def render_wire(obj,eng):
  sc=bpy.context.scene
  for o in bpy.data.objects: o.hide_render=(o.name!=obj.name)
  sc.render.engine='BLENDER_WORKBENCH'; sc.render.resolution_x=900; sc.render.resolution_y=700
  sc.render.resolution_percentage=100
  sc.display.shading.type='SOLID'; sc.display.shading.light='FLAT'
  sc.display.shading.color_type='SINGLE'; sc.display.shading.single_color=(0.95,0.95,0.95)
  sc.world.color=(0.10,0.11,0.13)
  wf=obj.modifiers.new('audit_wire','WIREFRAME'); wf.thickness=0.006; wf.use_replace=True; wf.use_even_offset=False
  cam_d=bpy.data.cameras.new('wc'); cam=bpy.data.objects.new('wc',cam_d)
  bpy.context.collection.objects.link(cam); sc.camera=cam
  cam.data.type='ORTHO'; cam.data.ortho_scale=2.6
  cam.location=(0,-5,0); cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler()
  p=os.path.join(OUT,'clean_%s_front.png'%eng)
  sc.render.filepath=p; bpy.ops.render.render(write_still=True)
  obj.modifiers.remove(wf); bpy.data.objects.remove(cam,do_unlink=True)
  return p

def run():
  import importlib
  mod=importlib.import_module('Blender_AutoTopology'); mod.register()
  import Blender_AutoTopology.ui.operators as ops
  results=[]
  for eng in ENGINES:
    props=bpy.context.scene.auto_topo
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob,do_unlink=True)
    bpy.ops.mesh.primitive_monkey_add(size=1.0,location=(0,0,0))
    props.engine=eng; props.mirror_axis='X'; props.target_face_count=1000
    bpy.ops.autotopo.retopologize()
    t0=time.time()
    while time.time()-t0<240 and props.is_processing:
      if ops._poll_timer() is None: break
      time.sleep(0.2)
    outs=[o for o in bpy.data.objects if o.name.endswith('_retopo')]
    res=dict(engine=eng,finished=not props.is_processing,status=props.status_message)
    if outs and not props.is_processing:
      res['audit']=audit(outs[-1].data)
      res['wireframe']=render_wire(outs[-1],eng)
    else:
      res['audit']=None
    results.append(res)
    print('SLIVER_AUDIT '+json.dumps(res),flush=True)
  mod.unregister()
  with open(os.path.join(OUT,'clean_audit.json'),'w',encoding='utf-8') as fh:
    json.dump(results,fh,ensure_ascii=False,indent=2)
  ok=sum(1 for r in results if r.get('audit') and r['audit']['slivers']<20)
  print('SLIVER_DONE '+json.dumps(dict(engines=len(results),clean_ok=ok)),flush=True)

if __name__=='__main__': run()