#!/usr/bin/env python3
"""v3_8 立绘素材修复（子任务A：静图；不碰视频、不打包、不改 CLIP_VERSION）。

1. trench welcome：两腿间直线切口/短裤下摆矩形缺口/内侧腿边发白锯齿
   -> 源图 isnet 重抠，ORB 全仿射 warp 回现画布，腿间区域羽化替换。
2. bridal success：前臂平涂/肘部色阶断层/腋下菱形硬边
   -> media.generate_image 以 Lapis 原图为身份底、旧 success 源图为款式参考
      重新生成（redesign/v38-gen/...v38b...webp），走抠图管线：
      isnet 抠像（白婚纱不用 rh.clean 的灰白压 alpha，改温和收边+去色溢出）、
      捧花按源图非白像素单独恢复（isnet 会把白捧花当背景）、
      头纱按白底亮度差提取半透明层垫在人物下（同 fix_veil_transparent 思路，
      左右两片都保留），几何对齐旧图：脸高 80.7、脸心 bx、头顶/脚底基线不变
      （新图头身比略修长，用单调样条纵向 warp 分段对齐，脸部区等比）。
3. bridal thinking 腰侧灰马赛克+白方块清除（恢复为半透明纱面+蕾丝点，
   与其他状态侧边透视一致）；bridal welcome 头纱肩上斜直硬边 alpha 羽化柔化。
4. gown thinking/waiting：脚踝深蓝矩形回填块/裙摆开叉直线切边
   -> 源图重抠区域替换（同 1）；亮片白色小方洞（封闭 alpha 空洞）
   -> 源图 warp 色回填 + alpha 补满。

几何不变量：画布尺寸/ar/bx/hx/hy/hs/face/bw/bc/ty 全部不变，只更新文件哈希
（success 脸高实测与旧值差 >1.5px 时才更新 face/hs 并打印）。
重建范围：六个状态舞台图 430/860 webp+avif；bridal 三状态头像；
trench/bridal 缩略图；受影响页首（settings/usage/logs/tokens）。
视频不在本脚本范围（另一子任务统一重生成）。

用法: U2NET_HOME=~/workspace/prism-project/u2net \
      PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_v38.py preview|apply
preview 只出图到 /tmp/v38/fixed/；apply 先备份到 ../backup-v38-pre/ 再写
public 素材 + lib/rinne-assets.json，并出接触表到 redesign/v38-stills-{dark,light}.jpg。
"""
import json, os, shutil, sys
import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.interpolate import PchipInterpolator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_headsize as rh
from fix_v36 import avatar_crop2, feather, load_still, lum_sat, poly_mask

ROOT = rh.ROOT
ASSETS = os.path.join(ROOT, "lib/rinne-assets.json")
SRC = os.path.expanduser("~/workspace/prism-project/redesign/final")
REDESIGN = os.path.expanduser("~/workspace/prism-project/redesign")
GEN_SUCCESS = os.path.join(
    REDESIGN, "v38-gen/media-generation-bridal-success-v38b-0-5378dddd-1320-4c79-a6e8-f8689783632d.webp")
PREVIEW = "/tmp/v38/fixed"

# ORB 全仿射：源图 -> 现立绘画布（2026-12-25 实测，内点 390-650）
AFFINE = {
    ("trench", "welcome"): [[0.4065, 0.0, -70.7058], [0.0004, 0.3993, -24.5317]],
    ("gown", "thinking"): [[0.4096, 0.0, -100.4262], [-0.0029, 0.4005, -20.4859]],
    ("gown", "waiting"): [[0.4012, 0.0, -75.3954], [0.0002, 0.4015, -21.4958]],
    ("bridal", "thinking"): [[0.5674, 0.0008, -190.1751], [-0.0002, 0.5462, -14.4568]],
    ("bridal", "welcome"): [[0.566, 0.0, -196.8415], [-0.0006, 0.5416, -10.2311]],
}
VEIL_RGB = np.array([250, 248, 245], np.float32)

_SESSION = None


def cutout_raw(path):
    global _SESSION
    from rembg import new_session, remove
    if _SESSION is None:
        _SESSION = new_session("isnet-general-use")
    return remove(Image.open(path).convert("RGB"), session=_SESSION)


