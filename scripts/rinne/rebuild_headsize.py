#!/usr/bin/env python3
"""头大小统一 + 强力去白边重建（v2_7）。

- 九套：redesign/final 白底图用 isnet-general-use 重新抠像（旧 u2net_human_seg
  头发两侧留整块白底），再做灰白残留压 alpha + 内缩 + 边缘颜色去污染。
- Lapis：现有透明立绘做同样的去边处理。
- 每张立绘用 YuNet 量脸高，算 hs = 目标脸高 / 实测脸高（860 画布目标 86px），
  写进 rinne-assets.json，前端显示层按 hs 缩放，十套头大小一致。
- 缩略图/页首像/头像按脸高目标重出（缩略图脸 32/320、页首 68/360、头像 46/128）。
  Lapis 缩略图用全身图（半身图按头大小缩放会留大片空白）。

用法: U2NET_HOME=~/workspace/prism-project/u2net \
      PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/rebuild_headsize.py
YuNet 模型在 ~/workspace/prism-project/tmp/yunet.onnx。
"""
import hashlib, json, os, sys, tempfile
import cv2
import numpy as np
from PIL import Image
from scipy import ndimage
from pillow_heif import register_heif_opener
register_heif_opener()

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.expanduser("~/workspace/prism-project/redesign/final")
LAPIS_THUMB_SRC = os.path.expanduser(
    "~/workspace/imagine_media/media-generation-lapis-fullbody-thumb-0-184b243e-d3a3-4dd8-8678-4393a5793cbd.webp")
OUTFITS = ["suit", "gown", "summer", "home", "trench", "qipao", "bridal", "sport", "winter", "lapis"]
LAPIS_SRC = os.path.expanduser("~/workspace/prism-project/redesign/lapis-uniform")
MOODS = ["welcome", "guide", "thinking", "success", "error", "imaging", "waiting"]
PAGES = {"gallery": "imaging", "channels": "guide", "usage": "thinking",
         "tokens": "success", "logs": "waiting", "settings": "welcome"}
TARGET_FACE = 86.0   # 860 高画布上目标脸高
HS_CLAMP = (0.84, 1.17)  # 放宽：gown/qipao success 脸只有 74px 左右，钳在 1.10 时头明显偏小

_det = cv2.FaceDetectorYN_create(
    os.path.expanduser("~/workspace/prism-project/tmp/yunet.onnx"), "", (640, 640), 0.5, 0.3, 5000)


def face_box(im):
    """RGBA 图上量脸框 (x,y,w,h)，量不到返回 None。"""
    bg = Image.new("RGBA", im.size, (128, 128, 128, 255))
    bg.alpha_composite(im)
    _det.setInputSize(im.size)
    _, f = _det.detect(cv2.cvtColor(np.asarray(bg.convert("RGB")), cv2.COLOR_RGB2BGR))
    if f is None or len(f) == 0:
        return None
    r = max(f, key=lambda r: r[3])
    return tuple(float(v) for v in r[:4])


def clean(rgba, erode=4, choke=20):
    """强力去白边：低饱和灰白半透明像素（白底残留）压 alpha、内缩、
    半透明边缘颜色换成最近的内部颜色（去色溢出）。"""
    a = rgba.astype(np.float32)
    rgb, al = a[..., :3], a[..., 3].copy()
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    gray = np.clip((lum - 75) / 80, 0, 1) * np.clip(1 - sat / 35, 0, 1)
    al = np.where(al < 250, al * (1 - 0.92 * gray), al)
    if erode:
        al = cv2.erode(al, np.ones((3, 3), np.uint8), iterations=erode)
    al = np.where(al > 0, np.clip((al - choke) * 255 / (255 - choke), 0, 255), 0)
    deep = ndimage.binary_erosion(al >= 200, iterations=6)
    if deep.sum():
        _, idx = ndimage.distance_transform_edt(~deep, return_indices=True)
        inner = rgb[idx[0], idx[1]]
        band = (al > 0) & (ndimage.distance_transform_edt(al > 0) <= 8)
        pale = band & (sat < 60) & (lum > inner.mean(-1) + 25)
        rgb = np.where(pale[..., None], inner * 0.92 + rgb * 0.08, rgb)
        semi = (al > 0) & (al < 200)
        rgb = np.where(semi[..., None], inner, rgb)
    return np.clip(np.dstack([rgb, al]) + 0.5, 0, 255).astype(np.uint8)


