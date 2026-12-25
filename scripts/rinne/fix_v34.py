#!/usr/bin/env python3
"""v3_4 素材修复：残留细节本地修复 + 举臂画布边距放开（pad）。

残留（本地像素修复，不重生成，脸与定稿款式原样保留）：
- 婚纱 welcome/waiting：下颌旁头纱白絮擦除、肩部极淡灰影去灰增暖
- 夏季 imaging / 运动 thinking：肩带顶小段黑改回肩带本色；夏季 imaging 手臂白斑改回肤色
- 夏季 guide：肩带偏灰改回碎花浅色、肩后白絮擦除
- 礼服 error：裙片隐约透腿 -> 裙片压暗不透（保留亮片质感，开衩露腿不动）
- 风衣 welcome：衣片旁暗色半透明残片擦除（边缘不齐的来源）
- 居家 imaging：拖鞋侧边白絮与轻微双影收边

边距（summer/sport/qipao success、suit/sport thinking 举臂贴边，动作幅度 k 被压）：
给立绘加透明边距（顶部 and/or 两侧对称），人物像素大小/位置不变；
assets 里 hs/ty/hy/bx/hx 按画布几何换算，显示身高/脸高/脚底/头部中心与原来逐像素一致，
只是画布变大、视频动作不再被裁边。pad 记在 entry["pad"]=[左,上]，make_motion_clip 读它算支点。

用法：PYTHONPATH=~/workspace/prism-project/.pylibs python3 scripts/rinne/fix_v34.py preview|apply
preview 只出对比图到 redesign/v34/；apply 写 public 素材 + lib/rinne-assets.json。
"""
import json, os, sys
import cv2
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_headsize as rh

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ASSETS = os.path.join(ROOT, "lib/rinne-assets.json")
PREVIEW_DIR = os.path.expanduser("~/workspace/prism-project/redesign/v34")
PAGES = rh.PAGES  # page -> mood

# (outfit, mood) -> (pad_left, pad_top)
PADS = {
    ("summer", "success"): (10, 42),
    ("sport", "success"): (14, 46),
    ("qipao", "success"): (16, 10),
    ("suit", "thinking"): (8, 18),
    ("sport", "thinking"): (14, 8),
    # 全量 k 扫描另外两段 k=0.8，一并放开，七十段统一 k=1
    ("trench", "success"): (14, 32),
    ("lapis", "success"): (8, 22),
}


def load_still(assets, outfit, mood):
    e = assets["outfits"][outfit][mood]
    path = os.path.join(ROOT, "public/img/rinne", outfit, f"{mood}-2x.{e['f'][1]}.webp")
    return Image.open(path).convert("RGBA")


def poly_mask(shape, polys):
    m = np.zeros(shape, np.uint8)
    for p in polys:
        cv2.fillPoly(m, [np.array(p, np.int32)], 1)
    return m > 0


def feather(mask, blur=1.2, dilate=0):
    m = mask.astype(np.float32)
    if dilate:
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=dilate)
    if blur:
        m = cv2.GaussianBlur(m, (0, 0), blur)
    return np.clip(m, 0, 1)


def erase_bright(a, polys, lum_min=178, sat_max=30):
    """擦除区域内亮而低饱和的白絮（头纱残片/白边），皮肤（饱和较高）不动。"""
    rgb, al = a[..., :3], a[..., 3]
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    m = poly_mask(al.shape, polys) & (lum > lum_min) & (sat < sat_max) & (al > 8)
    f = feather(m, 1.0, dilate=2)
    # 膨胀带里只擦仍然偏亮低饱和的
    f = np.where((lum > lum_min - 35) & (sat < sat_max + 18), f, feather(m, 1.0))
    a[..., 3] = al * (1 - f)
    return int(m.sum())


def recolor(a, polys, cond, target, strength=1.0, shade=True):
    rgb, al = a[..., :3], a[..., 3]
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    m = poly_mask(al.shape, polys) & cond(lum, sat, rgb, al)
    f = feather(m, 0.8, dilate=0) * strength
    tgt = np.array(target, np.float32)[None, None, :]
    if shade:  # 保留原明暗起伏，不涂成死色块
        tgt = tgt * np.clip(0.72 + lum[..., None] / 260, 0.72, 1.12)
    a[..., :3] = rgb * (1 - f[..., None]) + np.clip(tgt, 0, 255) * f[..., None]
    return int(m.sum())


