# -*- coding: utf-8 -*-
"""按引擎原仓库设计分流镜像后，猴头走完整插件管线的验收。

  blender -b --factory-startup --python-exit-code 1 --python test/verify_half_pipeline.py
"""
import os, sys, json, time, traceback
_HERE=os.path.dirname(os.path.abspath(__file__))
_ROOT=os.path.dirname(_HERE)
_PARENT=os.path.dirname(_ROOT)
for _p in (_HERE,_PARENT):
  if _p not in sys.path: sys.path.insert(0,_p)
try:
  import scipy
except ImportError:
  sys.path.append(r"C:\Program Files (x86)\Python\lib\site-packages")
import bpy, bmesh, numpy as np
from mathutils import Vector

OUT=os.path.join(_ROOT,"deliverables","suzanne_wire")
os.makedirs(OUT,exist_ok=True)
ENGINES=("autoremesher","quadriflow","quadwild")
DEADLINE=240.0

def _mirror_strategy(eng):
  """Mirror input strategy declared per engine (all full today, see operators)."""
  import Blender_AutoTopology.ui.operators as ops
  return 'half' if getattr(ops, '_mirror_engine_half', False) else 'full'
def audit(me):
  bm=bmesh.new(); bm.from_mesh(me)
  boundary=sum(1 for e in bm.edges if len(e.link_faces)==1)
  nonman=sum(1 for e in bm.edges if len(e.link_faces)>2)
  loose_v=sum(1 for v in bm.verts if not v.link_edges)
  loose_e=sum(1 for e in bm.edges if not e.link_faces)
  degen=sum(1 for f in bm.faces if f.calc_area()<=1e-10)
  bm.free()
  co=np.array([[v.co.x,v.co.y,v.co.z] for v in me.vertices])
  mir=co.copy(); mir[:,0]*=-1
  best=np.full(len(co),1e9)
  for i in range(0,len(co),64):
    d=np.linalg.norm(co[i:i+64,None,:]-mir[None,:,:],axis=2)
    best[i:i+64]=d.min(1)
  diag=float(np.linalg.norm(co.max(0)-co.min(0)))
  return dict(verts=len(me.vertices),faces=len(me.polygons),
    boundary_edges=boundary,nonmanifold_edges=nonman,
    loose_verts=loose_v,loose_edges=loose_e,degenerate_faces=degen,
    sym_mean_d=round(float(best.mean()),5),
    sym1=round(float((best<diag*0.01).mean()),4),
    sym2=round(float((best<diag*0.02).mean()),4))

def render_wire(obj,eng):
  sc=bpy.context.scene
  for ob in bpy.data.objects: ob.hide_render=(ob.name!=obj.name)
  sc.render.engine='BLENDER_WORKBENCH'
  sc.render.resolution_x=900; sc.render.resolution_y=700
  sc.render.resolution_percentage=100
  sc.display.shading.type='SOLID'; sc.display.shading.light='FLAT'
  sc.display.shading.color_type='SINGLE'; sc.display.shading.single_color=(0.95,0.95,0.95)
  sc.world.color=(0.10,0.11,0.13)
  wf=obj.modifiers.new('audit_wire','WIREFRAME'); wf.thickness=0.006; wf.use_replace=True; wf.use_even_offset=False
  cam_d=bpy.data.cameras.new('wc'); cam=bpy.data.objects.new('wc',cam_d)
  bpy.context.collection.objects.link(cam); sc.camera=cam
  cam.data.type='ORTHO'; cam.data.ortho_scale=2.6
  made=[]
  for name,loc in {'front':(0,-5,0),'side':(5,0,0),'iso':(3.6,-4.8,3.0)}.items():
    cam.location=loc
    cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler()
    p=os.path.join(OUT,'half_%s_%s.png'%(eng,name))
    sc.render.filepath=p; bpy.ops.render.render(write_still=True); made.append(p)
  obj.modifiers.remove(wf); bpy.data.objects.remove(cam,do_unlink=True)
  return made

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
    r=bpy.ops.autotopo.retopologize()
    t0=time.time()
    while time.time()-t0<DEADLINE and props.is_processing:
      if ops._poll_timer() is None: break
      time.sleep(0.2)
    res=dict(engine=eng,finished=not props.is_processing,
      elapsed=round(time.time()-t0,2),status=props.status_message,
      strategy=_mirror_strategy(eng))
    outs=[o for o in bpy.data.objects if o.name.endswith('_retopo')]
    if not props.is_processing and outs:
      res['audit']=audit(outs[-1].data)
      res['wireframes']=render_wire(outs[-1],eng)
    else:
      res['audit']=None; res['error']=props.status_message
    results.append(res)
    print('ENGINE_RESULT '+json.dumps(res),flush=True)
  mod.unregister()
  with open(os.path.join(OUT,'half_audit.json'),'w',encoding='utf-8') as fh:
    json.dump(results,fh,ensure_ascii=False,indent=2)
  ok=sum(1 for r in results if r.get('audit') and r['audit']['sym1']>=0.99)
  print('HALF_DONE '+json.dumps(dict(engines=len(results),sym_ok=ok)),flush=True)

if __name__=='__main__':
  run()