def warp_rgba(im, M, size):
    """RGBA 图按仿射 warp（预乘，避免边缘 RGB 污染）。"""
    arr = np.asarray(im).astype(np.float32)
    al = arr[..., 3:4] / 255.0
    prem = np.dstack([arr[..., :3] * al, arr[..., 3]])
    w = cv2.warpAffine(prem, np.array(M, np.float64), size,
                       flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    wa = np.clip(w[..., 3], 0, 255)
    rgb = np.where(wa[..., None] > 1, w[..., :3] / np.maximum(wa[..., None] / 255, 1e-4), 0)
    return np.clip(np.dstack([rgb, wa]), 0, 255).astype(np.float32)


def warp_src_rgb(outfit, mood, size):
    src = np.asarray(Image.open(os.path.join(SRC, outfit, f"{mood}.webp")).convert("RGB"))
    return cv2.warpAffine(src, np.array(AFFINE[(outfit, mood)], np.float64), size,
                          flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255)).astype(np.float32)


def region_replace(cur, fresh, poly, feather_px=7.0):
    """多边形区域内用 fresh 替换 cur（预乘混合，羽化边界）。"""
    m = feather(poly_mask(cur.shape[:2], [poly]), feather_px / 2.5)[..., None]
    def prem(a):
        return np.dstack([a[..., :3] * (a[..., 3:4] / 255), a[..., 3]])
    p = prem(cur) * (1 - m) + prem(fresh) * m
    al = np.clip(p[..., 3], 0, 255)
    rgb = np.where(al[..., None] > 1, p[..., :3] / np.maximum(al[..., None] / 255, 1e-4), 0)
    return np.clip(np.dstack([rgb, al]), 0, 255)


def fresh_warped(outfit, mood, size, erode=2):
    raw = cutout_raw(os.path.join(SRC, outfit, f"{mood}.webp"))
    arr = rh.clean(np.asarray(raw), erode=erode)
    return warp_rgba(Image.fromarray(arr, "RGBA"), AFFINE[(outfit, mood)], size)


# ---------------------------------------------------------------- trench / gown
def fix_trench(still):
    cur = np.asarray(still).astype(np.float32)
    fresh = fresh_warped("trench", "welcome", still.size)
    # 腿间+短裤下摆+双腿内侧边；边界落在短裤/腿/靴的同色区内
    poly = [(88, 428), (202, 428), (202, 762), (88, 762)]
    out = region_replace(cur, fresh, poly)
    # 腿间风衣内片重抠 alpha 偏低（深底发灰/红底透红），棕色衣片补满不透明
    rgb, al = out[..., :3], out[..., 3].copy()
    lum, sat = lum_sat(rgb)
    zone = np.zeros(al.shape, bool)
    zone[470:700, 108:168] = True
    coat = zone & (al > 70) & (sat > 22) & (lum < 195)
    coat_a = cv2.GaussianBlur(coat.astype(np.float32), (0, 0), 2.0)
    al = np.maximum(al, coat_a * 242)
    out = np.dstack([rgb, al])
    return Image.fromarray(out.astype(np.uint8), "RGBA"), {"region": poly}


def fill_alpha_holes(arr, src_rgb, max_area=120, max_bbox=18):
    """封闭小 alpha 空洞（亮片白方洞）：源图色回填 + alpha 补满。"""
    rgb, al = arr[..., :3].copy(), arr[..., 3].copy()
    lab, n = ndimage.label(al < 200)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])).tolist())
    filled = 0
    for i in range(1, n + 1):
        if i in border:
            continue
        ys, xs = np.where(lab == i)
        if len(ys) > max_area or xs.max() - xs.min() > max_bbox or ys.max() - ys.min() > max_bbox:
            continue
        m = lab == i
        # 只填被不透明像素包围的洞（周围一圈 alpha 高），不填裙摆间隙
        ring = ndimage.binary_dilation(m, iterations=2) & ~m
        if ring.sum() == 0 or np.median(al[ring]) < 220:
            continue
        f = feather(m, 0.8)
        rgb = rgb * (1 - f[..., None]) + src_rgb * f[..., None]
        al = np.maximum(al, f * 255)
        filled += int(m.sum())
    return np.clip(np.dstack([rgb, al]), 0, 255), filled


