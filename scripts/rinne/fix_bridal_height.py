#!/usr/bin/env python3
"""v2_12: 婚纱抠像重做 + 十套身高/脸高对齐。

婚纱: 原图 RGB + isnet alpha (rembg 输出的 RGB 在半透明区被压暗, 不能用),
白裙/头纱按纹理分 alpha 目标 (蕾丝不透明、头纱 0.8 半透明), 保留褶皱明暗,
不做纯白化; 拖尾裁到 ar~0.58 并在裁切边渐隐。

身高: 十套头身比本身不一致 (显示身高 396-423、脸高 41.7-44.4),
只调统一缩放无法同时对齐。做轻微比例归一化: 头部缩放 s_h 与颈下
竖向缩放 s_b 各分担一半修正 (最大约 +-4%), 使 身高/脸高 = 406/43,
再 hs=86/脸高 显示, 欢迎状态十套身高 406、脸高 43 (舞台 430 档)。
同套七状态用同一组 s_h/s_b, 保持套内比例一致。

用法: U2NET_HOME=~/workspace/prism-project/u2net \
      PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_bridal_height.py
"""
import json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
import rebuild_headsize as rh

rh.HS_CLAMP = (0.5, 2.0)  # hs 精确 = 86/脸高, 不钳制
ROOT = rh.ROOT
OUTFITS = rh.OUTFITS
MOODS = rh.MOODS
TARGET_H, TARGET_FACE_DISP = 406.0, 43.0
R_TARGET = TARGET_H / TARGET_FACE_DISP
FEET_Y = 852


def smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def bridal_still(mood, session):
    """婚纱单状态: 重抠像 -> 裁拖尾 -> 860 高 RGBA。"""
    from rembg import remove
    src = Image.open(os.path.expanduser(
        f"~/workspace/prism-project/redesign/final/bridal/{mood}.webp")).convert("RGB")
    out = np.asarray(remove(src, session=session)).astype(np.float32)
    rgb = np.asarray(src).astype(np.float32)  # 原图 RGB 保褶皱, rembg RGB 半透明区被压暗
    al = cv2.erode(out[..., 3], np.ones((3, 3), np.uint8), iterations=2) / 255
    lum, sat = rgb.mean(-1), rgb.max(-1) - rgb.min(-1)
    veil = np.clip((lum - 185) / 45, 0, 1) * np.clip(1 - sat / 50, 0, 1)
    tex = cv2.GaussianBlur(np.clip(np.abs(lum - cv2.GaussianBlur(lum, (0, 0), 3)) / 14, 0, 1), (0, 0), 4)
    target = np.maximum(al, veil * (0.80 + 0.20 * tex))  # 蕾丝->1 头纱->0.8
    depth = ndimage.distance_transform_edt(al > 0.03)
    a2 = al + (target - al) * smooth((depth - 5) / 40)
    # 胸衣/白鞋: rembg alpha 偏低会发灰, 按脸框几何区域给白像素 alpha 下限
    fb = rh.face_box(Image.fromarray(np.dstack([rgb, a2 * 255]).astype(np.uint8)))
    if fb:
        fx, fy, fw, fh = fb
        cx = fx + fw / 2
        yy, xx = np.mgrid[0:src.height, 0:src.width]
        torso = (np.abs(xx - cx) < 1.7 * fw) & (yy > fy + fh) & (yy < fy + fh + 3.4 * fh)
        shoe = (np.abs(xx - cx) < 1.3 * fw) & (yy > 0.88 * src.height) & (yy < 0.972 * src.height)
        boost = cv2.GaussianBlur(torso.astype(np.float32), (0, 0), 18)
        a2 = np.maximum(a2, veil * 0.97 * boost * smooth((al - 0.02) / 0.1))  # 只 boost 抠像内, 否则白底被 boost 成光晕
        boost_shoe = cv2.GaussianBlur(shoe.astype(np.float32), (0, 0), 10)
        a2 = np.maximum(a2, 0.97 * boost_shoe * smooth((al - 0.02) / 0.1) * (lum > 155))  # 白鞋侧面不发灰
    shade = np.clip(255 - (255 - rgb) * 1.18, 0, 255)  # 白裙阴影略加深, 不死白
    rgb2 = rgb * (1 - veil[..., None] * 0.9) + shade * (veil[..., None] * 0.9)
    arr = np.dstack([rgb2, a2 * 255])
    ys, xs = np.where(a2 > 0.03)
    y0, y1 = ys.min(), ys.max() + 1
    crop_h = y1 - y0
    width = round(0.58 * crop_h)
    # 裁切窗: 优先以脸为中心, 但必须包含上半身伸展 (手臂)
    top = a2[:int(src.height * 0.45)] > 0.25
    txs = np.where(top.any(axis=0))[0]
    face_cx = (fb[0] + fb[2] / 2) if fb else src.width / 2
    x0 = int(min(max(face_cx - width / 2, txs.max() - width + 20), txs.min() - 20))
    x0 = int(np.clip(x0, 0, src.width - width))
    crop = arr[y0:y1, x0:x0 + width].copy()
    # 拖尾在裁切边渐隐, 不留硬切边 (上半身不淡, 免得淡掉手)
    edge = np.minimum(np.arange(width), np.arange(width)[::-1]) / 45
    fade = np.clip(edge, 0, 1) ** 1.5
    lower = smooth((np.arange(crop_h) / crop_h - 0.5) / 0.15)
    crop[..., 3] *= (1 - lower[:, None] * (1 - fade[None, :]))
    # 压掉头纱边缘的白色烟雾状低 alpha 絮边 + 地面反光 (底部渐隐)
    a = crop[..., 3] / 255
    lum_c = crop[..., :3].mean(-1)
    sat_c = crop[..., :3].max(-1) - crop[..., :3].min(-1)
    veil_c = np.clip((lum_c - 185) / 45, 0, 1) * np.clip(1 - sat_c / 50, 0, 1)
    a = a * (1 - veil_c) + np.clip((a - 0.14) / 0.86, 0, 1) * veil_c
    yy = np.arange(crop_h) / crop_h
    a *= np.clip((0.998 - yy) / 0.028, 0, 1)[:, None] ** 0.7
    if fb:  # 鞋底以下地面反光去掉 (只限鞋正下方区域, 不动拖尾两侧)
        cx_crop = face_cx - x0
        xx = np.arange(width)[None, :]
        blob = (yy[:, None] > 0.974) & (np.abs(xx - cx_crop) < 1.05 * fb[2])
        a = np.where(blob, a * 0.08, a)
    crop[..., 3] = a * 255
    im = Image.fromarray(np.clip(crop, 0, 255).astype(np.uint8), "RGBA")
    return rh.resized_h(im, 860)