def fill_strap(a, polys, color):
    """肩带透明缺口（深底上看是黑段）：补肩带色并补满 alpha。"""
    rgb, al = a[..., :3], a[..., 3]
    lum = rgb.mean(-1)
    m = poly_mask(al.shape, polys) & ((al < 220) | (lum < 130))
    f = feather(m, 0.7)
    a[..., :3] = rgb * (1 - f[..., None]) + np.array(color, np.float32) * f[..., None]
    a[..., 3] = np.maximum(al, f * 255)
    return int(m.sum())


def fix_bridal(a, mood):
    n = 0
    # 下颌/耳侧头纱白絮（左右两簇 + 马尾外侧灰边）
    n += erase_bright(a, [[(204, 64), (260, 64), (260, 162), (204, 162)],
                          [(280, 64), (318, 64), (318, 162), (280, 162)]],
                      lum_min=182, sat_max=26)
    # 肩/胸极淡灰影：灰像素（低饱和中亮）增暖、皮肤轻微提饱和
    rgb, al = a[..., :3], a[..., 3]
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    region = poly_mask(al.shape, [[(196, 138), (342, 138), (342, 200), (196, 200)]])
    grey = region & (al > 200) & (sat < 20) & (lum > 145) & (lum < 225)
    f = feather(grey, 2.0) * 0.55
    skin = np.array([218, 186, 166], np.float32)[None, None, :] * np.clip(lum[..., None] / 200, 0.8, 1.08)
    a[..., :3] = rgb * (1 - f[..., None]) + skin * f[..., None]
    rgb, lum, sat = a[..., :3], a[..., :3].mean(-1), a[..., :3].max(-1) - a[..., :3].min(-1)
    skinm = region & (al > 200) & (rgb[..., 0] > rgb[..., 1]) & (rgb[..., 1] > rgb[..., 2]) \
        & (sat > 16) & (sat < 75) & (lum > 125) & (lum < 238)
    f = feather(skinm, 2.0) * 0.8
    warm = np.clip(rgb * np.array([1.035, 0.995, 0.945], np.float32) + np.array([5, 1, -3], np.float32), 0, 255)
    a[..., :3] = rgb * (1 - f[..., None]) + warm * f[..., None]
    if mood == "waiting":
        # 臂侧暗色残片（捧花与手臂之间）
        rgb, al = a[..., :3], a[..., 3]
        lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
        m = poly_mask(al.shape, [[(318, 232), (352, 232), (352, 292), (318, 292)]]) \
            & (al > 8) & (al < 235) & (lum < 175) & (sat < 45)
        a[..., 3] = al * (1 - feather(m, 1.0, dilate=1))
        n += int(m.sum())
    return n


def fix_summer_imaging(a):
    n = fill_strap(a, [[(163, 170), (177, 170), (177, 200), (163, 200)]], (240, 233, 226))
    # 手臂上白斑改回肤色（不是擦除，避免手臂缺口）
    n += recolor(a, [[(186, 164), (212, 164), (212, 218), (186, 218)]],
                 lambda lum, sat, rgb, al: (lum > 200) & (sat < 42) & (al > 100),
                 (212, 180, 162), strength=0.9)
    return n


def fix_sport_thinking(a):
    n = fill_strap(a, [[(152, 146), (163, 146), (162, 176), (153, 176)]], (246, 246, 246))
    # 颈后白絮
    n += erase_bright(a, [[(126, 128), (154, 128), (154, 152), (126, 152)]],
                      lum_min=190, sat_max=34)
    return n


def fix_summer_guide(a):
    # 肩后白絮：压在头发上，改回发色（擦除会在头发上留缺口）
    n = recolor(a, [[(193, 138), (217, 138), (215, 164), (198, 164), (193, 155)]],
                lambda lum, sat, rgb, al: (lum > 80) & (sat < 42) & (al > 100),
                (28, 22, 20), strength=1.0, shade=False)
    # 肩带顶黑/灰段改回碎花浅色（沿肩带斜向窄框，不碰头发主体）
    n += fill_strap(a, [[(184, 156), (196, 158), (192, 192), (182, 190)]], (244, 238, 232))
    return n


