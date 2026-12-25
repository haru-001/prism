#!/usr/bin/env python3
"""v3_6 立绘与图标修复（不碰视频、不打包）。

1. bridal 七状态：右侧髋部灰白棋盘格残留清除（源图 warp 回填：纱面区填半透明
   头纱 alpha≈0.27，蕾丝/皮肤区回填源图不透明色）；success 两前臂半透明发白
   锯齿回填源图肤色并补洞成不透明；裙摆下沿直边雾状白边收边+底部渐隐；
   脚边/裙侧白点小连通域清除；画布逐状态裁透明边收窄（不裁人物/拖尾/头纱），
   ar/bx/hx/bw/bc 按裁切量换算，显示大小与头部位置不变（hs/face/hy/ty 不变）。
2. gown welcome/waiting 右腿后黑色竖块：源图 warp 回填深蓝裙片色；
   trench welcome 右腿外侧亮白边：源图色回填+半透明亮边压 alpha。
3. 图标：rinne-qipao 用现绿旗袍立绘重裁、lapis 用 lapis welcome 正脸微笑重裁
   （全尺寸+maskable，命名不变）；rinne-* 与 lapis 的 32px 单独裁到只剩脸。
4. 头像：十套×七状态统一收紧（脸高 46/128 -> 56/128，脸大小仍十套一致），
   避开举手状态的半只手；个别仍贴边的再横向微移裁切中心。

用法: PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_v36.py preview|apply
preview 只出图到 /tmp/v36/preview/；apply 一次性（勿在已修复素材上重跑，
需重跑先从 ../backup-v36-pre/ 恢复），先备份到 ../backup-v36-pre/ 再写
public 素材 + lib/rinne-assets.json + public/icons，并出接触表到 redesign/。
"""
import json, os, shutil, sys
import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_headsize as rh
from fix_veil_transparent import AFFINE as BRIDAL_AFFINE

ROOT = rh.ROOT
MOODS = rh.MOODS
ASSETS = os.path.join(ROOT, "lib/rinne-assets.json")
SRC = os.path.expanduser("~/workspace/prism-project/redesign/final")
LAPIS_SRC = rh.LAPIS_SRC
PREVIEW = "/tmp/v36/preview"
REDESIGN = os.path.expanduser("~/workspace/prism-project/redesign")

# ORB 配准：源图 -> 现立绘画布（内点 270+，见 v3_6 修复记录）
AFFINE = {
    ("gown", "welcome"): [[0.3998, 0.0001, -22.7741], [-0.0001, 0.3998, -17.097]],
    ("gown", "waiting"): [[0.4012, -0.0002, -75.1942], [0.0002, 0.4012, -21.3152]],
    ("trench", "welcome"): [[0.401, -0.0002, -67.4051], [0.0002, 0.401, -25.7233]],
}
# bridal 髋部棋盘格三角区（躯干右缘与手臂之间的空隙，逐状态按网格图定）
HIP_POLY = {
    "welcome": [(320, 232), (344, 252), (340, 312), (322, 298)],
    "guide": [(362, 245), (404, 275), (400, 330), (366, 332), (358, 290)],
    "thinking": [(334, 240), (364, 270), (360, 314), (338, 318)],
    "success": [(360, 310), (362, 312), (361, 314)],  # 无棋盘格，近空多边形
    "error": [(310, 230), (332, 252), (328, 302), (312, 292)],
    "imaging": [(326, 232), (350, 262), (345, 318), (328, 308)],
    "waiting": [(320, 238), (344, 268), (340, 318), (322, 304)],
}
VEIL_RGB = np.array([250, 248, 245], np.float32)
VEIL_ALPHA = 69.0  # 0.27 * 255

AVATAR_FACE = 56 / 128
# 头像裁切中心横移（占边长比例，正=向右移，避开左侧半手）
AVATAR_SHIFT = {("lapis", "welcome"): 0.16, ("qipao", "welcome"): 0.14,
                ("sport", "welcome"): 0.06, ("summer", "welcome"): 0.06}