_SESSION = None


def cutout(path):
    global _SESSION
    from rembg import new_session, remove
    if _SESSION is None:
        _SESSION = new_session("isnet-general-use")
    im = Image.open(path).convert("RGB")
    out = remove(im, session=_SESSION)
    arr = clean(np.asarray(out), erode=4)
    alpha = arr[:, :, 3]
    ys, xs = np.where(alpha > 8)
    pad = round(0.008 * im.height)
    x0, x1 = max(0, xs.min() - pad), min(im.width, xs.max() + pad)
    y0, y1 = max(0, ys.min() - pad), min(im.height, ys.max() + pad)
    return Image.fromarray(arr[y0:y1, x0:x1], "RGBA")


def save_hashed(im, stem, fmt, quality):
    d = os.path.dirname(stem)
    for old in os.listdir(d):
        if old.startswith(os.path.basename(stem) + ".") and old.endswith("." + fmt):
            os.remove(os.path.join(d, old))
    fd, tmp = tempfile.mkstemp(suffix="." + fmt, dir=d)
    os.close(fd)
    im.save(tmp, "WEBP" if fmt == "webp" else "AVIF", quality=quality,
            **({"method": 6} if fmt == "webp" else {}))
    digest = hashlib.sha256(open(tmp, "rb").read()).hexdigest()[:8]
    os.replace(tmp, f"{stem}.{digest}.{fmt}")
    return digest


def resized_h(im, height):
    return im.resize((round(im.width * height / im.height), height), Image.LANCZOS)


def avatar_crop(still, fb):
    """按脸高裁头像：脸高占边长 46/128，十套头像脸一样大。
    裁切框超出画布时（窄画布 / Lapis 大脸）补透明边凑成正方形，
    不能把框压扁再 resize 成正方形——那会把脸横向拉伸。"""
    x, y, w, h = fb
    side = round(h / (46 / 128))
    cx, cy = x + w / 2, y + h * 0.42
    left, top = round(cx - side / 2), round(cy - side / 2)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    # 只贴和画布相交的那部分，其余留透明
    sx0, sy0 = max(0, left), max(0, top)
    sx1, sy1 = min(still.width, left + side), min(still.height, top + side)
    if sx1 > sx0 and sy1 > sy0:
        canvas.alpha_composite(still.crop((sx0, sy0, sx1, sy1)), (sx0 - left, sy0 - top))
    return canvas


