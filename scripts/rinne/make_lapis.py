#!/usr/bin/env python3
"""
把 Lapis 的透明头像视频做成 Prism 里的一套新形象（和棱音的九套服装并列，id = "lapis"）。

输入：五段带透明通道的 VP9 WebM（480×480），文件名里要能认出动作：
  *attempt-*-rgba.webm（idle）、*working*-rgba.webm、*making_something*-rgba.webm、
  *waking*-rgba.webm、*milestone_level_up*-rgba.webm
用法：python3 scripts/rinne/make_lapis.py <视频所在目录>
依赖：ffmpeg（libvpx-vp9）、Pillow、numpy；AVIF 需要 pillow-heif（pip install pillow-heif）。

状态映射（Prism 的七个状态 ← Lapis 的五段视频）：
  welcome ← waking（伸懒腰打招呼）   guide ← making 镜像后半段（光球引路）
  thinking ← working（戴耳机用电脑） success ← milestone（捧星庆祝）
  error ← idle 低头帧 + 立绘动作合成（点头致歉，没有现成视频）
  imaging ← making 前半段（光球作画） waiting ← idle（待机眨眼）

每段视频都裁到人物、统一 20fps、末尾 0.5 秒交叉淡回首帧（最后一帧与首帧完全一致），
播完换回静态图不跳；动作幅度大的整段加速播放，不中途截断；
静态立绘取视频首帧，所以视频开始播放时也无缝。立绘按项目约定出 430/860 两档
WebP + AVIF、64/128 头像、衣柜缩略图和六张功能页页首像，哈希写进 lib/rinne-assets.json。
Lapis 是半身构图，画布比例比棱音宽，assets 里用 k=1 标记「整张就是半身」，
舞台尺寸在 rinne.css 里按 data-outfit="lapis" 单独收小。
"""
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HAVE_AVIF = True
except ImportError:
    HAVE_AVIF = False

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "public/img/rinne/lapis")
CLIPS = os.path.join(ROOT, "public/img/rinne/clips/lapis")
WARDROBE = os.path.join(ROOT, "public/img/rinne/wardrobe")

# mood -> (源视频关键词, 裁剪框 (x0,y0,x1,y1), 是否镜像, 起止帧 (24fps 源), 头中心 x（源坐标）, 连接点 (hx,hy))
MOODS = {
    "welcome": ("waking", (55, 0, 415, 480), False, (0, 120), 260, (0.18, 0.30)),
    "guide": ("making_something", (95, 0, 415, 300), True, (48, 120), 240, (0.15, 0.45)),
    "thinking": ("working", (65, 20, 425, 380), False, (12, 96), 225, (0.20, 0.55)),
    "success": ("milestone_level_up", (45, 0, 445, 480), False, (0, 120), 235, (0.20, 0.45)),
    "error": ("idle", (65, 15, 405, 475), False, (100, 101), 245, (0.20, 0.40)),
    "imaging": ("making_something", (95, 0, 415, 300), False, (0, 120), 240, (0.20, 0.45)),
    "waiting": ("idle", (65, 15, 405, 475), False, (0, 84), 245, (0.20, 0.40)),
}
CLIP_OF = {
    "welcome": "login-wave",
    "guide": "guide-point",
    "thinking": "think-loop",
    "success": "image-done",
    "error": "error-sorry",
    "imaging": "imaging-work",
    "waiting": "idle-blink",
}
# 整段动作要播完才回到起始姿势（中途截断末尾姿势和首帧差太多，淡回会出重影），
# 这几段加速播放把时长压回 3 秒多
SPEED = {"welcome": 1.5, "success": 1.5, "imaging": 1.5}
# 功能页页首像用哪个状态的立绘
PAGES = {"gallery": "success", "channels": "guide", "usage": "thinking",
         "tokens": "waiting", "logs": "thinking", "settings": "welcome"}


def find_src(src_dir, key):
    names = sorted(os.listdir(src_dir))
    if key == "idle":
        cands = [n for n in names if n.endswith("-rgba.webm") and "attempt" in n
                 and not any(k in n for k in ("working", "making", "waking", "milestone"))]
    else:
        cands = [n for n in names if key in n and n.endswith("-rgba.webm")]
    if not cands:
        sys.exit(f"在 {src_dir} 里找不到 {key} 的透明视频（*-rgba.webm）")
    return os.path.join(src_dir, cands[0])


