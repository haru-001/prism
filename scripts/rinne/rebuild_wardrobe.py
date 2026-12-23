#!/usr/bin/env python3
"""
⚠️ 旧流程，勿再运行：素材重建已由 rebuild_headsize.py（v2_7，头大小统一 + 强力去白边）取代，跑本脚本会覆盖新素材且不写 hs。保留备查。把 redesign/final/<outfit>/<mood>.webp（白底全身图，Lapis 的脸）重建成九套服装素材：
边缘连通域去白底、裁人物、430/860 WebP+AVIF、64/128 头像、衣柜缩略图、六张页首像，
更新 lib/rinne-assets.json（lapis 条目不动）。用法: PYTHONPATH=/tmp/pylibs python3 scripts/rinne/rebuild_wardrobe.py [outfit...]"""
import hashlib, json, os, sys, tempfile
import cv2
import numpy as np
from PIL import Image
from pillow_heif import register_heif_opener
register_heif_opener()

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.expanduser("~/workspace/prism-project/redesign/final")
OUTFITS = ["suit", "gown", "summer", "home", "trench", "qipao", "bridal", "sport", "winter"]
MOODS = ["welcome", "guide", "thinking", "success", "error", "imaging", "waiting"]
PAGES = {"gallery": "imaging", "channels": "guide", "usage": "thinking",
         "tokens": "success", "logs": "waiting", "settings": "welcome"}


_SESSION = None


def cutout(path):
    global _SESSION
    from rembg import new_session, remove
    if _SESSION is None:
        _SESSION = new_session("u2net_human_seg")
    im = Image.open(path).convert("RGB")
    out = remove(im, session=_SESSION)
    alpha = np.asarray(out)[:, :, 3]
    alpha = cv2.erode(alpha, np.ones((3, 3), np.uint8), iterations=2)  # 内缩去白边/描边（深色底验证过1px不够）
    # 去色溢出：半透明边缘像素混了白底，深色背景上发亮，按 alpha 反解前景色
    rgb = np.asarray(im).astype(np.float32)
    a = alpha.astype(np.float32)[:, :, None] / 255.0
    edge = (a > 0.02) & (a < 0.98) & ((rgb.max(2, keepdims=True) - rgb.min(2, keepdims=True)) > 18)  # 白纱/白衣边缘不反解，免得变灰黑
    rgb = np.where(edge, np.clip((rgb - (1 - a) * 255.0) / np.maximum(a, 0.02), 0, 255), rgb)
    im = Image.fromarray(rgb.astype(np.uint8), "RGB")
    rgba = np.dstack([np.asarray(im), alpha])
    ys, xs = np.where(alpha > 8)
    pad = round(0.008 * im.height)
    x0, x1 = max(0, xs.min() - pad), min(im.width, xs.max() + pad)
    y0, y1 = max(0, ys.min() - pad), min(im.height, ys.max() + pad)
    return Image.fromarray(rgba[y0:y1, x0:x1], "RGBA")


def save_hashed(im, stem, fmt, quality):
    d = os.path.dirname(stem)
    for old in os.listdir(d):
        if old.startswith(os.path.basename(stem) + ".") and old.endswith("." + fmt):
            os.remove(os.path.join(d, old))
    fd, tmp = tempfile.mkstemp(suffix="." + fmt, dir=d); os.close(fd)
    im.save(tmp, "WEBP" if fmt == "webp" else "AVIF", quality=quality,
            **({"method": 6} if fmt == "webp" else {}))
    digest = hashlib.sha256(open(tmp, "rb").read()).hexdigest()[:8]
    os.replace(tmp, f"{stem}.{digest}.{fmt}")
    return digest


def resized(im, height):
    return im.resize((round(im.width * height / im.height), height), Image.LANCZOS)


