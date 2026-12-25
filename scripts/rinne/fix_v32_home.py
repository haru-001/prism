import sys,os
sys.path.insert(0,"/tmp/v32")
import numpy as np, cv2
from PIL import Image, ImageDraw
from fix_others import load
MOODS=["welcome","guide","thinking","success","error","imaging","waiting"]
for m in MOODS:
    a=np.asarray(load("home",m)); al=a[...,3]
    ys,xs=np.where((al>80)&(np.mgrid[0:860,0:a.shape[1]][0]>760))
    print(m,load("home",m).size,"feet x",xs.min(),xs.max(),"y",ys.min(),ys.max())
# transplant: source thinking slippers crop, paste over target feet with alpha, erase target slipper area first
src=load("home","thinking")
# slipper region estimate from printout later; use y795-860 full width crop of src, align by feet centroid
def feet_centroid(im):
    a=np.asarray(im); al=a[...,3]
    ys,xs=np.where((al>80)&(np.mgrid[0:860,0:a.shape[1]][0]>800))
    return xs.mean(), ys.max()
for m in ["success","imaging","waiting"]:
    tgt=load("home",m).copy()
    a=np.asarray(tgt).astype(np.float32)
    # erase below ankle y>812 where slipper color (beige, not skin): simply alpha*=0 for y>815 & x near feet
    cx,_=feet_centroid(tgt); scx,_=feet_centroid(src)
    yy,xx=np.mgrid[0:860,0:a.shape[1]]
    erase=(yy>812)&(np.abs(xx-cx)<85)
    a[...,3]=np.where(erase,0,a[...,3])
    tgt=Image.fromarray(a.astype(np.uint8),"RGBA")
    slip=src.crop((int(scx-85),795,int(scx+85),860))
    tgt.alpha_composite(slip,(int(cx-85),795))
    tgt.save(f"/tmp/v32/fix-home-{m}.png")
    print(m,"cx",round(cx),"scx",round(scx))
sheet=Image.new("RGB",(300*7,500),(24,24,32)); d=ImageDraw.Draw(sheet)
for i,m in enumerate(MOODS):
    p=f"/tmp/v32/fix-home-{m}.png"
    im=Image.open(p) if os.path.exists(p) else load("home",m)
    t=im.copy(); t.thumbnail((290,465)); sheet.paste(t,(i*300+5,24),t); d.text((i*300+6,4),m,fill=(255,255,0))
sheet.save("/tmp/v32/fix-home.jpg",quality=88)
print("ok")