def decode(path):
    """整段解码成 RGBA 帧（480×480）。libvpx-vp9 才能读出透明通道。"""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", path,
         "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True, check=True).stdout
    n = len(raw) // (480 * 480 * 4)
    return np.frombuffer(raw[: n * 480 * 480 * 4], np.uint8).reshape(n, 480, 480, 4)


def premul(f):
    a = f.astype(np.float32)
    a[..., :3] *= a[..., 3:4] / 255
    return a


def unpremul(p):
    a = p[..., 3:4]
    out = p.copy()
    out[..., :3] = np.where(a > 0.5, p[..., :3] * 255 / np.maximum(a, 1e-3), 0)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def clip_frames(frames, box, flip, start, end, speed=1.0):
    """裁剪/镜像，24fps 抽到 20fps（speed>1 时加速），末尾交叉淡回首帧且最后一帧与首帧完全一致。"""
    x0, y0, x1, y1 = box
    sel = frames[start:end, y0:y1, x0:x1]
    if flip:
        sel = sel[:, :, ::-1]
    step = 24 / 20 * speed
    idx = [min(len(sel) - 1, round(i * step)) for i in range(max(1, int(len(sel) / step)))]
    out = [premul(sel[i]) for i in idx]
    fade = min(10, len(out) // 4)
    for j in range(fade):
        t = (j + 1) / fade
        out[-fade + j] = out[-fade + j] * (1 - t) + out[0] * t
    return [unpremul(f) for f in out]


def error_frames(still_rgba, seconds=2.6, fps=20):
    """出错状态没有现成视频：用低头帧做两次歉意点头（绕底部缩放 + 轻微歪头），首尾等于静态图。"""
    h, w = still_rgba.shape[:2]
    base = Image.fromarray(unpremul(premul(still_rgba)), "RGBA")
    frames = []
    n = int(seconds * fps)
    for i in range(n):
        t = i / (n - 1)
        d = (1 - math.cos(4 * math.pi * t)) / 2  # 两次点头
        env = math.sin(math.pi * t) ** 0.5
        sy = 1 - 0.022 * d * env
        tilt = 2.2 * env
        im = base.resize((w, max(1, round(h * sy))), Image.LANCZOS)
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(im, (0, h - im.height))
        canvas = canvas.rotate(tilt, resample=Image.BICUBIC, center=(w / 2, h * 0.92))
        frames.append(np.asarray(canvas))
    frames[0] = still_rgba
    frames[-1] = still_rgba
    return frames


def encode_clip(frames, path):
    # 舞台显示高最多约 340px，视频高封顶 430 就够 1.25 倍清晰度，再高只是白占体积
    h, w = frames[0].shape[:2]
    if h > 430:
        nw = round(w * 430 / h / 2) * 2
        frames = [np.asarray(Image.fromarray(f, "RGBA").resize((nw, 430), Image.LANCZOS)) for f in frames]
        h, w = 430, nw
    with tempfile.TemporaryDirectory() as td:
        for i, f in enumerate(frames):
            Image.fromarray(f, "RGBA").save(os.path.join(td, f"{i:04d}.png"))
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-framerate", "20", "-i", os.path.join(td, "%04d.png"),
             "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "38", "-row-mt", "1",
             "-deadline", "good", "-cpu-used", "3", "-auto-alt-ref", "0",
             "-metadata:s:v:0", "alpha_mode=1", "-an", path],
            check=True)
    print(f"  clip {os.path.basename(path)} {w}x{h} {len(frames)}帧 {os.path.getsize(path)//1024}KB")


def save_hashed(im, stem, fmt, quality):
    """存成 <stem>.<哈希8位>.<fmt>，返回哈希。先清掉同 stem 的旧文件。"""
    for old in os.listdir(os.path.dirname(stem) or "."):
        if old.startswith(os.path.basename(stem) + ".") and old.endswith("." + fmt):
            os.remove(os.path.join(os.path.dirname(stem), old))
    fd, tmp = tempfile.mkstemp(suffix="." + fmt, dir=os.path.dirname(stem) or ".")
    os.close(fd)
    if fmt == "webp":
        im.save(tmp, "WEBP", quality=quality, method=6)
    else:
        im.save(tmp, "AVIF", quality=quality)
    data = open(tmp, "rb").read()
    digest = hashlib.sha256(data).hexdigest()[:8]
    path = f"{stem}.{digest}.{fmt}"
    os.replace(tmp, path)
    return digest


