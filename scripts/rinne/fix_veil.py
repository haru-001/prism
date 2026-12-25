#!/usr/bin/env python3
"""v2_13: 去掉婚纱头纱(深色底呈灰色不规则块/雾状絮边),保留婚纱捧花。
在 v2_12 立绘上做 alpha 手术: 头部两侧亮低饱和低纹理像素(头纱)压 alpha,
躯干/捧花(高纹理)/裙摆不动。几何不变,身高脸高 hs 保持 v2_12 对齐值。
用法: PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_veil.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
import numpy as np
from PIL import Image
import rebuild_headsize as rh

ROOT = rh.ROOT
MOODS = rh.MOODS


def smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def deveil(im, bx):
    a = np.asarray(im).astype(np.float32)
    rgb, al = a[..., :3], a[..., 3] / 255
    H, W = al.shape
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    veil = np.clip((lum - 140) / 70, 0, 1) * np.clip(1 - sat / 50, 0, 1)
    tex = cv2.GaussianBlur(
        np.clip(np.abs(lum - cv2.GaussianBlur(lum, (0, 0), 3)) / 12, 0, 1), (0, 0), 4)
    cx = bx * W
    yy, xx = np.mgrid[0:H, 0:W]
    dx = np.abs(xx - cx)
    k1 = veil * smooth((dx - 40) / 18) * smooth((0.34 * H - yy) / (0.05 * H)) * (1 - 0.85 * tex)
    k2 = veil * smooth((dx - 42) / 25) * smooth((0.58 * H - yy) / (0.10 * H)) * smooth((1.0 - al) / 0.30)
    k3 = veil * smooth((dx - 120) / 30) * smooth((0.5 - al) / 0.2)
    kill = np.maximum(np.maximum(k1, k2), k3)
    al2 = al * (1 - np.clip(kill, 0, 1))
    al2 = np.where((kill > 0.55) & (al2 < 0.45), 0, al2)
    alb = cv2.GaussianBlur(al2, (0, 0), 1.2)
    al2 = np.where(kill > 0.05, np.minimum(al2, alb * 1.15), al2)
    return Image.fromarray(np.clip(np.dstack([rgb, al2 * 255]), 0, 255).astype(np.uint8), "RGBA")


def main():
    assets_path = os.path.join(ROOT, "lib/rinne-assets.json")
    assets = json.load(open(assets_path))
    old = json.loads(json.dumps(assets["outfits"]["bridal"]))
    stills = {}
    for mood in MOODS:
        e = old[mood]
        im = Image.open(os.path.join(
            ROOT, "public/img/rinne/bridal", f"{mood}-2x.{e['f'][1]}.webp")).convert("RGBA")
        stills[mood] = deveil(im, e["bx"])
    rh.build_outfit("bridal", stills, assets)
    # 几何未变: 恢复 v2_12 的 hs/face/hx/hy/bx/ar/bw, 只更新文件哈希
    for mood in MOODS:
        for k in ("hs", "face", "hx", "hy", "bx", "ar", "bw", "bc"):
            if k in old[mood]:
                assets["outfits"]["bridal"][mood][k] = old[mood][k]
    for page in assets["outfits"]["bridal"]["pages"]:
        assets["outfits"]["bridal"]["pages"][page]["ar"] = old["pages"][page]["ar"]
    json.dump(assets, open(assets_path, "w"), ensure_ascii=False, separators=(",", ":"))
    open(assets_path, "a").write("\n")
    tiles = []
    for mood in MOODS:
        t = stills[mood].copy()
        t.thumbnail((360, 520))
        bg = Image.new("RGBA", (380, 540), (22, 22, 30, 255))
        bg.alpha_composite(t, ((380 - t.width) // 2, 540 - t.height))
        tiles.append(bg)
    sheet = Image.new("RGBA", (380 * 4, 540 * 2), (22, 22, 30, 255))
    for i, t in enumerate(tiles):
        sheet.alpha_composite(t, ((i % 4) * 380, (i // 4) * 540))
    out = os.path.expanduser("~/workspace/prism-project/redesign/bridal-dark-v213.jpg")
    sheet.convert("RGB").save(out, quality=90)
    print("bridal sheet:", out)


if __name__ == "__main__":
    main()
