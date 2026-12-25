#!/usr/bin/env python3
"""v3_5: 恢复婚纱头纱为正确半透明抠像（此前 fix_veil 把头纱整块去掉）。

方法: 源图 redesign/final/bridal/<mood>.webp 是白底原图，头纱在白底上
呈微灰面板（lum 比背景低约 8-30，褶皱/边缘更暗）。以背景亮度差提取
头纱面板（连通域+填洞+羽化），alpha 设为半透明 0.26-0.45（褶皱处略高），
RGB 近白 (250,248,245)，靠 alpha 透出背景——深底上是透亮的纱，不是白块/灰块。
面板用 ORB 仿射（源图->现立绘，特征点配准，内点 130-380）warp 到现立绘
画布，垫在现人物之下合成：人物/婚纱/捧花像素与几何完全不变（hs/face/
hx/hy/bx/ar 原样保留），手臂/裙身对头纱的遮挡关系正确。

用法: PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_veil_transparent.py preview|apply
preview 只出接触表到 /tmp/veil/；apply 写 public 素材 + lib/rinne-assets.json
（只更新文件哈希）并出 redesign/bridal-veil-v35.jpg（深底）、
bridal-veil-light-v35.jpg（浅底）、bridal-veil-color-v35.jpg（彩色底）。
不打包、不改 CLIP_VERSION、不重生成视频。
"""
import json, os, sys
import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_headsize as rh

ROOT = rh.ROOT
MOODS = rh.MOODS
SRC_DIR = os.path.expanduser("~/workspace/prism-project/redesign/final/bridal")
ASSETS = os.path.join(ROOT, "lib/rinne-assets.json")

# ORB 特征配准得到的源图(1600x1600) -> 现立绘(511x860) 全仿射（见文件头）
AFFINE = {
    "welcome":  [[0.5681, -0.0001, -183.2362], [-0.0068, 0.5438, -7.6705]],
    "guide":    [[0.5651, 0.0, -114.3621], [-0.0005, 0.5397, 11.1015]],
    "thinking": [[0.5676, 0.0006, -180.1334], [0.0004, 0.5408, -11.2344]],
    "success":  [[0.5355, -0.0001, -126.3012], [0.0001, 0.5355, 17.3072]],
    "error":    [[0.5878, -0.0009, -182.3496], [-0.0131, 0.5489, 8.8728]],
    "imaging":  [[0.5783, -0.0008, -181.8381], [-0.0046, 0.5461, -12.6372]],
    "waiting":  [[0.5674, -0.0002, -186.8917], [0.0006, 0.5469, -13.3658]],
}
# success 全仿射带异常剪切(0.0173)且内点更少，用相似变换


def smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def veil_layer(mood, cur_size, face_box_cur):
    """返回 warp 到现立绘画布的头纱 RGBA float 数组 (H,W,4)，alpha 0-1。"""
    src = np.asarray(Image.open(os.path.join(SRC_DIR, f"{mood}.webp")).convert("RGB")).astype(np.float32)
    H, W = src.shape[:2]
    lum = src.mean(-1)
    sat = src.max(-1) - src.min(-1)
    d = 253.0 - lum  # 与白底的亮度差：背景~0，纱面 8-30，褶皱/边缘更高
    ds = cv2.GaussianBlur(d, (0, 0), 2.0)
    # 纱面候选：微灰低饱和；皮肤/头发/捧花饱和或过暗，靠区域+连通域排除
    cand = smooth((ds - 3.5) / 7.0) * np.clip(1 - sat / 45, 0, 1)
    # 区域：脸心右侧、头顶到裙摆上部（源图坐标，脸心由仿射逆映射估算）
    M = np.array(AFFINE[mood], np.float64)
    Minv = cv2.invertAffineTransform(M)
    face_cx_cur = face_box_cur[0] + face_box_cur[2] / 2
    fcx_src = Minv[0, 0] * face_cx_cur + Minv[0, 1] * face_box_cur[1] + Minv[0, 2]
    ftop_src = Minv[1, 0] * face_cx_cur + Minv[1, 1] * face_box_cur[1] + Minv[1, 2]
    fw_src = face_box_cur[2] / M[0, 0]
    yy, xx = np.mgrid[0:H, 0:W]
    zone = (xx > fcx_src + 0.18 * fw_src) & (yy > ftop_src - 0.55 * fw_src) & (yy < 0.82 * H)
    mask = (cand > 0.35) & zone
    mask = ndimage.binary_closing(mask, iterations=6)
    mask = ndimage.binary_fill_holes(mask)
    # 只留与头侧相连的最大连通域（头纱面板），去掉捧花/手臂等孤岛
    lab, n = ndimage.label(mask)
    head_zone = zone & (yy < ftop_src + 2.4 * fw_src) & (xx < fcx_src + 2.2 * fw_src)
    sizes = ndimage.sum_labels(np.ones_like(lab), lab, np.arange(1, n + 1)) if n else []
    head_ids = set(np.unique(lab[head_zone & (lab > 0)]).tolist())
    # 头侧相连的 + 大块面板（success 举臂把纱面切成两块，都要留）；小孤岛丢弃
    keep_ids = [i + 1 for i, sz in enumerate(sizes) if sz > 15000 or (i + 1) in head_ids]
    panel = np.isin(lab, keep_ids)
    panel = ndimage.binary_fill_holes(panel)
    # 轮廓平滑：模糊后取 0.5 等值线，去掉纱边与拖尾交界处的台阶缺口
    panel = cv2.GaussianBlur(panel.astype(np.float32), (0, 0), 7.0) > 0.5
    panel = ndimage.binary_fill_holes(panel) & zone
    # 右缘逐行平滑：源图纱边在髋部有大尺度折角，均匀 alpha 下读作缺口；
    # 取每行最右点后沿 y 强平滑再重填（左侧全填，垫在人物下被遮挡，无碍）
    rows = np.where(panel.any(axis=1))[0]
    if len(rows):
        xr = np.array([np.where(panel[y])[0].max() for y in rows], np.float32)
        xr = ndimage.median_filter(xr, size=51, mode="nearest")
        xr = cv2.GaussianBlur(xr.reshape(-1, 1), (0, 0), 45).ravel()
        x_left = int(fcx_src + 0.18 * fw_src)
        panel2 = np.zeros_like(panel)
        for y, x_r in zip(rows, xr):
            panel2[y, x_left:int(round(x_r)) + 1] = True
        panel = panel2 & zone
    # 羽化边缘 + 褶皱调制 alpha
    edge = cv2.GaussianBlur(panel.astype(np.float32), (0, 0), 6.0)
    fold = cv2.GaussianBlur(np.clip((d - 9) / 34, 0, 1), (0, 0), 3.0)
    alpha = edge * (0.25 + 0.18 * fold)
    # 底部渐隐（纱尾并入拖尾处），避免面板在裙摆上留硬边
    alpha *= smooth((0.82 * H - yy) / (0.20 * H)) ** 0.8
    # 顶部渐入，避免头顶上方出现纱边光晕
    alpha *= smooth((yy - 0.02 * H) / (0.05 * H))
    rgb = np.zeros((H, W, 3), np.float32)
    base = np.array([250, 248, 245], np.float32)
    rgb[:] = base * (1 - 0.05 * fold[..., None])
    # 预乘后 warp，避免边缘 RGB 污染
    premul = np.dstack([rgb * alpha[..., None], alpha])
    warped = cv2.warpAffine(premul, M, cur_size, flags=cv2.INTER_LINEAR,
                            borderValue=(0, 0, 0, 0))
    wa = np.clip(warped[..., 3], 0, 1)
    wrgb = np.where(wa[..., None] > 1e-4, warped[..., :3] / np.maximum(wa[..., None], 1e-4), base)
    return np.dstack([np.clip(wrgb, 0, 255), wa]), panel


def composite(cur, mood):
    """头纱垫在现人物之下。返回新立绘 + 统计。"""
    e_face = rh.face_box(cur)
    cx = e_face[0] + e_face[2] / 2
    veil, panel = veil_layer(mood, cur.size, e_face)
    a = np.asarray(cur).astype(np.float32)
    ca = a[..., 3] / 255.0
    va = veil[..., 3]
    out_a = ca + va * (1 - ca)
    out_rgb = (a[..., :3] * ca[..., None] + veil[..., :3] * (va * (1 - ca))[..., None]) \
        / np.maximum(out_a[..., None], 1e-4)
    out = np.clip(np.dstack([out_rgb, out_a * 255]) + 0.5, 0, 255).astype(np.uint8)
    # 统计：现人物之外可见头纱的 alpha 分布
    vis = (ca < 0.05) & (va > 0.03)
    stats = {
        "panel_src_px": int(panel.sum()),
        "visible_veil_px": int(vis.sum()),
        "alpha_median": round(float(np.median(va[vis])), 3) if vis.any() else 0,
        "alpha_p90": round(float(np.percentile(va[vis], 90)), 3) if vis.any() else 0,
        "alpha_max": round(float(va[vis].max()), 3) if vis.any() else 0,
    }
    return Image.fromarray(out, "RGBA"), stats


def load_cur(assets, mood):
    e = assets["outfits"]["bridal"][mood]
    return Image.open(os.path.join(
        ROOT, "public/img/rinne/bridal", f"{mood}-2x.{e['f'][1]}.webp")).convert("RGBA")