def fix_gown(mood, still):
    cur = np.asarray(still).astype(np.float32)
    fresh = fresh_warped("gown", mood, still.size)
    if mood == "thinking":
        poly = [(28, 538), (238, 538), (238, 860), (28, 860)]
    else:
        poly = [(42, 556), (278, 556), (278, 860), (42, 860)]
    out = region_replace(cur, fresh, poly)
    if mood == "thinking":
        # 踝后后脚/鞋跟间隙的半透明灰块（重抠残留）清除，保留暗鞋与皮肤
        rgb, al = out[..., :3], out[..., 3].copy()
        lum, sat = lum_sat(rgb)
        zone = np.zeros(al.shape, bool)
        zone[695:848, 92:134] = True
        grey_semi = zone & (al > 8) & (al < 250) & (sat < 55) & (lum > 55)
        al = np.where(grey_semi, al * 0.18, al)
        # 踝后后鞋碎片（横条状）整片清除，只留裙摆与前腿
        frag = np.zeros(al.shape, bool)
        frag[715:845, 103:128] = True
        al = al * (1 - feather(frag, 1.6))
        out = np.dstack([rgb, al])
    out, holes = fill_alpha_holes(out, warp_src_rgb("gown", mood, still.size))
    return Image.fromarray(out.astype(np.uint8), "RGBA"), {"region": poly, "hole_px": holes}


# ---------------------------------------------------------------- bridal thinking / welcome
def fix_bridal_thinking(still):
    a = np.asarray(still).astype(np.float32)
    rgb, al = a[..., :3].copy(), a[..., 3].copy()
    lum, sat = lum_sat(rgb)
    # 腰侧透视区多边形（裙身右缘与手臂之间）
    poly = [(296, 222), (330, 238), (332, 322), (300, 332), (294, 280)]
    region = poly_mask(al.shape, [poly])
    # 坏像素：灰马赛克（中灰低饱和不透明）+ 白方块（近白不透明块）
    grey = region & (lum < 232) & (sat < 50) & (al > 25)
    white = region & (lum > 240) & (sat < 26) & (al > 200)
    # 白方块只清连通块状的（蕾丝高光是细碎点，保留）：开运算后仍在的
    white_block = cv2.morphologyEx(white.astype(np.uint8), cv2.MORPH_OPEN,
                                   np.ones((5, 5), np.uint8)) > 0
    white_block = ndimage.binary_dilation(white_block, iterations=2) & white
    bad = grey | white_block
    # 恢复为半透明纱面（alpha 0.27 近白），与 welcome 侧边透视一致；蕾丝暗点保留
    # 源图 warp 回填透视面板：肤色/蕾丝区近不透明，纱白区半透明（与身后头纱衔接）
    src = warp_src_rgb("bridal", "thinking", still.size)
    slum, ssat = lum_sat(src)
    tgt_al = np.where(ssat > 25, 238.0, np.where(slum > 232, 92.0, 200.0))
    tgt_al = cv2.GaussianBlur(tgt_al.astype(np.float32), (0, 0), 2.0)
    bad = ndimage.binary_dilation(bad, iterations=2) & region
    f = feather(bad, 2.2)
    rgb = rgb * (1 - f[..., None]) + src * f[..., None]
    al = al * (1 - f) + tgt_al * f
    out = np.clip(np.dstack([rgb, al]), 0, 255)
    return Image.fromarray(out.astype(np.uint8), "RGBA"), {
        "grey_px": int(grey.sum()), "white_block_px": int(white_block.sum())}


def fix_bridal_welcome(still):
    a = np.asarray(still).astype(np.float32)
    rgb, al = a[..., :3].copy(), a[..., 3].copy()
    lum, sat = lum_sat(rgb)
    # 肩上到腰侧的头纱左缘带：只处理纱面像素（半透明近白）与其外侧邻域
    region = np.zeros(al.shape, bool)
    region[80:380, 255:355] = True
    veil = region & (al > 12) & (al < 175) & (lum > 195) & (sat < 40)
    veil_alpha = np.where(veil, al, 0).astype(np.float32)
    blurred = cv2.GaussianBlur(veil_alpha, (0, 0), 3.2)
    # 羽化：纱面 alpha 向模糊值靠拢（边缘两侧都渐变），不透明人物像素不动；
    # 区域边界处渐入渐出，避免在 y=80/380、x=255/355 留新硬边
    yy, xx = np.mgrid[0:al.shape[0], 0:al.shape[1]]
    gate = (np.clip((yy - 80) / 40, 0, 1) * np.clip((380 - yy) / 40, 0, 1)
            * np.clip((xx - 255) / 25, 0, 1) * np.clip((355 - xx) / 25, 0, 1))
    near = ndimage.binary_dilation(veil, iterations=7) & region
    target = np.where(al >= 175, al, np.maximum(blurred, np.where(veil, blurred, 0)))
    # 纱内侧保持原 alpha（只柔化边缘带）：距纱外边界 >7px 的内部不动
    inner = ndimage.binary_erosion(veil, iterations=7)
    target = np.where(inner, al, target)
    w = gate * (near | veil)
    al = al * (1 - w) + target * w
    # 新渐入的纱边像素颜色设为纱白
    grown = (w > 0.05) & (a[..., 3] < 12) & (al > 4)
    rgb = np.where(grown[..., None], VEIL_RGB, rgb)
    out = np.clip(np.dstack([rgb, al]), 0, 255)
    return Image.fromarray(out.astype(np.uint8), "RGBA"), {"veil_px": int(veil.sum())}