def main():
    targets = sys.argv[1:] or OUTFITS
    assets_path = os.path.join(ROOT, "lib/rinne-assets.json")
    assets = json.load(open(assets_path))
    for outfit in targets:
        out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
        os.makedirs(out_dir, exist_ok=True)
        old = assets["outfits"][outfit]
        entry, stills = {}, {}
        for mood in MOODS:
            still = cutout(os.path.join(SRC, outfit, f"{mood}.webp"))
            stills[mood] = still
            ar = still.width / still.height
            alpha = np.asarray(still)[:, :, 3]
            top = alpha[:round(still.height * 0.12)]
            bx = float((top > 8).sum(0) @ np.arange(still.width) / max(1, (top > 8).sum()) / still.width)
            f, av = [""] * 6, [""] * 4
            for i, h in enumerate((430, 860)):
                sfx = "" if i == 0 else "-2x"
                im = resized(still, h)
                f[i] = save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
                av[i] = save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
            side = min(still.width, round(still.height * 0.30))
            left = min(max(0, round(bx * still.width - side / 2)), still.width - side)
            face = still.crop((left, 0, left + side, side))
            for i, size in enumerate((64, 128)):
                f[4 + i] = save_hashed(face.resize((size, size), Image.LANCZOS),
                                       os.path.join(out_dir, f"{mood}-avatar{'' if i == 0 else '-2x'}"), "webp", 80)
            e = {"ar": round(ar, 4), "hx": old[mood]["hx"], "hy": old[mood]["hy"],
                 "bx": round(bx, 4), "f": f, "a": av, "alpha": 2, "ty": 0.02,
                 "avatarAlpha": 1, "clean": 1}
            if ar > 0.36:  # 半身窗口加宽免得切手臂
                e["bw"] = round(min(1.4, ar / 0.44), 4); e["bc"] = 0.5
            entry[mood] = e
            print(outfit, mood, f"{still.width}x{still.height} ar={ar:.3f} bx={bx:.3f}")
        thumb = []
        for i, (tw, th) in enumerate(((120, 160), (240, 320))):
            # 按人物高度缩放（十套视觉大小一致）；太宽的（婚纱拖尾）以身体中心裁宽，不整图缩小
            src = stills["welcome"]
            max_w = round(src.height * tw / th)
            if src.width > max_w:
                cx = round(entry["welcome"]["bx"] * src.width)
                x0 = min(max(0, cx - max_w // 2), src.width - max_w)
                src = src.crop((x0, 0, x0 + max_w, src.height))
            im = resized(src, th)
            canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            canvas.alpha_composite(im, ((tw - im.width) // 2, th - im.height))
            thumb.append(save_hashed(canvas, os.path.join(ROOT, "public/img/rinne/wardrobe",
                                     f"{outfit}{'' if i == 0 else '-2x'}"), "webp", 80))
        entry["thumb"] = thumb + ["alpha"]
        pages = {}
        for page, mood in PAGES.items():
            src = stills[mood]
            crop = src.crop((0, 0, src.width, round(src.height * 0.55)))  # 半身
            im = resized(crop, 360)
            pages[page] = {"ar": round(im.width / im.height, 4), "hx": entry[mood]["hx"],
                           "hy": entry[mood]["hy"], "bx": entry[mood]["bx"],
                           "f": save_hashed(im, os.path.join(out_dir, f"page-{page}"), "webp", 80),
                           "a": save_hashed(im, os.path.join(out_dir, f"page-{page}"), "avif", 55)}
        entry["pages"] = pages
        # 保持原键序 welcome,thumb,guide,...
        assets["outfits"][outfit] = {k: entry[k] for k in
            ["welcome", "thumb", "guide", "thinking", "success", "error", "imaging", "waiting", "pages"]}
    if not sys.argv[1:]:
        # Lapis 是半身图：缩到头大小与全身缩略图一致（人物高约占画布一半），底部居中留白
        lap = assets["outfits"]["lapis"]
        src = Image.open(os.path.join(ROOT, "public/img/rinne/lapis",
                                      f"waiting-2x.{lap['waiting']['f'][1]}.webp")).convert("RGBA")
        thumb = []
        for i, (tw, th) in enumerate(((120, 160), (240, 320))):
            im = resized(src, round(th * 0.42))
            canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            canvas.alpha_composite(im, ((tw - im.width) // 2, th - im.height))
            thumb.append(save_hashed(canvas, os.path.join(ROOT, "public/img/rinne/wardrobe",
                                     f"lapis{'' if i == 0 else '-2x'}"), "webp", 80))
        lap["thumb"] = thumb + ["alpha"]
        print("lapis thumb 已按头大小重做")
    json.dump(assets, open(assets_path, "w"), ensure_ascii=False, separators=(",", ":"))
    open(assets_path, "a").write("\n")
    print("rinne-assets.json 已更新")


if __name__ == "__main__":
    main()
