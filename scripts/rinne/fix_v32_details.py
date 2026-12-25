import sys,os
sys.path.insert(0,"/tmp/v32")
import cv2, numpy as np
from PIL import Image, ImageDraw
from fix_others import load, fix_gown
from fix_manual import shirt_wb, kill_box

def fill_poly(im, polys, color):
    a=np.asarray(im).astype(np.float32); rgb,al=a[...,:3],a[...,3]
    H,W=al.shape; mask=np.zeros((H,W),np.uint8)
    for p in polys: cv2.fillPoly(mask,[np.array(p,np.int32)],1)
    lum=rgb.mean(-1)
    from scipy import ndimage as _ndi
    m=(mask>0)&((al<175)|(lum<150))
    m=_ndi.binary_dilation(m,iterations=2)&((al<205)|(lum<165))
    mf=cv2.GaussianBlur(m.astype(np.float32),(0,0),1.3)
    # shade gradient: darker toward bottom of polygon
    yy=np.mgrid[0:H,0:W][0]
    shade=np.clip(1.02-(yy-120)/900,0.86,1.02)[...,None]
    target=np.clip(np.array(color)[None,None,:]*shade,0,255)
    rgb=rgb*(1-mf[...,None])+target*mf[...,None]
    al=np.maximum(al, mf*255)
    return Image.fromarray(np.clip(np.dstack([rgb,al]),0,255).astype(np.uint8),"RGBA"), int(m.sum())

results={}
SUIT_POLY={"error":[[(126,114),(160,126),(152,172),(134,148)]],
"imaging":[[(180,124),(206,138),(198,174),(186,150)]],
"welcome":[[(154,132),(186,142),(178,172),(162,152)]],
"waiting":[[(118,122),(146,132),(140,156),(126,140)]]}
for m in ["welcome","guide","thinking","success","error","imaging","waiting"]:
    im=load("suit",m)
    if m in SUIT_POLY:
        im,n=fill_poly(im,SUIT_POLY[m],(232,228,222)); print("suit",m,n)
    results[("suit",m)]=shirt_wb(im)
im,n=fill_poly(load("summer","guide"),[[(198,140),(212,150),(196,208),(184,200)]],(240,234,228)); results[("summer","guide")]=im; print("summer guide",n)
im,n=fill_poly(load("summer","imaging"),[[(174,162),(194,168),(184,220),(170,210)]],(240,234,228)); results[("summer","imaging")]=im; print("summer imaging",n)
im,n=fill_poly(load("sport","thinking"),[[(133,136),(149,140),(143,194),(129,188)],[(60,192),(73,198),(70,238),(58,230)]],(246,246,246)); results[("sport","thinking")]=im; print("sport thinking",n)
im,n=kill_box(load("trench","welcome"),[(136,174,468,712)],lum_max=128); results[("trench","welcome")]=im; print("trench welcome",n)
for m in ["welcome","guide","thinking","success","error","imaging","waiting"]:
    results[("gown",m)]=fix_gown(load("gown",m),strong=(m=="error"))
for k,im in results.items(): im.save(f"/tmp/v32/fix-{k[0]}-{k[1]}.png")
sheet=Image.new("RGB",(420*4,460*2),(24,24,32)); d=ImageDraw.Draw(sheet)
targets=[("suit","error"),("suit","imaging"),("suit","welcome"),("suit","waiting"),("summer","guide"),("summer","imaging"),("sport","thinking"),("trench","welcome")]
for i,(o,m) in enumerate(targets):
    im=results[(o,m)]; crop=im.crop((0,0,im.width,420 if o!="trench" else 860))
    c=crop.copy(); c.thumbnail((410,430)); x0,y0=(i%4)*420,(i//4)*460
    sheet.paste(c,(x0+5,y0+24),c); d.text((x0+6,y0+4),f"{o} {m}",fill=(255,255,0))
sheet.save("/tmp/v32/fix-holes.jpg",quality=90)
print("ok")