def load_still(assets, outfit, mood):
    e = assets["outfits"][outfit][mood]
    return Image.open(os.path.join(
        ROOT, "public/img/rinne", outfit, f"{mood}-2x.{e['f'][1]}.webp")).convert("RGBA")


def warp_source(outfit, mood, size):
    """源图 RGB warp 到现立绘画布，返回 float 数组 (H,W,3)。"""
    src_dir = LAPIS_SRC if outfit == "lapis" else os.path.join(SRC, outfit)
    src = np.asarray(Image.open(os.path.join(src_dir, f"{mood}.webp")).convert("RGB"))
    M = np.array(BRIDAL_AFFINE[mood] if outfit == "bridal" else AFFINE[(outfit, mood)],
                 np.float64)
    return cv2.warpAffine(src, M, size, flags=cv2.INTER_LINEAR,
                          borderValue=(255, 255, 255)).astype(np.float32)


def poly_mask(shape, polys):
    m = np.zeros(shape, np.uint8)
    for p in polys:
        cv2.fillPoly(m, [np.array(p, np.int32)], 1)
    return m > 0


def feather(mask, blur=1.2):
    return np.clip(cv2.GaussianBlur(mask.astype(np.float32), (0, 0), blur), 0, 1)


def lum_sat(rgb):
    return rgb.mean(-1), rgb.max(-1) - rgb.min(-1)


