#!/usr/bin/env python3
"""v3_9 bridal success 修复：脸不一致 + 下摆发灰半透明 + 右侧锯齿。

新源图 redesign/v39-gen/...v39b...webp（以 welcome/waiting 为身份参考、
旧 success 为姿势参考重生成：同脸低马尾、同款纯白抹胸鱼尾婚纱、缎面拖尾）。
管线（源图 1600 空间）：
- isnet 抠像，温和收边（白婚纱不用 rh.clean 的灰白压 alpha）；
- 捧花按非白像素单独恢复（isnet 会把白捧花当背景）；
- 头纱按白底亮度差提取半透明层垫在人物下（左右两片，alpha≈0.20-0.30）；
- 裙摆/拖尾不透明化：裙身多边形内以亮度差定轮廓、闭运算填洞、alpha 补满，
  白色面料阴影轻抬（保褶皱、不发灰），边缘去色溢出 + 羽化平滑（治锯齿）；
- 分段 warp 到 590x950 画布（860 人物区+90 顶部 pad，同 summer/sport
  success 举臂惯例）：脸高 82（hs=86/82*950/860≈1.158，显示脸高 86）、
  显示脸顶距底 ≈780（welcome 799 / waiting 776 / guide 771，同一区间）、
  头顶/脚底基线与其它婚纱状态对齐；上身 sx=0.525 保脸宽，拖尾段 sx 收至
  0.365 让拖尾两尖落在画布内（不贴边切断），过渡在膝下。
重建：success 舞台 475/950（原生/半）webp+avif、头像 64/128、页首 tokens；
更新 assets 里 success 的 ar/bx/hx/hy/bw/face/hs 与 pages.tokens。
视频（image-done）与 CLIP_VERSION 由调用方随后处理。

用法: U2NET_HOME=~/workspace/prism-project/u2net \
      PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_v39_bridal_success.py preview|apply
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
REDESIGN = os.path.expanduser("~/workspace/prism-project/redesign")
GEN = os.path.join(REDESIGN, "v39-gen",
                   "media-generation-bridal-success-v39b-0-dd0ef542-2bf5-40c3-9a69-eec86d8084f1.webp")
PREVIEW = "/tmp/v39/fixed"
VEIL_RGB = np.array([250, 248, 245], np.float32)
CANVAS = (590, 950)
PAD_TOP = 90  # 860 人物区 + 顶部边距（举臂/捧花），同 summer/sport success 惯例
FACE_CX_SRC = 801.6
FACE_CX = 295.0
# 纵向对齐控制点：生成图 y -> 画布 y
Y_POINTS = [(0, 54), (38, 74), (110, 112), (192, 153), (256, 187), (392, 269),
            (470, 322), (620, 412), (720, 472), (850, 556), (1080, 690),
            (1280, 796), (1420, 880), (1525, 934), (1545, 942), (1600, 956)]


def cutout_raw(path):
    from rembg import new_session, remove
    return remove(Image.open(path).convert("RGB"),
                  session=new_session("isnet-general-use"))


def over(top, bottom):
    ta, ba = top[..., 3:4] / 255, bottom[..., 3:4] / 255
    oa = ta + ba * (1 - ta)
    rgb = (top[..., :3] * ta + bottom[..., :3] * ba * (1 - ta)) / np.maximum(oa, 1e-4)
    return np.clip(np.dstack([rgb, oa[..., 0] * 255]), 0, 255)


def body_layer(gen):
    raw = np.asarray(cutout_raw(GEN)).astype(np.float32)
    rgb, al = raw[..., :3].copy(), raw[..., 3].copy()
    al = np.clip((al - 16) * 255 / (255 - 16), 0, 255)
    al = cv2.erode(al, np.ones((3, 3), np.uint8), iterations=1)
    lum, sat = lum_sat(gen)
    d = 253.0 - lum
    # 裙摆/拖尾不透明化：多边形内亮度差轮廓 + 闭运算填洞
    poly = [(545, 660), (950, 660), (965, 900), (1090, 1160), (1420, 1340),
            (1575, 1400), (1575, 1575), (25, 1575), (25, 1400), (470, 1160),
            (545, 900)]
    zone = poly_mask(al.shape, [poly])
    # isnet 给缎面拖尾 alpha≈120（半透明发灰的源头）、头纱 alpha≈0：
    # 以 alpha>55 定裙摆轮廓，头纱天然排除，不会被填成不透明块
    sil = zone & (al > 55)
    sil = ndimage.binary_closing(sil, iterations=8)
    sil = ndimage.binary_fill_holes(sil) & zone
    lab, n = ndimage.label(sil)
    if n:
        sizes = ndimage.sum(sil, lab, range(1, n + 1))
        sil = np.isin(lab, [i + 1 for i, v in enumerate(sizes) if v > 3000])
    # 开运算去掉轮廓毛刺（锯齿源头），再羽化
    sil = ndimage.binary_opening(sil, iterations=2)
    sil = ndimage.binary_closing(sil, iterations=3)
    sil_a = feather(sil, 1.4) * 255
    # 只在裙摆区补 alpha；腿/开叉间隙的背景（亮度差小）不在 sil 内，不会被填
    yy = np.arange(al.shape[0])[:, None]
    skirt = yy > 640
    # rembg 把背景 RGB 置黑：轮廓内新补区域必须回填源图色，否则下摆发黑/发灰
    rgb = np.where((skirt & (sil_a > 40))[..., None], gen, rgb)
    al = np.where(skirt, np.maximum(al, sil_a), al)
    # 躯干白蕾丝：isnet 已判为人物处的白色面料补满
    white = (lum > 195) & (sat < 48)
    al = np.where(white & (al > 110) & (yy > 430), 255.0, al)
    al = np.where(white & skirt & (sil_a > 200), 255.0, al)
    # 白面料阴影轻抬：去灰、保褶皱（只动裙摆区白色像素）
    lift = white & skirt & (al > 200)
    lifted = 255 - (255 - rgb) * 0.88
    rgb = np.where(lift[..., None], lifted, rgb)
    # 边缘去色溢出：半透明像素颜色换最近内部色
    deep = ndimage.binary_erosion(al >= 200, iterations=5)
    if deep.sum():
        _, idx = ndimage.distance_transform_edt(~deep, return_indices=True)
        inner = rgb[idx[0], idx[1]]
        semi = (al > 0) & (al < 200)
        rgb = np.where(semi[..., None], inner, rgb)
    return np.clip(np.dstack([rgb, al]), 0, 255), al


def bouquet_layer(gen):
    lum, sat = lum_sat(gen)
    d = 253.0 - lum
    cand = (d > 6) | (sat > 14)
    zone = np.zeros(cand.shape, bool)
    zone[10:430, 180:680] = True
    cand &= zone
    cand = ndimage.binary_closing(cand, iterations=3)
    cand = ndimage.binary_fill_holes(cand)
    lab, n = ndimage.label(cand)
    hand = np.zeros(cand.shape, bool)
    hand[180:330, 420:560] = True
    keep = [i for i in range(1, n + 1)
            if (lab == i).sum() > 400 and
            ((lab == i).sum() > 2500 or
             ((lab == i) & ndimage.binary_dilation(hand, iterations=6)).any())]
    mask = ndimage.binary_fill_holes(np.isin(lab, keep))
    edge = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 1.4)
    alpha = np.clip(edge * 1.18, 0, 1) * 255
    return np.dstack([gen, alpha]).astype(np.float32), int(mask.sum())


def veil_layer(gen, body_alpha):
    lum, sat = lum_sat(gen)
    d = 253.0 - lum
    ds = cv2.GaussianBlur(d, (0, 0), 2.0)
    cand = (ds > 4.2) & (sat < 40)
    yy, xx = np.mgrid[0:cand.shape[0], 0:cand.shape[1]]
    zone = (yy > 240) & (yy < 1520)
    cand &= zone
    cand = ndimage.binary_closing(cand, iterations=5)
    cand = ndimage.binary_fill_holes(cand)
    body = ndimage.binary_dilation(body_alpha > 110, iterations=13)
    cand &= ~body
    bq = np.zeros(cand.shape, bool)
    bq[0:450, 150:700] = True
    cand &= ~bq
    lab, n = ndimage.label(cand)
    keep = [i + 1 for i in range(n) if (lab == i + 1).sum() > 8000]
    panel = np.isin(lab, keep)
    panel = ndimage.binary_fill_holes(panel) & zone & \
        ~ndimage.binary_dilation(body_alpha > 200, iterations=4)
    edge = cv2.GaussianBlur(panel.astype(np.float32), (0, 0), 8.0)
    fold = cv2.GaussianBlur(np.clip((d - 8) / 34, 0, 1), (0, 0), 3.0)
    alpha = edge * (0.19 + 0.10 * fold)
    alpha *= np.clip((1500 - yy) / 260, 0, 1) ** 0.7
    rgb = np.zeros(gen.shape, np.float32)
    rgb[:] = VEIL_RGB * (1 - 0.04 * fold[..., None])
    return np.dstack([rgb, alpha * 255]).astype(np.float32), int(panel.sum())


def build_still():
    gen = np.asarray(Image.open(GEN).convert("RGB")).astype(np.float32)
    body, body_alpha = body_layer(gen)
    bouquet, bq_px = bouquet_layer(gen)
    veil, veil_px = veil_layer(gen, body_alpha)
    comp = over(bouquet, over(body, veil))
    W, H = CANVAS
    ys = np.array([p[0] for p in Y_POINTS], float)
    yt = np.array([p[1] for p in Y_POINTS], float)
    inv = PchipInterpolator(yt, ys, extrapolate=True)
    src_y = inv(np.arange(H, dtype=float))
    # sx 随源图 y 过渡：上身 0.525 -> 拖尾 0.365（膝下 900..1250 平滑）
    t = np.clip((src_y - 900) / 350, 0, 1)
    t = t * t * (3 - 2 * t)
    sx = 0.525 + (0.365 - 0.525) * t
    map_x = FACE_CX_SRC + (np.arange(W, dtype=float)[None, :] - FACE_CX) / sx[:, None]
    map_y = np.repeat(src_y[:, None], W, axis=1)
    al = comp[..., 3:4] / 255
    prem = np.dstack([comp[..., :3] * al, comp[..., 3]])
    w = cv2.remap(prem, map_x.astype(np.float32), map_y.astype(np.float32),
                  cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    wa = np.clip(w[..., 3], 0, 255)
    rgb = np.where(wa[..., None] > 1,
                   w[..., :3] / np.maximum(wa[..., None] / 255, 1e-4), 0)
    # alpha 轻羽化平滑边缘（治锯齿），不透明内部不动
    wa_blur = cv2.GaussianBlur(wa, (0, 0), 0.65)
    semi = (wa > 4) & (wa < 248)
    wa = np.where(semi, wa_blur, wa)
    out = np.clip(np.dstack([rgb, wa]), 0, 255)
    im = Image.fromarray(out.astype(np.uint8), "RGBA")
    fb = rh.face_box(im)
    stats = {"bouquet_px": bq_px, "veil_px": veil_px,
             "face_box": [round(v, 1) for v in fb] if fb else None}
    return im, stats


def sheet(items, bg, path, tw=460, th=980):
    # 按显示缩放（高度 x hs）底对齐，模拟舞台里切换状态看到的大小
    out = Image.new("RGB", (tw * len(items), th), bg)
    d = ImageDraw.Draw(out)
    for i, (label, im, hs) in enumerate(items):
        dh = round(860 * hs)
        t = im.resize((round(im.width * dh / im.height), dh), Image.LANCZOS)
        c = Image.new("RGBA", (tw, th), bg + (255,))
        c.alpha_composite(t, ((tw - t.width) // 2, th - t.height))
        out.paste(c.convert("RGB"), (i * tw, 0))
        d.text((i * tw + 6, 4), label, fill=(255, 60, 60))
    out.save(path, quality=92)
    print("sheet", path, out.size)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    still, stats = build_still()
    print("success", still.size, stats, flush=True)
    os.makedirs(PREVIEW, exist_ok=True)
    still.save(os.path.join(PREVIEW, "bridal-success.png"))
    fb0 = rh.face_box(still)
    new_hs = 86.0 / fb0[3] * still.height / 860
    items = [(m, load_still(assets, "bridal", m),
              assets["outfits"]["bridal"][m]["hs"])
             for m in ("welcome", "waiting", "thinking")]
    items.append(("success OLD", load_still(assets, "bridal", "success"),
                  assets["outfits"]["bridal"]["success"]["hs"]))
    items.append(("success NEW", still, new_hs))
    for name, bg in [("dark", (24, 24, 32)), ("light", (238, 238, 242)),
                     ("red", (190, 30, 40))]:
        sheet(items, bg, os.path.join(PREVIEW, f"compare-{name}.jpg"))
    if mode == "preview":
        return
    backup = os.path.expanduser("~/workspace/prism-project/backup-v39-pre")
    if not os.path.exists(backup):
        os.makedirs(backup)
        shutil.copy2(ASSETS, os.path.join(backup, "rinne-assets.json"))
        src_dir = os.path.join(ROOT, "public/img/rinne/bridal")
        for f in os.listdir(src_dir):
            if f.startswith(("success", "page-tokens")):
                shutil.copy2(os.path.join(src_dir, f), os.path.join(backup, f))
        clip_dir = os.path.join(ROOT, "public/img/rinne/clips/bridal")
        for f in ("image-done.webm", "image-done.webp"):
            shutil.copy2(os.path.join(clip_dir, f), os.path.join(backup, f))
        print("backup ->", backup)
    fb = rh.face_box(still)
    assert fb
    e = assets["outfits"]["bridal"]["success"]
    out_dir = os.path.join(ROOT, "public/img/rinne/bridal")
    for i, h in enumerate((round(still.height / 2), still.height)):
        sfx = "" if i == 0 else "-2x"
        im = rh.resized_h(still, h)
        e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"success{sfx}"), "webp", 80)
        e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"success{sfx}"), "avif", 55)
    base = still.crop((0, PAD_TOP, still.width, still.height))
    fb_base = (fb[0], fb[1] - PAD_TOP, fb[2], fb[3])
    face = avatar_crop2(base, fb_base)
    for i, size in enumerate((64, 128)):
        e["f"][4 + i] = rh.save_hashed(
            face.resize((size, size), Image.LANCZOS),
            os.path.join(out_dir, f"success-avatar{'' if i == 0 else '-2x'}"),
            "webp", 80)
    e["ar"] = round(still.width / still.height, 4)
    e["bx"] = round((fb[0] + fb[2] / 2) / still.width, 4)
    e["face"] = round(fb[3], 1)
    e["hs"] = round(86.0 / fb[3] * still.height / 860, 4)
    e["pad"] = [0, PAD_TOP]
    e["ty"] = round((0.02 * 860 + PAD_TOP) / still.height, 4)
    e["bw"] = 1.4
    e["bc"] = 0.5
    e["hx"] = 0.10
    e["hy"] = 0.116
    print("stage/avatar", e["f"], e["a"], "ar", e["ar"], "bx", e["bx"],
          "face", e["face"], "hs", e["hs"], flush=True)
    # 页首 tokens（success 半身）
    pe = assets["outfits"]["bridal"]["pages"]["tokens"]
    im = rh.page_canvas(still, fb, crop_frac=0.55)
    target_w = round(pe["ar"] * 360)
    # 页首画布宽随新 ar 更新：直接用新裁切宽度，ar 同步
    pe["ar"] = round(im.width / 360, 4)
    pe["bx"] = e["bx"]
    pe["hx"] = e["hx"]
    pe["hy"] = e["hy"]
    pe["f"] = rh.save_hashed(im, os.path.join(out_dir, "page-tokens"), "webp", 80)
    pe["a"] = rh.save_hashed(im, os.path.join(out_dir, "page-tokens"), "avif", 55)
    print("page tokens", pe, flush=True)
    json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    for name, bg in [("dark", (24, 24, 32)), ("light", (238, 238, 242)),
                     ("red", (190, 30, 40))]:
        sheet(items, bg, os.path.join(REDESIGN, f"v39-bridal-success-{name}.jpg"))
    print("apply done")


if __name__ == "__main__":
    main()