# ---------------------------------------------------------------- bridal success 新生成
def success_body(gen_rgb):
    """isnet 抠像 + 白婚纱温和处理：收边、去色溢出、拖尾 alpha 提升。"""
    raw = np.asarray(cutout_raw(GEN_SUCCESS)).astype(np.float32)
    rgb, al = raw[..., :3].copy(), raw[..., 3].copy()
    # 收边：alpha 曲线压低半透明毛边（不像 rh.clean 那样按灰白压，保白裙）
    al = np.clip((al - 18) * 255 / (255 - 18), 0, 255)
    al = cv2.erode(al, np.ones((3, 3), np.uint8), iterations=1)
    # 拖尾/裙摆白纱区 alpha 提升（isnet 给的是灰渐变，实物是白拖尾）
    lum, sat = lum_sat(gen_rgb)
    white = (lum > 205) & (sat < 42)
    yy = np.arange(al.shape[0])[:, None]
    al_smooth = cv2.GaussianBlur(al, (0, 0), 1.6)
    lower_white = white & (yy > 1250)
    al = np.where(lower_white, np.maximum(al, al_smooth), al)
    boost = white & (yy > 1150) & (al > 10)
    al = np.where(boost, np.clip(255 * (al / 255) ** 0.22, 0, 255), al)
    # 去色溢出：半透明边缘颜色换最近内部色
    deep = ndimage.binary_erosion(al >= 200, iterations=5)
    if deep.sum():
        _, idx = ndimage.distance_transform_edt(~deep, return_indices=True)
        inner = rgb[idx[0], idx[1]]
        semi = (al > 0) & (al < 200)
        rgb = np.where(semi[..., None], inner, rgb)
    return np.clip(np.dstack([rgb, al]), 0, 255), al


def success_bouquet(gen_rgb, body_alpha):
    """捧花恢复：isnet 把白捧花当背景，按非白像素+填洞从源图取回。"""
    lum, sat = lum_sat(gen_rgb)
    d = 253.0 - lum
    cand = (d > 6) | (sat > 14)
    zone = np.zeros(cand.shape, bool)
    zone[40:460, 0:380] = True
    cand &= zone
    cand = ndimage.binary_closing(cand, iterations=3)
    cand = ndimage.binary_fill_holes(cand)
    lab, n = ndimage.label(cand)
    # 留与手部相连/邻近的大块（捧花本体），去掉背景噪点小块
    hand = np.zeros(cand.shape, bool)
    hand[280:420, 90:230] = True
    keep = []
    for i in range(1, n + 1):
        m = lab == i
        if m.sum() > 2500 or (m & ndimage.binary_dilation(hand, iterations=6)).any():
            if m.sum() > 400:
                keep.append(i)
    mask = np.isin(lab, keep)
    mask = ndimage.binary_fill_holes(mask)
    # alpha：内部不透明，边缘按与白底差渐变
    edge = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 1.6)
    alpha = np.clip(edge * 1.15, 0, 1) * 255
    # 与手臂重叠处不重复（手已在 body 里，捧花盖在手上层亦可，颜色同源）
    return np.dstack([gen_rgb, alpha]).astype(np.float32), int(mask.sum())