def warp(im, fb, s_h, s_b):
    """头部绕下巴缩放 s_h, 颈下竖向缩放 s_b, 过渡带平滑。预乘 alpha 采样。"""
    if abs(s_h - 1) < 0.002 and abs(s_b - 1) < 0.002:
        return im
    pad = 90  # 加高画布再 warp, 否则 s_b>1 时脚被裁掉
    padded = Image.new("RGBA", (im.width, im.height + 2 * pad), (0, 0, 0, 0))
    padded.alpha_composite(im, (0, pad))
    im = padded
    fb = (fb[0], fb[1] + pad, fb[2], fb[3])
    W, H = im.size
    cx, chin = fb[0] + fb[2] / 2, fb[1] + fb[3]
    band = 0.7 * fb[3]
    Y, X = np.mgrid[0:H, 0:W].astype(np.float32)
    w = smooth((Y - chin) / band)  # 0=头部映射 1=身体映射
    x_head = cx + (X - cx) / s_h
    y_head = chin + (Y - chin) / s_h
    y_body = chin + (Y - chin) / s_b
    x_in = x_head * (1 - w) + X * w
    y_in = y_head * (1 - w) + y_body * w
    a = np.asarray(im).astype(np.float32)
    a[..., :3] *= a[..., 3:4] / 255
    out = cv2.remap(a, x_in.astype(np.float32), y_in.astype(np.float32), cv2.INTER_LANCZOS4,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    out = np.clip(out, 0, 255)
    out[..., :3] = np.minimum(out[..., :3], out[..., 3:4])
    alpha = out[..., 3:4]
    out[..., :3] = np.where(alpha > 0.5, out[..., :3] * 255 / np.maximum(alpha, 1e-3), 0)
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGBA")


def place(im, u):
    """统一缩放 u 后贴到 860 高画布, alpha 底边对齐 FEET_Y。"""
    a = np.asarray(im)[..., 3]
    ys = np.where(a > 20)[0]
    fig_h = ys.max() - ys.min() + 1
    u = min(u, 850 / fig_h)
    resized = im.resize((round(im.width * u), round(im.height * u)), Image.LANCZOS)
    canvas = Image.new("RGBA", (resized.width, 860), (0, 0, 0, 0))
    canvas.alpha_composite(resized, (0, round(FEET_Y - ys.max() * u)))
    return canvas, u


def face_median(im):
    """多尺度多底色检测取中位, 单次 YuNet 脸高噪声 +-2% 不能用来对齐 1%。"""
    boxes = []
    for scale in (0.6, 0.8, 1.0, 1.25, 1.6, 2.0):
        for bgc in ((128, 128, 128, 255), (22, 22, 30, 255), (240, 240, 240, 255)):
            bg = Image.new("RGBA", im.size, bgc)
            bg.alpha_composite(im)
            s = bg.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
            rh._det.setInputSize(s.size)
            _, f = rh._det.detect(cv2.cvtColor(np.asarray(s.convert("RGB")), cv2.COLOR_RGB2BGR))
            if f is not None and len(f):
                r = max(f, key=lambda r: r[3])
                boxes.append([float(v) / scale for v in r[:4]])
    return tuple(float(v) for v in np.median(np.array(boxes), axis=0))


def measure(im):
    fb = face_median(im)
    a = np.asarray(im)[..., 3]
    feet = np.where(a > 128)[0].max()
    head_top = fb[1] - 0.35 * fb[3]
    return fb, feet - head_top


def main():
    # 原始立绘从 v2_11 包解出到 /tmp/old211 (避免在已 warp 的图上二次 warp)
    old_root = "/tmp/old211/prism"
    old_assets = json.load(open(os.path.join(old_root, "lib/rinne-assets.json")))
    assets = json.load(open(os.path.join(ROOT, "lib/rinne-assets.json")))
    from rembg import new_session
    session = new_session("isnet-general-use")
    stills = {}
    for outfit in OUTFITS:
        stills[outfit] = {}
        for mood in MOODS:
            if outfit == "bridal":
                stills[outfit][mood] = bridal_still(mood, session)
            else:
                e = old_assets["outfits"][outfit][mood]
                pth = os.path.join(old_root, "public/img/rinne", outfit, f"{mood}-2x.{e['f'][1]}.webp")
                stills[outfit][mood] = Image.open(pth).convert("RGBA")
        print(outfit, "loaded", flush=True)
    # 迭代求每套 s_h/s_b/u: warp 后实测 (中位脸) 再修正, 直到身高/脸高比达标
    report = {}
    for outfit in OUTFITS:
        orig = stills[outfit]["welcome"]
        fb0 = face_median(orig)
        s_h = s_b = u = 1.0
        for it in range(4):
            warped, u_eff = place(warp(orig, fb0, s_h, s_b), u)
            fb, height = measure(warped)
            ratio = height / fb[3]
            print(f"{outfit} iter{it}: face={fb[3]:.1f} height={height:.0f} ratio={ratio:.3f} "
                  f"s_h={s_h:.3f} s_b={s_b:.3f} u={u_eff:.3f}", flush=True)
            if abs(ratio / R_TARGET - 1) < 0.003 and abs(height - 846) < 4:
                u = u_eff
                break
            head_seg = 1.35 * fb[3]
            body_seg = height - head_seg
            f_h = math.sqrt(ratio / R_TARGET)
            f_b = f_h * (R_TARGET * fb[3] - head_seg) / body_seg
            s_h *= f_h
            s_b *= f_b
            u = u_eff * 846 / (head_seg * f_h + body_seg * f_b)
        report[outfit] = (s_h, s_b, u)
    # 逐状态 warp + place, 重建素材, hs 用中位脸/实测身高覆盖
    for outfit in OUTFITS:
        s_h, s_b, u = report[outfit]
        warped, hs_map = {}, {}
        for mood in MOODS:
            im = stills[outfit][mood]
            fb0 = face_median(im)
            w, u_eff = place(warp(im, fb0, s_h, s_b), u)
            warped[mood] = w
            fb, height = measure(w)
            hs_map[mood] = (812 / height) if mood == "welcome" else (86 / fb[3])
            print(f"{outfit}/{mood}: face_med={fb[3]:.1f} height={height:.0f} hs={hs_map[mood]:.3f} "
                  f"dispH={height*hs_map[mood]/2:.1f} dispF={fb[3]*hs_map[mood]/2:.1f}", flush=True)
        rh.build_outfit(outfit, warped, assets)
        for mood in MOODS:
            assets["outfits"][outfit][mood]["hs"] = round(hs_map[mood], 4)
        stills[outfit] = warped
        json.dump(assets, open(os.path.join(ROOT, "lib/rinne-assets.json"), "w"),
                  ensure_ascii=False, separators=(",", ":"))
    open(os.path.join(ROOT, "lib/rinne-assets.json"), "a").write("\n")
    print("\n=== 复测 (舞台430档, 中位脸) ===")
    tiles = []
    for outfit in OUTFITS:
        im = stills[outfit]["welcome"]
        fb, height = measure(im)
        hs = assets["outfits"][outfit]["welcome"]["hs"]
        disp_h, disp_face = height * hs / 2, fb[3] * hs / 2
        print(f"{outfit}: 显示身高={disp_h:.1f} 脸高={disp_face:.1f} hs={hs:.3f}")
        tiles.append((outfit, im, hs, disp_h, disp_face))
    scale = 1.1
    widths = [round(im.width * hs / 2 * scale) for _, im, hs, _, _ in tiles]
    sheet = Image.new("RGBA", (sum(widths) + 20 * 11, 560), (22, 22, 30, 255))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 17)
    except Exception:
        font = ImageFont.load_default()
    baseline = 500
    x = 20
    for (outfit, im, hs, disp_h, disp_face), w in zip(tiles, widths):
        h = round(860 * hs / 2 * scale)
        t = im.resize((w, h), Image.LANCZOS)
        sheet.alpha_composite(t, (x, baseline - round(FEET_Y * hs / 2 * scale)))
        d.text((x, baseline + 8), outfit, fill=(255, 180, 180), font=font)
        d.text((x, baseline + 30), f"H{disp_h:.0f} F{disp_face:.1f}", fill=(200, 200, 200), font=font)
        x += w + 20
    d.line([(0, baseline), (sheet.width, baseline)], fill=(255, 80, 80), width=2)
    head_y = baseline - TARGET_H * scale
    d.line([(0, head_y), (sheet.width, head_y)], fill=(255, 80, 80), width=2)
    out = os.path.expanduser("~/workspace/prism-project/redesign/size-check.png")
    sheet.convert("RGB").save(out)
    print("size-check:", out, sheet.size)
    tiles2 = []
    for mood in MOODS:
        t = stills["bridal"][mood].copy()
        t.thumbnail((360, 520))
        bg = Image.new("RGBA", (380, 540), (22, 22, 30, 255))
        bg.alpha_composite(t, ((380 - t.width) // 2, 540 - t.height))
        tiles2.append(bg)
    sheet2 = Image.new("RGBA", (380 * 4, 540 * 2), (22, 22, 30, 255))
    for i, t in enumerate(tiles2):
        sheet2.alpha_composite(t, ((i % 4) * 380, (i // 4) * 540))
    out2 = os.path.expanduser("~/workspace/prism-project/redesign/bridal-dark-v212.jpg")
    sheet2.convert("RGB").save(out2, quality=90)
    print("bridal sheet:", out2)


if __name__ == "__main__":
    main()
