# -*- coding: utf-8 -*-
import os,sys,json,time,importlib
_HERE=os.path.dirname(os.path.abspath(__file__)); _ROOT=os.path.dirname(_HERE)
for p in (_HERE,os.path.dirname(_ROOT)):
  if p not in sys.path: sys.path.insert(0,p)
try:
  import scipy
except ImportError:
  sys.path.append(r"C:\Program Files (x86)\Python\lib\site-packages")
import bpy

def arity(me):
  from collections import Counter
  c=Counter(len(p.vertices) for p in me.polygons)
  return dict(sorted(c.items()))

def run():
  mod=importlib.import_module("Blender_AutoTopology"); mod.register()
  import Blender_AutoTopology.ui.operators as ops
  for eng in ("autoremesher","quadwild","quadriflow"):
    props=bpy.context.scene.auto_topo
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob,do_unlink=True)
    bpy.ops.mesh.primitive_monkey_add(size=1.0,location=(0,0,0))
    props.engine=eng; props.mirror_axis="X"; props.target_face_count=1000
    bpy.ops.autotopo.retopologize()
    t0=time.time()
    while time.time()-t0<300 and props.is_processing:
      if ops._poll_timer() is None: break
      time.sleep(0.2)
    outs=[o for o in bpy.data.objects if o.name.endswith("_retopo")]
    if outs and not props.is_processing:
      a=arity(outs[-1].data); v=len(outs[-1].data.vertices); f=len(outs[-1].data.polygons)
      print("ARITY "+json.dumps(dict(engine=eng,verts=v,faces=f,ratio=round(f/max(v,1),3),arity=a)),flush=True)
    else:
      print("ARITY "+json.dumps(dict(engine=eng,status=props.status_message)),flush=True)
  mod.unregister()

if __name__=="__main__": run()