def success_veil(gen_rgb, body_alpha):
    """头纱半透明层：白底亮度差提取，垫在人物之下（左右两片）。"""
    lum, sat = lum_sat(gen_rgb)
    d = 253.0 - lum
    ds = cv2.GaussianBlur(d, (0, 0), 2.0)
    cand = (ds > 4.5) & (sat < 40)
    yy, xx = np.mgrid[0:cand.shape[0], 0:cand.shape[1]]
    zone = (yy > 300) & (yy < 2050)
    cand &= zone
    cand = ndimage.binary_closing(cand, iterations=5)
    cand = ndimage.binary_fill_holes(cand)
    # 排除人物本体（膨胀后）与捧花区
    body = ndimage.binary_dilation(body_alpha > 110, iterations=14)
    cand &= ~body
    bouquet_zone = np.zeros(cand.shape, bool)
    bouquet_zone[40:470, 0:390] = True
    cand &= ~bouquet_zone
    lab, n = ndimage.label(cand)
    keep = [i + 1 for i in range(n) if (lab == i + 1).sum() > 9000]
    panel = np.isin(lab, keep)
    panel = ndimage.binary_fill_holes(panel) & zone & ~ndimage.binary_dilation(body_alpha > 200, iterations=4)
    edge = cv2.GaussianBlur(panel.astype(np.float32), (0, 0), 9.0)
    fold = cv2.GaussianBlur(np.clip((d - 8) / 36, 0, 1), (0, 0), 3.0)
    alpha = edge * (0.16 + 0.11 * fold)
    # 底部渐隐并入拖尾
    alpha *= np.clip((1980 - yy) / 420, 0, 1) ** 0.7
    rgb = np.zeros(gen_rgb.shape, np.float32)
    rgb[:] = VEIL_RGB * (1 - 0.05 * fold[..., None])
    return np.dstack([rgb, alpha * 255]).astype(np.float32), int(panel.sum())


def over(top, bottom):
    """top RGBA float 盖在 bottom 之上。"""
    ta, ba = top[..., 3:4] / 255, bottom[..., 3:4] / 255
    oa = ta + ba * (1 - ta)
    rgb = (top[..., :3] * ta + bottom[..., :3] * ba * (1 - ta)) / np.maximum(oa, 1e-4)
    return np.clip(np.dstack([rgb, oa[..., 0] * 255]), 0, 255)


# 纵向对齐控制点：生成图 y -> 现画布 y
# 捧花顶 102->16、发顶 ~338->126、脸顶 357->148、脸底 548->228.7（脸高 80.7）、
# 腰 ~1080->438、鞋底 ~2140->846、拖尾底 2240->854
SUCCESS_Y = [(0, -30), (102, 26), (338, 130), (357, 150), (548, 233.5),
             (1080, 446), (1600, 648), (2140, 846), (2240, 854)]
SUCCESS_SX = 0.425      # 横向缩放
SUCCESS_FACE_CX_GEN = 599.0