def fix_gown_error(a):
    rgb, al = a[..., :3], a[..., 3]
    panels = poly_mask(al.shape, [
        [(52, 425), (130, 425), (121, 745), (100, 835), (46, 842)],
        [(156, 425), (218, 425), (238, 845), (176, 845), (167, 700)],
    ])
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    skinish = panels & (al > 40) & (rgb[..., 0] > rgb[..., 2] + 8) & (lum > 38)
    f = feather(skinish, 1.6)
    navy = np.array([16, 20, 38], np.float32)[None, None, :]
    darkened = np.clip(rgb * 0.32 + navy * 0.68 + (lum[..., None] > 150) * 22, 0, 255)
    a[..., :3] = rgb * (1 - f[..., None]) + darkened * f[..., None]
    # 裙片整体压暗一点并补满 alpha，透感消失、亮片保留
    f2 = feather(panels & (al > 40), 1.2)
    a[..., :3] = a[..., :3] * (1 - 0.16 * f2[..., None])
    a[..., 3] = np.where(panels & (al > 40), np.maximum(al, 255 * f2), al)
    return int(skinish.sum())


def fix_trench_welcome(a):
    rgb, al = a[..., :3], a[..., 3]
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    # 衣片旁暗色半透明残片（短裤/腿右侧垂下的一条）
    m = poly_mask(al.shape, [[(217, 398), (246, 405), (244, 672), (219, 672)]]) \
        & (al > 8) & (al < 242) & (sat < 52)
    a[..., 3] = al * (1 - 0.97 * feather(m, 0.8, dilate=1))
    return int(m.sum())


def fix_home_imaging(a):
    rgb, al = a[..., :3], a[..., 3]
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    n = 0
    # 拖鞋两侧 sticking out 的白絮
    for box in [[(46, 786), (84, 786), (84, 830), (46, 830)],
                [(166, 786), (204, 786), (204, 830), (166, 830)]]:
        m = poly_mask(al.shape, [box]) & (lum > 186) & (sat < 46) & (al > 8)
        a[..., 3] = al * (1 - 0.92 * feather(m, 1.0, dilate=1))
        al = a[..., 3]
        n += int(m.sum())
    # 双影：鞋周低 alpha 光晕压掉
    halo = poly_mask(al.shape, [[(40, 778), (212, 778), (212, 860), (40, 860)]]) & (al > 8) & (al < 115)
    a[..., 3] = np.where(halo, al * 0.1, al)
    return n + int(halo.sum())


FIXES = {
    ("bridal", "welcome"): lambda a: fix_bridal(a, "welcome"),
    ("bridal", "waiting"): lambda a: fix_bridal(a, "waiting"),
    ("summer", "imaging"): fix_summer_imaging,
    ("sport", "thinking"): fix_sport_thinking,
    ("summer", "guide"): fix_summer_guide,
    ("gown", "error"): fix_gown_error,
    ("trench", "welcome"): fix_trench_welcome,
    ("home", "imaging"): fix_home_imaging,
}


def repaired(assets, outfit, mood):
    """返回 (修复后未 pad 的 860 高立绘, pad)；无修复项则原样。"""
    im = load_still(assets, outfit, mood)
    pad = PADS.get((outfit, mood), (0, 0))
    # 已应用过 pad 的立绘先裁回人物区，修复坐标才对得上（脚本可重跑）
    if assets["outfits"][outfit][mood].get("pad"):
        pl, pt = assets["outfits"][outfit][mood]["pad"]
        im = im.crop((pl, pt, pl + im.width - 2 * pl, pt + 860))
    if (outfit, mood) in FIXES:
        a = np.asarray(im).astype(np.float32)
        n = FIXES[(outfit, mood)](a)
        print(f"fix {outfit}/{mood}: {n} px", flush=True)
        im = Image.fromarray(np.clip(a + 0.5, 0, 255).astype(np.uint8), "RGBA")
    return im, pad


def apply_pad(im, pad):
    pl, pt = pad
    if not pl and not pt:
        return im
    canvas = Image.new("RGBA", (im.width + 2 * pl, im.height + pt), (0, 0, 0, 0))
    canvas.alpha_composite(im, (pl, pt))
    return canvas