# ---------------------------------------------------------------- bridal
def fix_bridal(mood, still):
    a = np.asarray(still).astype(np.float32)
    rgb, al = a[..., :3].copy(), a[..., 3].copy()
    src = warp_source("bridal", mood, still.size)
    slum, ssat = lum_sat(src)
    stats = {}

    # 1) 髋部棋盘格：三角区内按源图分类回填（纱面->半透明头纱，其余->源图色）
    poly = poly_mask(al.shape, [HIP_POLY[mood]])
    # 源图分类：低饱和亮 = 纱面（褶皱 lum 可低至 200），高饱和 = 皮肤/蕾丝透肤
    is_veil = (ssat <= 24) & (slum >= 198)
    tgt_rgb = np.where(is_veil[..., None], VEIL_RGB, src)
    tgt_al = np.where(is_veil, VEIL_ALPHA, 255.0)
    # 只回填坏像素（棋盘格灰/黑/白块、半透明空隙），正常蕾丝/皮肤不动。
    # 源图 warp 与现图横向比例差 ~4%，分类会错位：改按距离判定——
    # 靠头纱的坏像素填半透明纱，靠裙身的坏像素用最近正常像素 inpaint。
    clum, csat = lum_sat(rgb)
    bad = (al < 210) | ((clum < 212) & (csat < 32)) | ((clum >= 238) & (csat < 18))
    bad &= poly
    veil_zone = (al > 25) & (al < 140) & (clum > 215)
    dress_zone = (al > 220) & (clum > 175) & ~bad
    d_veil = ndimage.distance_transform_edt(~veil_zone)
    d_dress = ndimage.distance_transform_edt(~dress_zone)
    to_veil = bad & (d_veil <= d_dress + 2)
    to_dress = bad & ~to_veil
    f = feather(to_veil, 1.2)
    rgb = rgb * (1 - f[..., None]) + VEIL_RGB * f[..., None]
    al = al * (1 - f) + VEIL_ALPHA * f
    if to_dress.any():
        good = (al > 200) & ~bad
        _, idx = ndimage.distance_transform_edt(~good, return_indices=True)
        f2 = feather(to_dress, 1.0)
        rgb = rgb * (1 - f2[..., None]) + rgb[idx[0], idx[1]] * f2[..., None]
        al = np.maximum(al, f2 * 255)
    stats["hip_px"] = int(bad.sum())
    stats["hip_veil_px"] = int(to_veil.sum())
    # 三角区外残留的近黑棋盘格点（蕾丝边缘一带）
    lum, sat = lum_sat(rgb)
    black = (lum < 70) & (sat < 30) & (al > 120)
    black[:240] = False; black[430:] = False; black[:, :290] = False; black[:, 440:] = False
    if black.any():
        fb = feather(black, 1.0)
        rgb = rgb * (1 - fb[..., None]) + VEIL_RGB * fb[..., None]
        al = al * (1 - fb) + VEIL_ALPHA * fb
        stats["hip_black_px"] = int(black.sum())

    # 2) success 两前臂：肤色转移（保明暗）+ 补洞不透明；捧花源图回填
    if mood == "success":
        # 捧花区源图回填（含补洞），白底区不扩大
        bq = poly_mask(al.shape, [[(0, 15), (178, 15), (150, 150), (95, 175), (0, 130)]])
        filled = cv2.morphologyEx((al > 25).astype(np.uint8), cv2.MORPH_CLOSE,
                                  np.ones((9, 9), np.uint8)) > 0
        src_fg = (slum < 248) | (ssat > 12)
        m = feather(bq & filled & src_fg, 1.0)
        rgb = rgb * (1 - m[..., None]) + src * m[..., None]
        al = np.maximum(al, m * 255)
        # 手臂区：健康肤色基准取上臂饱和像素中位
        polys = [[(88, 100), (215, 195), (195, 268), (118, 212), (62, 138)],
                 [(392, 282), (452, 85), (511, 15), (511, 125), (462, 215), (402, 300)]]
        region = poly_mask(al.shape, polys)
        lum, sat = lum_sat(rgb)
        face_zone = np.zeros(al.shape, bool); face_zone[145:195, 282:332] = True
        healthy = face_zone & (al > 200) & (sat > 30) & (lum > 150) & (lum < 225)
        base = np.median(rgb[healthy], axis=0) if healthy.sum() > 50 else \
            np.array([226, 182, 156], np.float32)
        stats["skin_base"] = base.astype(int).tolist()
        blur_lum = cv2.GaussianBlur(lum, (0, 0), 5)
        ratio = np.clip(blur_lum / 212.0, 0.82, 1.06)
        target = np.clip(base[None, None, :] * ratio[..., None], 0, 255)
        wash = np.clip((lum - 184) / 20, 0, 1) * np.clip(1 - sat / 68, 0.3, 1)
        arm_mask = region & (al > 25)
        w = feather(arm_mask, 1.0) * wash
        rgb = rgb * (1 - w[..., None]) + target * w[..., None]
        # 补洞：闭运算填锯齿孔，颜色取最近的手臂像素
        filled = cv2.morphologyEx((al > 25).astype(np.uint8), cv2.MORPH_CLOSE,
                                  np.ones((11, 11), np.uint8)) > 0
        holes = region & filled & (al <= 25)
        if holes.any():
            _, idx = ndimage.distance_transform_edt(~arm_mask, return_indices=True)
            rgb = np.where(holes[..., None], rgb[idx[0], idx[1]], rgb)
        al = np.maximum(al, feather(region & filled, 1.0) * 255)
        # 外缘发白毛边压 alpha
        dist = ndimage.distance_transform_edt(al > 25)
        lum, sat = lum_sat(rgb)
        fringe = region & (dist <= 2) & (lum > 230) & (sat < 28)
        al = np.where(fringe, al * 0.35, al)
        stats["arm_px"] = int((region & filled).sum())
        stats["arm_hole_px"] = int(holes.sum())

    # 2b) 手臂/肩部深色斑点 inpaint（guide 左臂、thinking 右肩）
    speck_poly = {"guide": [(40, 170), (270, 170), (270, 270), (40, 270)],
                  "thinking": [(295, 155), (335, 155), (335, 235), (295, 235)]}.get(mood)
    if speck_poly:
        lum, sat = lum_sat(rgb)
        dark = poly_mask(al.shape, [speck_poly]) & (lum < 95) & (sat < 45) & (al > 150)
        lab2, n2 = ndimage.label(dark)
        if n2:
            sizes2 = ndimage.sum_labels(np.ones_like(lab2), lab2, np.arange(1, n2 + 1))
            small = np.isin(lab2, [i + 1 for i in range(n2) if sizes2[i] < 70])
            if small.any():
                good = (al > 200) & ~small
                _, idx = ndimage.distance_transform_edt(~good, return_indices=True)
                f3 = feather(small, 1.0)
                rgb = rgb * (1 - f3[..., None]) + rgb[idx[0], idx[1]] * f3[..., None]
                stats["arm_speck_px"] = int(small.sum())

    # 3) 裙摆下沿：雾边强收边 + 波浪形底边（鞋/腿中央列不动）+ 鞋下地板白块清除
    lum, sat = lum_sat(rgb)
    fog = (lum > 205) & (sat < 35) & (al > 8) & (al < 215)
    fog[:758] = False
    al = np.where(fog, np.clip((al - 105) * 255 / 150, 0, 255), al)
    stats["fog_px"] = int(fog.sum())
    # 拖尾两侧亮毛边
    dist = ndimage.distance_transform_edt(al > 25)
    side = (dist <= 4) & (lum > 210) & (sat < 32) & (al > 8) & (al < 218)
    side[:650] = False
    side[:, 150:360] = False
    al = np.where(side, np.clip((al - 90) * 255 / 165, 0, 255), al)
    H, W = al.shape
    yy = np.arange(H)[:, None].astype(np.float32)
    above = al > 100
    yb = np.where(above.any(0), H - 1 - np.argmax(above[::-1], axis=0), 0).astype(np.float32)
    yb = cv2.GaussianBlur(yb.reshape(1, -1), (0, 0), 6).ravel()
    depth = np.clip(6 + 5 * np.sin(np.arange(W) / 43.0) + 4 * np.sin(np.arange(W) / 17.0 + 1.3),
                    0, 14)
    xmask = np.clip((np.abs(np.arange(W) - 238) - 62) / 46, 0, 1)  # 鞋区 x176-300 不动
    xmask = xmask * xmask * (3 - 2 * xmask)
    cut = yb[None, :] - depth[None, :] * xmask[None, :]
    ramp = np.clip((cut - yy) / 3.0 + 0.5, 0, 1)
    apply_cut = (yy > 740) & (yb[None, :] > 790)
    al = np.where(apply_cut, al * ramp, al)
    # 鞋下地板白块（鞋跟暗色保留）
    floor = np.zeros(al.shape, bool)
    floor[812:856, 252:352] = True
    floor &= (lum > 212) & (sat < 32) & (al > 30)
    al = al * (1 - feather(floor, 1.2))
    stats["floor_px"] = int(floor.sum())

    # 4) 白点/碎屑：下半部小连通域清除（捧花在上半部，不受影响）
    lab, n = ndimage.label(al > 70)
    if n:
        sizes = ndimage.sum_labels(np.ones_like(lab), lab, np.arange(1, n + 1))
        cents = ndimage.center_of_mass(al > 70, lab, np.arange(1, n + 1))
        means = ndimage.mean(lum, lab, np.arange(1, n + 1))
        kill = [i + 1 for i in range(n)
                if sizes[i] < 700 and cents[i][0] > 590 and means[i] > 195]
        if kill:
            m = np.isin(lab, kill)
            al = np.where(m, 0, al)
            stats["speck_px"] = int(m.sum())
    out = np.clip(np.dstack([rgb, al]) + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA"), stats


def crop_bridal(still, entry):
    """裁左右透明边（留 6px），换算 ar/bx/hx/bw/bc。返回 (图, 左裁量, 新字段)。"""
    al = np.asarray(still)[..., 3]
    xs = np.where((al > 12).any(axis=0))[0]
    W = still.width
    left = max(0, int(xs.min()) - 6)
    right = min(W, int(xs.max()) + 7)  # exclusive
    new_w = right - left
    ar = new_w / still.height
    fields = {
        "ar": round(ar, 4),
        "bx": round((entry["bx"] * W - left) / new_w, 4),
        "hx": round((entry["hx"] * W - left) / new_w, 4),
        "bw": round(min(1.4, ar / 0.44), 4),
        "bc": round((entry.get("bc", 0.5) * W - left) / new_w, 4),
    }
    return still.crop((left, 0, right, still.height)), left, fields


# ---------------------------------------------------------------- gown/trench
def fix_gown(mood, still):
    a = np.asarray(still).astype(np.float32)
    rgb, al = a[..., :3].copy(), a[..., 3].copy()
    src = warp_source("gown", mood, still.size)
    box = {"welcome": (185, 660, 238, 822), "waiting": (132, 660, 178, 822)}[mood]
    region = np.zeros(al.shape, bool)
    region[box[1]:box[3], box[0]:box[2]] = True
    lum, _ = lum_sat(rgb)
    block = region & (lum < 42) & (al > 120)
    m = feather(block, 1.0)
    rgb = rgb * (1 - m[..., None]) + src * m[..., None]
    out = np.clip(np.dstack([rgb, al]) + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA"), {"block_px": int(block.sum())}


def fix_trench(still):
    a = np.asarray(still).astype(np.float32)
    rgb, al = a[..., :3].copy(), a[..., 3].copy()
    src = warp_source("trench", "welcome", still.size)
    region = np.zeros(al.shape, bool)
    region[455:775, 178:238] = True  # 右腿外侧
    lum, sat = lum_sat(rgb)
    slum, _ = lum_sat(src)
    bright = region & (al > 100) & (lum > slum + 16) & (sat < 70)
    m = feather(bright, 1.2)
    rgb = rgb * (1 - m[..., None]) + src * m[..., None]
    # 外缘亮带：距透明 <=9px 且明显亮于腿内侧（左移 16px 采样）-> 换内侧肤色
    lum, sat = lum_sat(rgb)
    dist = ndimage.distance_transform_edt(al > 25)
    inner = np.roll(rgb, 16, axis=1)
    inner_lum = np.roll(lum, 16, axis=1)
    band = region & (al > 100) & (dist <= 9) & (lum > inner_lum + 14) & (lum > 172)
    m2 = feather(band, 1.5) * 0.9
    rgb = rgb * (1 - m2[..., None]) + inner * m2[..., None]
    fringe = region & (al > 8) & (al < 210) & (lum > 195) & (sat < 45)
    al = np.where(fringe, al * 0.25, al)
    bright = bright | band
    out = np.clip(np.dstack([rgb, al]) + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA"), {"bright_px": int(bright.sum()),
                                          "fringe_px": int(fringe.sum())}


# ---------------------------------------------------------------- avatar/icon
def avatar_crop2(still, fb, shift=0.0, face_frac=AVATAR_FACE):
    x, y, w, h = fb
    side = round(h / face_frac)
    cx, cy = x + w / 2 + shift * side, y + h * 0.42
    left, top = round(cx - side / 2), round(cy - side / 2)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sx0, sy0 = max(0, left), max(0, top)
    sx1, sy1 = min(still.width, left + side), min(still.height, top + side)
    if sx1 > sx0 and sy1 > sy0:
        canvas.alpha_composite(still.crop((sx0, sy0, sx1, sy1)), (sx0 - left, sy0 - top))
    return canvas


def icon_compose(crop, size, bg_hex, radius_frac=0.5, maskable=False, bottom=False):
    """复刻 scripts/make-icons.mjs compose：底色 + 圆形/方形蒙版，maskable 缩 80%。"""
    bg = tuple(int(bg_hex[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
    inner = round(size * (0.8 if maskable else 1.0))
    img = crop.resize((inner, inner), Image.LANCZOS)
    base = Image.new("RGBA", (size, size), bg)
    off = round((size - inner) / 2)
    base.alpha_composite(img, (off, size - inner if (bottom and maskable) else off))
    r = 0 if maskable else round(size * radius_frac)
    if r:
        mask = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size * 4 - 1, size * 4 - 1), radius=r * 4, fill=255)
        base.putalpha(mask.resize((size, size), Image.LANCZOS))
    return base


ICON_BG = {"rinne-suit": "#ecebf2", "rinne-gown": "#e8eaf2", "rinne-qipao": "#f2ebe8",
           "rinne-winter": "#ebeef0", "lapis": "#e9e7f2"}
ICON_OUTFIT = {"rinne-suit": "suit", "rinne-gown": "gown", "rinne-qipao": "qipao",
               "rinne-winter": "winter", "lapis": "lapis"}


def icon_crops(assets, stills_cache):
    """返回 {icon_id: (常规裁切, 32px 脸部裁切)}，裁切自 welcome 立绘。"""
    out = {}
    for icon_id, outfit in ICON_OUTFIT.items():
        still = stills_cache[(outfit, "welcome")]
        fb = rh.face_box(still)
        shift = AVATAR_SHIFT.get((outfit, "welcome"), 0.0)
        normal = avatar_crop2(still, fb, shift=shift, face_frac=52 / 128)
        # 32px 只剩脸：脸高占 72%，中心略下移含下巴
        x, y, w, h = fb
        side = round(h / 0.72)
        cx, cy = x + w / 2, y + h * 0.50
        left, top = round(cx - side / 2), round(cy - side / 2)
        face = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sx0, sy0 = max(0, left), max(0, top)
        sx1, sy1 = min(still.width, left + side), min(still.height, top + side)
        face.alpha_composite(still.crop((sx0, sy0, sx1, sy1)), (sx0 - left, sy0 - top))
        out[icon_id] = (normal, face)
    return out


# ---------------------------------------------------------------- sheets
def sheet(items, bg, path, tw=340, th=560, cols=4):
    rows = (len(items) + cols - 1) // cols
    out = Image.new("RGB", (tw * cols, th * rows), bg)
    d = ImageDraw.Draw(out)
    for i, (label, im) in enumerate(items):
        t = im.copy(); t.thumbnail((tw - 8, th - 24))
        x, y = (i % cols) * tw, (i // cols) * th
        c = Image.new("RGBA", (tw, th), bg + (255,))
        c.alpha_composite(t, ((tw - t.width) // 2, th - t.height))
        out.paste(c.convert("RGB"), (x, y))
        d.text((x + 6, y + 4), label, fill=(255, 60, 60))
    out.save(path, quality=92)
    print("sheet", path, out.size)


def avatar_sheet(assets, stills, path):
    outfits = list(assets["outfits"].keys())
    cell = 132
    out = Image.new("RGB", (cell * 7 + 90, cell * len(outfits)), (24, 24, 32))
    d = ImageDraw.Draw(out)
    for r, o in enumerate(outfits):
        d.text((4, r * cell + 60), o, fill=(255, 255, 0))
        for c, m in enumerate(MOODS):
            st = stills[(o, m)]
            im = avatar_crop2(st, rh.face_box(st), AVATAR_SHIFT.get((o, m), 0.0))
            im = im.resize((128, 128), Image.LANCZOS)
            mask = Image.new("L", (128, 128), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, 127, 127), fill=255)
            bg = Image.new("RGBA", (128, 128), (70, 70, 84, 255))
            bg.paste(im, (0, 0), im)
            out.paste(bg.convert("RGB"), (90 + c * cell, r * cell + 2), mask)
            if r == 0:
                d.text((90 + c * cell + 4, 2), m, fill=(255, 80, 80))
    out.save(path, quality=92)
    print("sheet", path, out.size)


def icon_sheet(crops, path):
    ids = list(crops.keys())
    out = Image.new("RGB", (256 * len(ids), 300), (40, 40, 48))
    d = ImageDraw.Draw(out)
    for i, icon_id in enumerate(ids):
        normal, face = crops[icon_id]
        big = icon_compose(normal, 512, ICON_BG[icon_id]).resize((200, 200), Image.LANCZOS)
        small = icon_compose(face, 32, ICON_BG[icon_id]).resize((128, 128), Image.NEAREST)
        x = i * 256
        out.paste(big, (x + 8, 24), big)
        out.paste(small, (x + 216 - 128, 232 - 64), small)
        d.text((x + 8, 6), icon_id, fill=(255, 255, 0))
        d.text((x + 96, 232), "32px", fill=(255, 255, 0))
    out.save(path, quality=92)
    print("sheet", path, out.size)


# ---------------------------------------------------------------- build
def build_stills(assets):
    """返回 stills[(outfit,mood)]（修复后、bridal 已裁窄）与 bridal 新几何字段。"""
    stills, bridal_fields = {}, {}
    for outfit in assets["outfits"]:
        for mood in MOODS:
            still = load_still(assets, outfit, mood)
            if outfit == "bridal":
                still, stats = fix_bridal(mood, still)
                still, left, fields = crop_bridal(still, assets["outfits"]["bridal"][mood])
                bridal_fields[mood] = fields
                print(f"bridal/{mood} {stats} crop_left={left} w={still.width} {fields}")
            elif outfit == "gown" and mood in ("welcome", "waiting"):
                still, stats = fix_gown(mood, still)
                print(f"gown/{mood} {stats}")
            elif outfit == "trench" and mood == "welcome":
                still, stats = fix_trench(still)
                print(f"trench/welcome {stats}")
            stills[(outfit, mood)] = still
    return stills, bridal_fields


def rebuild_outfit_assets(assets, outfit, stills, stage_moods, thumb=False, pages=()):
    """重出指定状态舞台图 + 全部头像；可选缩略图/页首。只更新哈希。"""
    out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
    faces = {}
    for mood in MOODS:
        still = stills[(outfit, mood)]
        fb = rh.face_box(still)
        assert fb, f"{outfit}/{mood} 量不到脸"
        faces[mood] = fb
        e = assets["outfits"][outfit][mood]
        if mood in stage_moods:
            for i, h in enumerate((430, 860)):
                sfx = "" if i == 0 else "-2x"
                im = rh.resized_h(still, h)
                e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
                e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
        face = avatar_crop2(still, fb, AVATAR_SHIFT.get((outfit, mood), 0.0))
        for i, size in enumerate((64, 128)):
            e["f"][4 + i] = rh.save_hashed(
                face.resize((size, size), Image.LANCZOS),
                os.path.join(out_dir, f"{mood}-avatar{'' if i == 0 else '-2x'}"), "webp", 80)
    if thumb:
        t = []
        for i, (tw, th) in enumerate(((120, 160), (240, 320))):
            t.append(rh.save_hashed(
                rh.thumb_canvas(stills[(outfit, "welcome")], faces["welcome"], tw, th),
                os.path.join(ROOT, "public/img/rinne/wardrobe",
                             f"{outfit}{'' if i == 0 else '-2x'}"), "webp", 80))
        assets["outfits"][outfit]["thumb"] = t
    for page in pages:
        mood = rh.PAGES[page]
        im = rh.page_canvas(stills[(outfit, mood)], faces[mood], crop_frac=0.55)
        pe = assets["outfits"][outfit]["pages"][page]
        pe["ar"] = round(im.width / 360, 4)
        e = assets["outfits"][outfit][mood]
        pe["hx"], pe["hy"], pe["bx"] = e["hx"], e["hy"], e["bx"]
        pe["f"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "webp", 80)
        pe["a"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "avif", 55)
    print("rebuild", outfit, "stage", stage_moods, "thumb", thumb, "pages", list(pages))


def write_icons(crops):
    for icon_id, (normal, face) in crops.items():
        d = os.path.join(ROOT, "public/icons", icon_id)
        if icon_id in ("rinne-qipao", "lapis"):  # 全尺寸重裁
            for s in (180, 192, 512):
                icon_compose(normal, s, ICON_BG[icon_id],
                             radius_frac=0 if s == 180 else 0.5).save(
                                 os.path.join(d, f"{s}.png"), optimize=True)
            for s in (192, 512):
                icon_compose(normal, s, ICON_BG[icon_id], maskable=True,
                             bottom=True).save(os.path.join(d, f"maskable-{s}.png"),
                                               optimize=True)
        icon_compose(face, 32, ICON_BG[icon_id]).save(os.path.join(d, "32.png"),
                                                      optimize=True)
        print("icon", icon_id, "done")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    old = json.loads(json.dumps(assets))
    stills, bridal_fields = build_stills(assets)
    crops = icon_crops(assets, stills)

    if mode == "preview":
        os.makedirs(PREVIEW, exist_ok=True)
        bridal = [(m, stills[("bridal", m)]) for m in MOODS]
        sheet(bridal, (24, 24, 32), f"{PREVIEW}/bridal-dark.jpg")
        sheet(bridal, (190, 30, 40), f"{PREVIEW}/bridal-red.jpg")
        sheet(bridal, (238, 238, 242), f"{PREVIEW}/bridal-light.jpg")
        others = [("gown welcome", stills[("gown", "welcome")]),
                  ("gown waiting", stills[("gown", "waiting")]),
                  ("trench welcome", stills[("trench", "welcome")])]
        sheet(others, (24, 24, 32), f"{PREVIEW}/others-dark.jpg", cols=3)
        sheet(others, (238, 238, 242), f"{PREVIEW}/others-light.jpg", cols=3)
        avatar_sheet(assets, stills, f"{PREVIEW}/avatars.jpg")
        icon_sheet(crops, f"{PREVIEW}/icons.jpg")
        return

    # apply：先备份
    backup = os.path.expanduser("~/workspace/prism-project/backup-v36-pre")
    if not os.path.exists(backup):
        os.makedirs(backup)
        shutil.copy2(ASSETS, os.path.join(backup, "rinne-assets.json"))
        shutil.copytree(os.path.join(ROOT, "public/icons"), os.path.join(backup, "icons"))
        shutil.copytree(os.path.join(ROOT, "public/img/rinne"),
                        os.path.join(backup, "rinne"),
                        ignore=shutil.ignore_patterns("clips"))
        print("backup ->", backup)

    # bridal 几何字段（hs/face/hy/ty 不变）
    for mood in MOODS:
        assets["outfits"]["bridal"][mood].update(bridal_fields[mood])
    rebuild_outfit_assets(assets, "bridal", stills, MOODS, thumb=True,
                          pages=list(rh.PAGES))
    rebuild_outfit_assets(assets, "gown", stills, ["welcome", "waiting"], thumb=True,
                          pages=["settings", "logs"])
    rebuild_outfit_assets(assets, "trench", stills, ["welcome"], thumb=True,
                          pages=["settings"])
    for outfit in assets["outfits"]:
        if outfit not in ("bridal", "gown", "trench"):
            rebuild_outfit_assets(assets, outfit, stills, [])
    # 几何自检：除 bridal ar/bx/hx/bw/bc 与页首 ar/hx/bx 外不得变化
    for outfit in assets["outfits"]:
        for mood in MOODS:
            for k in ("hs", "face", "hy", "ty"):
                assert assets["outfits"][outfit][mood][k] == old["outfits"][outfit][mood][k], \
                    (outfit, mood, k)
            if outfit != "bridal":
                for k in ("ar", "bx", "hx"):
                    assert assets["outfits"][outfit][mood][k] == old["outfits"][outfit][mood][k], \
                        (outfit, mood, k)
    json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    write_icons(crops)

    # 接触表：全十套 welcome 深/浅 + bridal 红底
    outfits = list(assets["outfits"].keys())
    welcome = [(o, stills[(o, "welcome")]) for o in outfits]
    sheet(welcome, (24, 24, 32), os.path.join(REDESIGN, "v36-stills-dark.jpg"),
          tw=300, th=540, cols=5)
    sheet(welcome, (238, 238, 242), os.path.join(REDESIGN, "v36-stills-light.jpg"),
          tw=300, th=540, cols=5)
    sheet([(m, stills[("bridal", m)]) for m in MOODS], (190, 30, 40),
          os.path.join(REDESIGN, "bridal-v36-red.jpg"))
    avatar_sheet(assets, stills, f"{PREVIEW}/avatars-final.jpg")
    icon_sheet(crops, f"{PREVIEW}/icons-final.jpg")
    print("apply done")


if __name__ == "__main__":
    main()