def fix_bridal_success(still, entry):
    gen = np.asarray(Image.open(GEN_SUCCESS).convert("RGB")).astype(np.float32)
    body, body_alpha = success_body(gen)
    bouquet, bq_px = success_bouquet(gen, body_alpha)
    veil, veil_px = success_veil(gen, body_alpha)
    comp = over(bouquet, over(body, veil))
    # warp 到现画布：x 仿射（脸心对齐 bx），y 单调样条
    W, H = still.size
    dx = entry["bx"] * W - SUCCESS_FACE_CX_GEN * SUCCESS_SX
    ys = np.array([p[0] for p in SUCCESS_Y], float)
    yt = np.array([p[1] for p in SUCCESS_Y], float)
    inv = PchipInterpolator(yt, ys, extrapolate=True)
    map_y = inv(np.arange(H, dtype=float)).astype(np.float32)
    map_x = ((np.arange(W, dtype=float) - dx) / SUCCESS_SX).astype(np.float32)
    mx, my = np.meshgrid(map_x, map_y)
    al = comp[..., 3:4] / 255
    prem = np.dstack([comp[..., :3] * al, comp[..., 3]])
    w = cv2.remap(prem, mx, my, cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    wa = np.clip(w[..., 3], 0, 255)
    rgb = np.where(wa[..., None] > 1, w[..., :3] / np.maximum(wa[..., None] / 255, 1e-4), 0)
    # 底部半透明拖尾渐隐，避免贴边硬切
    yy = np.arange(H)[:, None].astype(np.float32)
    semi = (wa > 8) & (wa < 205)
    wa = np.where(semi & (yy > H - 26), wa * np.clip((H - 6 - yy) / 20, 0, 1), wa)
    out = np.clip(np.dstack([rgb, wa]), 0, 255)
    im = Image.fromarray(out.astype(np.uint8), "RGBA")
    fb = rh.face_box(im)
    stats = {"bouquet_px": bq_px, "veil_px": veil_px,
             "face_box": [round(v, 1) for v in fb] if fb else None}
    return im, stats


# ---------------------------------------------------------------- build / sheets
TARGETS = [("trench", "welcome"), ("bridal", "success"), ("bridal", "thinking"),
            ("bridal", "welcome"), ("gown", "thinking"), ("gown", "waiting")]


def build_fixed(assets):
    fixed = {}
    for outfit, mood in TARGETS:
        still = load_still(assets, outfit, mood)
        if (outfit, mood) == ("trench", "welcome"):
            im, stats = fix_trench(still)
        elif outfit == "gown":
            im, stats = fix_gown(mood, still)
        elif (outfit, mood) == ("bridal", "thinking"):
            im, stats = fix_bridal_thinking(still)
        elif (outfit, mood) == ("bridal", "welcome"):
            im, stats = fix_bridal_welcome(still)
        else:
            im, stats = fix_bridal_success(still, assets["outfits"]["bridal"]["success"])
        assert im.size == still.size, (outfit, mood, im.size, still.size)
        fixed[(outfit, mood)] = im
        print(outfit, mood, stats, flush=True)
    return fixed


def sheet(items, bg, path, tw=360, th=900, cols=3):
    rows = (len(items) + cols - 1) // cols
    out = Image.new("RGB", (tw * cols, th * rows), bg)
    d = ImageDraw.Draw(out)
    for i, (label, im) in enumerate(items):
        t = im.copy()
        t.thumbnail((tw - 8, th - 30))
        x, y = (i % cols) * tw, (i // cols) * th
        c = Image.new("RGBA", (tw, th), bg + (255,))
        c.alpha_composite(t, ((tw - t.width) // 2, th - t.height))
        out.paste(c.convert("RGB"), (x, y))
        d.text((x + 6, y + 4), label, fill=(255, 60, 60))
    out.save(path, quality=92)
    print("sheet", path, out.size)


def crops(fixed, assets, out_dir):
    boxes = {("trench", "welcome"): (60, 390, 260, 800),
             ("bridal", "success"): (0, 0, 511, 420),
             ("bridal", "thinking"): (170, 120, 483, 520),
             ("bridal", "welcome"): (90, 60, 479, 520),
             ("gown", "thinking"): (0, 430, 262, 860),
             ("gown", "waiting"): (30, 430, 322, 860)}
    for (o, m), box in boxes.items():
        for tag, im in [("before", load_still(assets, o, m)), ("after", fixed[(o, m)])]:
            for bgname, bg in [("dark", (24, 24, 32)), ("light", (238, 238, 242))]:
                c = Image.new("RGBA", im.size, bg + (255,))
                c.alpha_composite(im)
                cr = c.convert("RGB").crop(box)
                cr = cr.resize((cr.width * 2, cr.height * 2), Image.NEAREST)
                cr.save(os.path.join(out_dir, f"crop-{o}-{m}-{tag}-{bgname}.jpg"), quality=95)


def rebuild(assets, fixed):
    """重出舞台图/头像/缩略图/页首，只更新哈希（success 脸高偏差大时更新 face/hs）。"""
    # 舞台图
    for (outfit, mood), still in fixed.items():
        out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
        e = assets["outfits"][outfit][mood]
        for i, h in enumerate((430, 860)):
            sfx = "" if i == 0 else "-2x"
            im = rh.resized_h(still, h)
            e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
            e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
        print("stage", outfit, mood, e["f"][:2], e["a"][:2], flush=True)
    # bridal 头像（trench/gown 缺陷在头像裁切区以下，不动）
    for mood in ("success", "thinking", "welcome"):
        still = fixed[("bridal", mood)]
        fb = rh.face_box(still)
        assert fb, f"bridal/{mood} 量不到脸"
        face = avatar_crop2(still, fb)
        e = assets["outfits"]["bridal"][mood]
        for i, size in enumerate((64, 128)):
            e["f"][4 + i] = rh.save_hashed(
                face.resize((size, size), Image.LANCZOS),
                os.path.join(ROOT, "public/img/rinne/bridal",
                             f"{mood}-avatar{'' if i == 0 else '-2x'}"), "webp", 80)
        print("avatar bridal", mood, "face_h", round(fb[3], 1), e["f"][4:], flush=True)
        if mood == "success" and abs(fb[3] - e["face"]) > 1.5:
            e["face"] = round(fb[3], 1)
            e["hs"] = round(86.0 / fb[3], 4)
            print("success face/hs 更新 ->", e["face"], e["hs"])
    # 缩略图（welcome）
    for outfit in ("trench", "bridal"):
        still = fixed[(outfit, "welcome")]
        fb = rh.face_box(still)
        thumb = []
        for i, (tw, th) in enumerate(((120, 160), (240, 320))):
            thumb.append(rh.save_hashed(
                rh.thumb_canvas(still, fb, tw, th),
                os.path.join(ROOT, "public/img/rinne/wardrobe",
                             f"{outfit}{'' if i == 0 else '-2x'}"), "webp", 80))
        assets["outfits"][outfit]["thumb"] = thumb
        print("thumb", outfit, thumb, flush=True)
    # 页首（settings=welcome, usage=thinking, logs=waiting, tokens=success）
    for outfit, page in [("trench", "settings"), ("bridal", "settings"),
                         ("bridal", "usage"), ("bridal", "tokens"),
                         ("gown", "usage"), ("gown", "logs")]:
        mood = rh.PAGES[page]
        still = fixed[(outfit, mood)]
        fb = rh.face_box(still)
        im = rh.page_canvas(still, fb, crop_frac=0.55)
        pe = assets["outfits"][outfit]["pages"][page]
        target_w = round(pe["ar"] * 360)
        if im.width != target_w:
            canvas = Image.new("RGBA", (target_w, 360), (0, 0, 0, 0))
            canvas.alpha_composite(im.crop((0, 0, min(im.width, target_w), 360)), (0, 0))
            im = canvas
        out_dir = os.path.join(ROOT, "public/img/rinne", outfit)
        pe["f"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "webp", 80)
        pe["a"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "avif", 55)
        print("page", outfit, page, pe["f"], pe["a"], flush=True)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    old = json.loads(json.dumps(assets))
    fixed = build_fixed(assets)
    os.makedirs(PREVIEW, exist_ok=True)
    for (o, m), im in fixed.items():
        im.save(os.path.join(PREVIEW, f"{o}-{m}.png"))
    items = [(f"{o} {m}", fixed[(o, m)]) for o, m in TARGETS]
    sheet(items, (24, 24, 32), os.path.join(PREVIEW, "after-dark.jpg"))
    sheet(items, (238, 238, 242), os.path.join(PREVIEW, "after-light.jpg"))
    sheet(items, (190, 30, 40), os.path.join(PREVIEW, "after-red.jpg"))
    crops(fixed, assets, PREVIEW)
    if mode == "preview":
        return
    # apply：先备份（不含 clips，视频归另一子任务）
    backup = os.path.expanduser("~/workspace/prism-project/backup-v38-pre")
    if not os.path.exists(backup):
        os.makedirs(backup)
        shutil.copy2(ASSETS, os.path.join(backup, "rinne-assets.json"))
        shutil.copytree(os.path.join(ROOT, "public/img/rinne"),
                        os.path.join(backup, "rinne"),
                        ignore=shutil.ignore_patterns("clips"))
        print("backup ->", backup)
    rebuild(assets, fixed)
    # 几何自检：除 success face/hs（偏差大时）外全部不变
    for outfit in assets["outfits"]:
        for mood in rh.MOODS:
            for k in ("ar", "bx", "hx", "hy", "bw", "bc", "ty"):
                assert assets["outfits"][outfit][mood].get(k) == old["outfits"][outfit][mood].get(k), \
                    (outfit, mood, k)
            if (outfit, mood) != ("bridal", "success"):
                for k in ("hs", "face"):
                    assert assets["outfits"][outfit][mood][k] == old["outfits"][outfit][mood][k], \
                        (outfit, mood, k)
        for page in assets["outfits"][outfit]["pages"]:
            for k in ("ar", "hx", "hy", "bx"):
                assert assets["outfits"][outfit]["pages"][page][k] == \
                    old["outfits"][outfit]["pages"][page][k], (outfit, page, k)
    json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    sheet(items, (24, 24, 32), os.path.join(REDESIGN, "v38-stills-dark.jpg"))
    sheet(items, (238, 238, 242), os.path.join(REDESIGN, "v38-stills-light.jpg"))
    print("apply done")


if __name__ == "__main__":
    main()