def thumb_canvas(src, fb, tw, th):
    """缩略图：按脸高缩放（脸 32/320），底部对齐、身体居中，太宽裁宽。"""
    scale = (32 * th / 320) / fb[3]
    im = src.resize((round(src.width * scale), round(src.height * scale)), Image.LANCZOS)
    if im.width > tw:
        cx = round((fb[0] + fb[2] / 2) * scale)
        x0 = min(max(0, cx - tw // 2), im.width - tw)
        im = im.crop((x0, 0, x0 + tw, im.height))
    canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((tw - im.width) // 2, th - im.height))
    return canvas


def page_canvas(src, fb, crop_frac=0.55):
    """页首像：半身裁切后按脸高缩放（脸 68/360），头顶对齐 360 高画布。"""
    crop = src.crop((0, 0, src.width, round(src.height * crop_frac))) if crop_frac else src
    scale = 68 / fb[3]
    im = crop.resize((round(crop.width * scale), round(crop.height * scale)), Image.LANCZOS)
    if im.height > 360:
        im = im.crop((0, 0, im.width, 360))
    canvas = Image.new("RGBA", (im.width, 360), (0, 0, 0, 0))
    canvas.alpha_composite(im, (0, 0))
    return canvas


def build_outfit(outfit, stills, assets):
    """stills: mood -> 860 高 RGBA。重出舞台图/头像/缩略图/页首，写 hs。"""
    out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
    old = assets["outfits"][outfit]
    entry, faces = {}, {}
    for mood in MOODS:
        still = stills[mood]
        fb = face_box(still)
        assert fb, f"{outfit}/{mood} 量不到脸"
        faces[mood] = fb
        hs = float(np.clip(TARGET_FACE / fb[3], *HS_CLAMP))
        ar = still.width / still.height
        bx = (fb[0] + fb[2] / 2) / still.width
        f, av = [""] * 6, [""] * 4
        for i, h in enumerate((430, 860)):
            sfx = "" if i == 0 else "-2x"
            im = resized_h(still, h)
            f[i] = save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
            av[i] = save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
        face = avatar_crop(still, fb)
        for i, size in enumerate((64, 128)):
            f[4 + i] = save_hashed(face.resize((size, size), Image.LANCZOS),
                                   os.path.join(out_dir, f"{mood}-avatar{'' if i == 0 else '-2x'}"),
                                   "webp", 80)
        hxhy = {"welcome": (0.0871, 0.2434), "guide": (0.0622, 0.2253), "thinking": (0.1356, 0.3022),
                "success": (0.0751, 0.2069), "error": (0.0874, 0.2441), "imaging": (0.083, 0.2584),
                "waiting": (0.1053, 0.3221)}[mood] if outfit == "lapis" else (old[mood]["hx"], old[mood]["hy"])
        e = {"ar": round(ar, 4), "hx": hxhy[0], "hy": hxhy[1],
             "bx": round(bx, 4), "hs": round(hs, 4), "face": round(fb[3], 1),
             "f": f, "a": av, "alpha": 2, "ty": 0.02, "avatarAlpha": 1, "clean": 2}
        if ar > 0.36:
            e["bw"] = round(min(1.4, ar / 0.44), 4)
            e["bc"] = 0.5
        entry[mood] = e
        print(outfit, mood, f"{still.width}x{still.height} face={fb[3]:.1f} hs={hs:.3f} "
              f"face_after={fb[3]*hs:.1f}", flush=True)
    # 缩略图
    tsrc, tfb = stills["welcome"], faces["welcome"]
    thumb = []
    for i, (tw, th) in enumerate(((120, 160), (240, 320))):
        thumb.append(save_hashed(thumb_canvas(tsrc, tfb, tw, th),
                                 os.path.join(ROOT, "public/img/rinne/wardrobe",
                                              f"{outfit}{'' if i == 0 else '-2x'}"), "webp", 80))
    entry["thumb"] = thumb
    # 页首像
    pages = {}
    for page, mood in PAGES.items():
        im = page_canvas(stills[mood], faces[mood], crop_frac=0.55)
        pages[page] = {"ar": round(im.width / 360, 4), "hx": entry[mood]["hx"],
                       "hy": entry[mood]["hy"], "bx": entry[mood]["bx"],
                       "f": save_hashed(im, os.path.join(out_dir, f"page-{page}"), "webp", 80),
                       "a": save_hashed(im, os.path.join(out_dir, f"page-{page}"), "avif", 55)}
    entry["pages"] = pages
    assets["outfits"][outfit] = {k: entry[k] for k in
        ["welcome", "thumb", "guide", "thinking", "success", "error", "imaging", "waiting", "pages"]}


def main():
    assets_path = os.path.join(ROOT, "lib/rinne-assets.json")
    assets = json.load(open(assets_path))
    out_path = assets_path
    targets = sys.argv[1:] or OUTFITS + ["lapis"]
    for outfit in targets:
        src = LAPIS_SRC if outfit == "lapis" else os.path.join(SRC, outfit)
        stills = {}
        for mood in MOODS:
            still = cutout(os.path.join(src, f"{mood}.webp"))
            stills[mood] = resized_h(still, 860)
        build_outfit(outfit, stills, assets)
        json.dump(assets, open(out_path, "w"), ensure_ascii=False, separators=(",", ":"))
    json.dump(assets, open(out_path, "w"), ensure_ascii=False, separators=(",", ":"))
    open(out_path, "a").write("\n")
    print("rinne-assets.json 已更新")


if __name__ == "__main__":
    main()