def resized(im, height):
    w = round(im.width * height / im.height)
    return im.resize((w, height), Image.LANCZOS)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if not HAVE_AVIF:
        sys.exit("需要 pillow-heif 出 AVIF：pip install pillow-heif")
    src_dir = sys.argv[1]
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(CLIPS, exist_ok=True)
    cache = {}
    entry = {}
    stills = {}
    for mood, (key, box, flip, (start, end), head_x, (hx, hy)) in MOODS.items():
        if key not in cache:
            cache[key] = decode(find_src(src_dir, key))
        frames = clip_frames(cache[key], box, flip, start, end, SPEED.get(mood, 1.0))
        still = Image.fromarray(frames[0], "RGBA")
        stills[mood] = still
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        bx = (w - (head_x - x0)) / w if flip else (head_x - x0) / w
        # 立绘两档 + 头像两档
        f = ["", "", "", "", "", ""]
        a = ["", "", "", ""]
        for i, height in enumerate((430, 860)):
            suffix = "" if i == 0 else "-2x"
            im = resized(still, height)
            f[i] = save_hashed(im, os.path.join(OUT, f"{mood}{suffix}"), "webp", 80)
            a[i] = save_hashed(im, os.path.join(OUT, f"{mood}{suffix}"), "avif", 55)
        # 头像：以头为中心裁方图
        cx = bx * still.width
        side = min(still.width, round(still.height * 0.52))
        left = min(max(0, round(cx - side / 2)), still.width - side)
        face = still.crop((left, 0, left + side, side))
        for i, size in enumerate((64, 128)):
            suffix = "-avatar" if i == 0 else "-avatar-2x"
            f[4 + i] = save_hashed(face.resize((size, size), Image.LANCZOS),
                                   os.path.join(OUT, f"{mood}{suffix}"), "webp", 80)
        entry[mood] = {
            "ar": round(w / h, 4), "hx": hx, "hy": hy, "bx": round(bx, 4),
            "f": f, "a": a, "ty": 0.02, "bw": round(w / h, 4), "bc": round(bx, 4), "k": 1,
        }
        clip = error_frames(frames[0]) if mood == "error" else frames
        encode_clip(clip, os.path.join(CLIPS, f"{CLIP_OF[mood]}.webm"))
        print(f"{mood}: {w}x{h} ar={w/h:.3f} bx={bx:.3f}")
    # 衣柜缩略图（120×160 / 240×320，欢迎状态整张入画）
    thumb = []
    for i, (tw, th) in enumerate(((120, 160), (240, 320))):
        im = stills["welcome"].copy()
        im.thumbnail((tw, th), Image.LANCZOS)
        canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        canvas.alpha_composite(im, ((tw - im.width) // 2, th - im.height))
        suffix = "" if i == 0 else "-2x"
        thumb.append(save_hashed(canvas, os.path.join(WARDROBE, f"lapis{suffix}"), "webp", 80))
    entry["thumb"] = thumb + ["alpha"]
    # 功能页页首像（360 高）
    pages = {}
    for page, mood in PAGES.items():
        im = resized(stills[mood], 360)
        e = entry[mood]
        pages[page] = {
            "ar": e["ar"], "hx": e["hx"], "hy": e["hy"], "bx": e["bx"],
            "f": save_hashed(im, os.path.join(OUT, f"page-{page}"), "webp", 80),
            "a": save_hashed(im, os.path.join(OUT, f"page-{page}"), "avif", 55),
        }
    entry["pages"] = pages
    assets_path = os.path.join(ROOT, "lib/rinne-assets.json")
    assets = json.load(open(assets_path))
    assets["outfits"]["lapis"] = entry
    with open(assets_path, "w") as fh:
        json.dump(assets, fh, ensure_ascii=False, separators=(",", ":"))
        fh.write("\n")
    print("lib/rinne-assets.json 已更新（outfits.lapis）")


if __name__ == "__main__":
    main()