def rebuild_mood(assets, outfit, mood):
    """重出该状态舞台图/头像，更新 entry 几何；返回未 pad 立绘（供缩略图/页首）。"""
    base, pad = repaired(assets, outfit, mood)
    pl, pt = pad
    still = apply_pad(base, pad)
    e = assets["outfits"][outfit][mood]
    old_w, old_h = base.width, base.height  # 860
    if pad != (0, 0) and "pad" not in e:
        # 几何换算：显示大小/脚底/头心不变（见文件头说明）
        e["bx"] = round((e["bx"] * old_w + pl) / still.width, 4)
        e["hx"] = round((e["hx"] * old_w + pl) / still.width, 4)
        e["hy"] = round((e["hy"] * old_h + pt) / still.height, 4)
        e["ty"] = round(((e.get("ty", 0.02)) * old_h + pt) / still.height, 4)
        e["hs"] = round(e["hs"] * still.height / old_h, 4)
        e["pad"] = [pl, pt]
    e["ar"] = round(still.width / still.height, 4)
    out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
    # 舞台档保持人物像素尺度：2x = 原生画布高，1x = 一半
    for i, h in enumerate((round(still.height / 2), still.height)):
        sfx = "" if i == 0 else "-2x"
        im = rh.resized_h(still, h)
        e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
        e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
    fb = rh.face_box(base)
    assert fb, f"{outfit}/{mood} 量不到脸"
    face = rh.avatar_crop(base, fb)
    for i, size in enumerate((64, 128)):
        e["f"][4 + i] = rh.save_hashed(face.resize((size, size), Image.LANCZOS),
                                       os.path.join(out_dir, f"{mood}-avatar{'' if i == 0 else '-2x'}"),
                                       "webp", 80)
    print(f"rebuild {outfit}/{mood} canvas={still.size} pad={pad} hs={e['hs']} ar={e['ar']}", flush=True)
    return base, fb


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    targets = sorted(set(FIXES) | set(PADS))
    if mode == "preview":
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        for bgname, bg in [("dark", (24, 24, 32)), ("light", (242, 242, 246))]:
            sheet = Image.new("RGB", (430 * 4, 480 * 3), bg)
            d = ImageDraw.Draw(sheet)
            for i, (o, m) in enumerate(targets):
                base, pad = repaired(assets, o, m)
                im = apply_pad(base, pad)
                c = im.copy(); c.thumbnail((420, 450))
                x, y = (i % 4) * 430, (i // 4) * 480
                sheet.paste(c, (x + 5, y + 24), c)
                d.text((x + 6, y + 4), f"{o} {m} pad{pad}", fill=(255, 255, 0) if bgname == "dark" else (200, 0, 0))
            sheet.save(os.path.join(PREVIEW_DIR, f"fix-preview-{bgname}.jpg"), quality=92)
        # 上半身放大（婚纱/肩带）
        zoom = [("bridal", "welcome"), ("bridal", "waiting"), ("summer", "imaging"),
                ("sport", "thinking"), ("summer", "guide"), ("gown", "error")]
        sheet = Image.new("RGB", (560 * 3, 560 * 2), (24, 24, 32))
        d = ImageDraw.Draw(sheet)
        for i, (o, m) in enumerate(zoom):
            base, _ = repaired(assets, o, m)
            box = (max(0, base.width // 2 - 140), 0, min(base.width, base.width // 2 + 140), 280) \
                if m != "error" else (40, 430, 300, 860)
            crop = base.crop(box); crop.thumbnail((540, 540))
            x, y = (i % 3) * 560, (i // 3) * 560
            sheet.paste(crop, (x + 10, y + 18), crop)
            d.text((x + 6, y + 2), f"{o} {m}", fill=(255, 255, 0))
        sheet.save(os.path.join(PREVIEW_DIR, "fix-preview-zoom.jpg"), quality=92)
        print("preview done")
        return
    # apply
    bases = {}
    for o, m in targets:
        bases[(o, m)] = rebuild_mood(assets, o, m)
        json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    # 缩略图：welcome 变了的套（bridal/trench）
    for o in sorted({o for o, m in targets if m == "welcome"}):
        base, fb = bases[(o, "welcome")]
        thumb = []
        for i, (tw, th) in enumerate(((120, 160), (240, 320))):
            thumb.append(rh.save_hashed(rh.thumb_canvas(base, fb, tw, th),
                                        os.path.join(ROOT, "public/img/rinne/wardrobe",
                                                     f"{o}{'' if i == 0 else '-2x'}"), "webp", 80))
        assets["outfits"][o]["thumb"] = thumb
        print("thumb", o, thumb, flush=True)
    # 页首像：受影响状态对应的页（用未 pad 立绘，尺寸/位置与原来一致）
    for (o, m), (base, fb) in bases.items():
        for page, mood in PAGES.items():
            if mood != m:
                continue
            im = rh.page_canvas(base, fb, crop_frac=0.55)
            pe = assets["outfits"][o]["pages"][page]
            pe["ar"] = round(im.width / 360, 4)
            pe["f"] = rh.save_hashed(im, os.path.join(ROOT, "public/img/rinne", o, f"page-{page}"), "webp", 80)
            pe["a"] = rh.save_hashed(im, os.path.join(ROOT, "public/img/rinne", o, f"page-{page}"), "avif", 55)
            print("page", o, page, flush=True)
    json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    print("assets updated")


if __name__ == "__main__":
    main()
