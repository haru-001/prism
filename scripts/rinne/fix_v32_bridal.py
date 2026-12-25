import sys, os, json
sys.path.insert(0,os.path.expanduser("~/workspace/prism-project/prism/scripts/rinne"))
import cv2, numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
import rebuild_headsize as rh
def smooth(x):
    x=np.clip(x,0,1); return x*x*(3-2*x)

def fix_bridal(im):
    fb=rh.face_box(im)
    a=np.asarray(im).astype(np.float32)
    rgb,al=a[...,:3],a[...,3]/255.0
    H,W=al.shape
    lum,sat=rgb.mean(-1),rgb.max(-1)-rgb.min(-1)
    tex=cv2.GaussianBlur(np.clip(np.abs(lum-cv2.GaussianBlur(lum,(0,0),3))/12,0,1),(0,0),4)
    cx=fb[0]+fb[2]/2 if fb else W/2; fw=fb[2] if fb else 70
    yy,xx=np.mgrid[0:H,0:W]; dx=np.abs(xx-cx)
    face_protect=np.zeros((H,W),bool)
    if fb:
        x0,x1=int(fb[0]-0.15*fw),int(fb[0]+fb[2]+0.15*fw)
        y0,y1=int(fb[1]-0.22*fb[3]),int(fb[1]+fb[3]+0.18*fb[3])
        face_protect[max(0,y0):y1,max(0,x0):x1]=True
    # 1) deveil: pale low-tex beside head/shoulders, stronger
    veil=np.clip((lum-125)/70,0,1)*np.clip(1-sat/55,0,1)
    k1=veil*smooth((dx-fw*0.62)/(fw*0.3))*smooth((0.34*H-yy)/(0.05*H))*(1-0.75*tex)
    k2=veil*smooth((dx-fw*0.9)/(fw*0.4))*smooth((0.62*H-yy)/(0.08*H))*smooth((0.92-al)/0.3)*(1-0.65*tex)
    k3=veil*smooth((dx-fw*1.7)/(fw*0.6))*smooth((0.6-al)/0.2)*smooth((0.75*H-yy)/(0.08*H))
    k1b=veil*smooth((dx-fw*0.58)/(fw*0.16))*smooth((0.27*H-yy)/(0.04*H))
    kill=np.maximum(np.maximum(k1,k2),np.maximum(k3,k1b))
    kill=np.where(face_protect,0,kill)
    al=al*(1-np.clip(kill,0,1))
    al=np.where((kill>0.45)&(al<0.55),0,al)
    alb=cv2.GaussianBlur(al,(0,0),1.2)
    al=np.where(kill>0.05,np.minimum(al,alb*1.12),al)
    depth0=ndimage.distance_transform_edt(al>0.08)
    scrap=(veil>0.32)&(depth0<4.5)&(yy<0.36*H)&(dx>fw*0.62)&(~face_protect)
    al=np.where(scrap,al*0.08,al)
    # 2) interior opaque: filled silhouette interior, not pure-white bg, below head zone or near body axis
    mask=al>0.08
    filled=ndimage.binary_fill_holes(mask)
    depth=ndimage.distance_transform_edt(filled)
    notbg=(lum<246)|(tex>0.25)|(sat>14)
    body_zone=(yy>0.16*H)|(dx<fw*0.85)
    interior=filled&(depth>5)&notbg&body_zone&(al>0.04)
    interior|=filled&(depth>4)&(yy>0.20*H)&(yy<0.66*H)&(dx<fw*1.6)
    # bouquet / raised flowers: small blobs upper area with texture
    interior|=mask&(depth>2.5)&(tex>0.3)&(yy<0.3*H)&(dx>fw*1.2)
    al=np.where(interior,np.maximum(al,0.97),al)
    # train/bodice semi pale -> boost alpha smoothly by depth
    pale=np.clip(1-sat/42,0,1)*np.clip((lum-90)/70,0,1)
    boost=smooth((depth-4)/9)*pale*smooth((yy-0.15*H)/(0.05*H))*(al>0.05)
    al=np.maximum(al, np.minimum(0.97, al+boost*0.55))
    # sparkly veil bits beside torso/arm
    spark=(veil>0.35)&(sat<38)&(depth0<5.5)&(yy>0.24*H)&(yy<0.45*H)&(dx>fw*0.95)&(dx<fw*1.45)
    al=np.where(spark,al*0.1,al)
    neckblob=(lum>212)&(sat<28)&(yy>0.125*H)&(yy<0.22*H)&(dx>fw*0.40)&(dx<fw*1.25)&(~face_protect)
    al=np.where(neckblob,al*0.05,al)

    # 3) whiten grey dress (low sat, mid lum) preserving texture
    zone=smooth((yy-0.15*H)/(0.05*H))
    m=zone*np.clip(1-sat/40,0,1)*np.clip((lum-75)/55,0,1)*np.clip((244-lum)/85,0,1)*(al>0.3)*(~face_protect)
    lift=(255-(255-lum)*0.48)/np.maximum(lum,1)
    rgb2=np.clip(rgb*lift[...,None],0,255)
    mm=(m*0.92)[...,None]
    rgb=rgb*(1-mm)+rgb2*mm
    lum,sat=rgb.mean(-1),rgb.max(-1)-rgb.min(-1)
    # 4) dark spot in dress zone -> local dress tone
    dark=(lum<120)&(sat<70)&(yy>0.17*H)&(yy<0.62*H)&(dx<fw*2.3)&(al>0.5)
    lab,n=ndimage.label(dark)
    keep=np.zeros_like(dark)
    pale_dress=(lum>185)&(sat<45)&(al>0.7)
    for i in range(1,n+1):
        comp=lab==i; sz=comp.sum()
        if 25<sz<900:
            ring=ndimage.binary_dilation(comp,iterations=4)&~comp
            if ring.sum() and pale_dress[ring].mean()>0.45:
                keep|=comp
    dark=keep
    if dark.sum()>15:
        dress=(lum>190)&(sat<40)&(yy>0.17*H)&(yy<0.62*H)&(al>0.8)
        tone=np.median(rgb[dress],axis=0) if dress.sum() else np.array([235,232,228.])
        dm=cv2.GaussianBlur(dark.astype(np.float32),(0,0),2)[...,None]
        rgb=rgb*(1-dm)+tone[None,None,:]*dm
    # 5) shoulder smudge -> skin tone
    skin=(sat>26)&(rgb[...,0]>rgb[...,2]+16)&(lum>115)&(lum<238)&(al>0.9)
    skin[:int(0.08*H),:]=False; skin[int(0.45*H):,:]=False
    if skin.sum()>200:
        tone=np.median(rgb[skin],axis=0)
        zone2=smooth((yy-0.12*H)/(0.04*H))*smooth((0.44*H-yy)/(0.06*H))
        smudge=zone2*(~face_protect)*np.clip(1-sat/58,0,1)*np.clip((lum-112)/55,0,1)*(al>0.5)*smooth((dx-fw*0.78)/(fw*0.28))*(1-0.85*tex)
        target=np.clip(tone[None,None,:]*(lum[...,None]/200.0),0,255)
        m2=(smudge*0.9)[...,None]
        rgb=rgb*(1-m2)+target*m2
    # raised bouquet (upper, far from axis, green/dark baked-in): lift + desaturate toward cream
    lum,sat=rgb.mean(-1),rgb.max(-1)-rgb.min(-1)
    bq=(yy<0.22*H)&(dx>fw*1.6)&(al>0.25)
    if bq.sum()>300:
        lift=np.clip(215/np.maximum(lum,20),1,3.2)
        rgb_b=np.clip(rgb*lift[...,None],0,255)
        grey=rgb_b.mean(-1,keepdims=True)
        rgb_b=np.clip(grey+(rgb_b-grey)*0.45,0,255)
        bm=cv2.GaussianBlur(bq.astype(np.float32),(0,0),1.5)[...,None]
        rgb=rgb*(1-bm)+rgb_b*bm
        al=np.where(bq,np.maximum(al,0.92),al)
    # train edge fade at canvas sides (lower half)
    edge=np.minimum(np.arange(W),np.arange(W)[::-1])/38.0
    fade=np.clip(edge,0,1)**1.3
    lower=smooth((yy/H-0.52)/0.14)
    al=al*(1-lower*(1-fade[None,:])*0.92)
    return Image.fromarray(np.clip(np.dstack([rgb,al*255]),0,255).astype(np.uint8),"RGBA")

if __name__=="__main__":
    assets=json.load(open(os.path.expanduser("~/workspace/prism-project/prism/lib/rinne-assets.json")))
    moods=["welcome","guide","thinking","success","error","imaging","waiting"]
    for bg,name in [((24,24,32),"dark"),((238,238,242),"light")]:
        sheet=Image.new("RGB",(360*4,900),bg); d=ImageDraw.Draw(sheet)
        for i,mood in enumerate(moods):
            e=assets["outfits"]["bridal"][mood]
            old=Image.open(os.path.expanduser(f"~/workspace/prism-project/prism/public/img/rinne/bridal/{mood}-2x.{e['f'][1]}.webp")).convert("RGBA")
            new=fix_bridal(old); new.save(f"/tmp/v32/bridal-fix-{mood}.png")
            x,y=(i%4)*360,(i//4)*450
            t=new.copy(); t.thumbnail((350,425)); sheet.paste(t,(x+5,y+24),t)
            d.text((x+6,y+4),mood,fill=(255,0,0))
        sheet.save(f"/tmp/v32/bridal-fix-{name}.jpg",quality=88)
    print("ok")