def sheet(stills, bg, path, label_bg):
    tiles = []
    for mood in MOODS:
        t = stills[mood].copy()
        t.thumbnail((350, 450))
        canvas = Image.new("RGBA", (360, 480), bg + (255,))
        canvas.alpha_composite(t, ((360 - t.width) // 2, 480 - t.height))
        tiles.append(canvas)
    out = Image.new("RGBA", (360 * 4, 480 * 2), bg + (255,))
    d = ImageDraw.Draw(out)
    for i, t in enumerate(tiles):
        x, y = (i % 4) * 360, (i // 4) * 480
        out.alpha_composite(t, (x, y))
        d.text((x + 6, y + 4), MOODS[i], fill=(255, 0, 0))
    out.convert("RGB").save(path, quality=92)
    print("sheet", label_bg, path)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    old = json.loads(json.dumps(assets["outfits"]["bridal"]))
    stills, fbs = {}, {}
    for mood in MOODS:
        cur = load_cur(assets, mood)
        fbs[mood] = rh.face_box(cur)  # 几何以加纱前为准，保证头像/缩略/页首不变
        assert fbs[mood], mood
        stills[mood], stats = composite(cur, mood)
        print(mood, stats, "face_h", round(fbs[mood][3], 1), "hs", old[mood]["hs"], flush=True)
    if mode == "preview":
        os.makedirs("/tmp/veil", exist_ok=True)
        sheet(stills, (24, 24, 32), "/tmp/veil/preview-dark.jpg", "dark")
        sheet(stills, (238, 238, 242), "/tmp/veil/preview-light.jpg", "light")
        sheet(stills, (176, 48, 64), "/tmp/veil/preview-color.jpg", "color")
        return
    # apply：只更新文件哈希，几何字段原样保留
    out_dir = os.path.join(ROOT, "public/img/rinne/bridal")
    for mood in MOODS:
        still, e = stills[mood], assets["outfits"]["bridal"][mood]
        for i, h in enumerate((430, 860)):
            sfx = "" if i == 0 else "-2x"
            im = rh.resized_h(still, h)
            e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "webp", 80)
            e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"{mood}{sfx}"), "avif", 55)
        face = rh.avatar_crop(still, fbs[mood])
        for i, size in enumerate((64, 128)):
            e["f"][4 + i] = rh.save_hashed(
                face.resize((size, size), Image.LANCZOS),
                os.path.join(out_dir, f"{mood}-avatar{'' if i == 0 else '-2x'}"), "webp", 80)
        print("rebuild", mood, e["f"], e["a"], flush=True)
    thumb = []
    for i, (tw, th) in enumerate(((120, 160), (240, 320))):
        thumb.append(rh.save_hashed(
            rh.thumb_canvas(stills["welcome"], fbs["welcome"], tw, th),
            os.path.join(ROOT, "public/img/rinne/wardrobe",
                         f"bridal{'' if i == 0 else '-2x'}"), "webp", 80))
    assets["outfits"]["bridal"]["thumb"] = thumb
    for page, mood in rh.PAGES.items():
        im = rh.page_canvas(stills[mood], fbs[mood], crop_frac=0.55)
        pe = assets["outfits"]["bridal"]["pages"][page]
        # 页首画布宽与旧 ar 逐像素一致（检测脸高与建档时差 <1px 会差 2px 宽）：
        # 右侧补/裁透明边，人物尺度位置不动
        target_w = round(pe["ar"] * 360)
        if im.width != target_w:
            canvas = Image.new("RGBA", (target_w, 360), (0, 0, 0, 0))
            canvas.alpha_composite(im.crop((0, 0, min(im.width, target_w), 360)), (0, 0))
            im = canvas
        pe["f"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "webp", 80)
        pe["a"] = rh.save_hashed(im, os.path.join(out_dir, f"page-{page}"), "avif", 55)
        print("page", page, pe["f"], pe["a"], flush=True)
    # 几何不变自检
    for mood in MOODS:
        for k in ("hs", "face", "hx", "hy", "bx", "ar", "bw", "bc", "ty"):
            assert assets["outfits"]["bridal"][mood].get(k) == old[mood].get(k), (mood, k)
    json.dump(assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    base = os.path.expanduser("~/workspace/prism-project/redesign")
    sheet(stills, (24, 24, 32), os.path.join(base, "bridal-veil-v35.jpg"), "dark")
    sheet(stills, (238, 238, 242), os.path.join(base, "bridal-veil-light-v35.jpg"), "light")
    sheet(stills, (176, 48, 64), os.path.join(base, "bridal-veil-color-v35.jpg"), "color")
    print("assets updated; thumb", thumb)


if __name__ == "__main__":
    main()
