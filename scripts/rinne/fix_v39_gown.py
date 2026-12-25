#!/usr/bin/env python3
"""v3_9 gown thinking 小腿修复。

问题（v3_8 遗留）：小腿左侧白条 + 直线切边。成因是 fix_v38 清除后鞋碎片时
用矩形 frag[715:845,103:128] 把后腿整片清掉，只剩 x>=128 的后腿肤色残条，
其左缘是矩形直边（白条），裙片右缘也被切成 x=102 直线，另有黑色鞋跟碎片
残留在踝后。其他六个状态都有完整的后腿+后脚，唯独 thinking 缺失。

修复（局部像素修复，恢复源图设计，不改几何）：
1. 按源图（redesign/final/gown/thinking.webp，ORB 仿射 warp 回现画布，
   同 fix_v38 的 AFFINE）多边形恢复阴影中的后腿：小腿、脚踝带、后脚、
   趾带，颜色取源图（暗一号的阴影肤色，不是白条）；多边形左右缘都随
   小腿/裙片曲线走，羽化 1.2px，无直边。白条与黑碎片被完整覆盖。
2. 亮片裙不透明：裙片区（左片 x<106、右片 x>168，y>500）源图为暗色
   亮片（lum<215，含亮片高光）且现 alpha>40（本就是人物像素、不是片间空隙）的像素，
   alpha 补满到 250、低 alpha 处颜色向源图靠拢；再跑一遍封闭小洞回填。
   深/浅/红底都不再透出白点/灰雾。
几何不变量：画布/ar/bx/hx/hy/hs/face 全部不变，只更新文件哈希。
重建：gown thinking 舞台图 430/860 webp+avif + page-usage（thinking 页首）。
头像裁切区在缺陷以上，不动；缩略图是 welcome，不动。

用法: PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/fix_v39_gown.py preview|apply
preview 只出图到 /tmp/gownfix/v39/；apply 先备份到 ../backup-v39-pre-gown/
再写 public 素材 + lib/rinne-assets.json（只改 gown thinking/usage 哈希）。
视频不在本脚本：make_motion_clip.py gown/think-loop + Safari 回退单独重生成。
"""
import json, os, shutil, sys
import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_headsize as rh
from fix_v36 import feather, load_still, lum_sat, poly_mask
from fix_v38 import fill_alpha_holes, warp_src_rgb

ROOT = rh.ROOT
ASSETS = os.path.join(ROOT, "lib/rinne-assets.json")
PREVIEW = "/tmp/gownfix/v39"

# 后腿可见区多边形（现画布坐标，262x860）：左缘贴裙片右缘曲线，
# 右缘贴前小腿左缘曲线，下端收进后脚趾带（y~838，与前脚底基线一致）。
REAR_LEG_POLY = [
    (112, 608), (122, 618), (128, 645), (132, 685), (134, 730),
    (134, 775), (132, 812), (127, 833), (117, 833), (107, 824),
    (104, 785), (103, 730), (104, 675), (107, 632),
]


def fix_gown_thinking(still):
    cur = np.asarray(still).astype(np.float32)
    src = warp_src_rgb("gown", "thinking", still.size)
    rgb, al = cur[..., :3].copy(), cur[..., 3].copy()

    # 1) 后腿恢复：源图色 + 不透明，羽化边缘（预乘混合，避免边缘泛白）
    m = feather(poly_mask(al.shape, [REAR_LEG_POLY]), 1.2)
    prem_cur = np.dstack([rgb * (al[..., None] / 255), al])
    prem_src = np.dstack([src, np.full(al.shape, 255.0, np.float32)])
    p = prem_cur * (1 - m[..., None]) + prem_src * m[..., None]
    al = np.clip(p[..., 3], 0, 255)
    rgb = np.where(al[..., None] > 1,
                   p[..., :3] / np.maximum(al[..., None] / 255, 1e-4), 0)
    leg_px = int((m > 0.5).sum())

    # 2) 亮片裙不透明：裙片暗色区 alpha 补满（alpha>40 才补，不填片间空隙）
    lum, _sat = lum_sat(src)
    yy, xx = np.mgrid[0:al.shape[0], 0:al.shape[1]]
    panels = (yy > 500) & ((xx < 106) | (xx > 168))
    # lum<215：含亮片高光（暗区 lum<130 之外），源图白底 lum~250 不会被填进来
    skirt = panels & (lum < 215) & (al > 40)
    skirt_f = feather(skirt, 1.0)
    low = skirt & (al < 200)
    rgb = rgb * (1 - (skirt_f * 0.85)[..., None]) + src * (skirt_f * 0.85)[..., None]
    al = np.maximum(al, skirt_f * 250)
    opaque_px = int(low.sum())

    out = np.clip(np.dstack([rgb, al]), 0, 255)
    out, holes = fill_alpha_holes(out, src)
    return Image.fromarray(out.astype(np.uint8), "RGBA"), {
        "rear_leg_px": leg_px, "skirt_opaque_px": opaque_px, "hole_px": holes}


def sheets(before, after, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for bgname, bg in [("dark", (24, 24, 32, 255)), ("light", (238, 238, 242, 255)),
                       ("red", (190, 30, 40, 255))]:
        sheet = Image.new("RGB", (262 * 2, 470), (0, 0, 0))
        d = ImageDraw.Draw(sheet)
        for i, (label, im) in enumerate([("before", before), ("after", after)]):
            c = Image.new("RGBA", im.size, bg)
            c.alpha_composite(im)
            sheet.paste(c.convert("RGB").crop((0, 430, 262, 860)), (i * 262, 40))
            d.text((i * 262 + 6, 10), label, fill=(255, 80, 80))
        sheet = sheet.resize((sheet.width * 2, sheet.height * 2), Image.NEAREST)
        sheet.save(os.path.join(out_dir, f"gown-thinking-calf-{bgname}.jpg"), quality=95)
        # 全身
        full = Image.new("RGB", (262 * 2, 900), (0, 0, 0))
        d = ImageDraw.Draw(full)
        for i, (label, im) in enumerate([("before", before), ("after", after)]):
            c = Image.new("RGBA", im.size, bg)
            c.alpha_composite(im)
            full.paste(c.convert("RGB"), (i * 262, 40))
            d.text((i * 262 + 6, 10), label, fill=(255, 80, 80))
        full.save(os.path.join(out_dir, f"gown-thinking-full-{bgname}.jpg"), quality=92)
    after.save(os.path.join(out_dir, "gown-thinking-after.png"))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    assets = json.load(open(ASSETS))
    still = load_still(assets, "gown", "thinking")
    fixed, stats = fix_gown_thinking(still)
    assert fixed.size == still.size
    print("gown thinking", stats, flush=True)
    sheets(still, fixed, PREVIEW)
    if mode == "preview":
        print("preview ->", PREVIEW)
        return

    backup = os.path.expanduser("~/workspace/prism-project/backup-v39-pre-gown")
    if not os.path.exists(backup):
        os.makedirs(os.path.join(backup, "gown"))
        shutil.copy2(ASSETS, os.path.join(backup, "rinne-assets.json"))
        for f in os.listdir(os.path.join(ROOT, "public/img/rinne/gown")):
            if f.startswith(("thinking", "page-usage")):
                shutil.copy2(os.path.join(ROOT, "public/img/rinne/gown", f),
                             os.path.join(backup, "gown", f))
        print("backup ->", backup)

    out_dir = os.path.join(ROOT, "public/img/rinne/gown")
    e = assets["outfits"]["gown"]["thinking"]
    for i, h in enumerate((430, 860)):
        sfx = "" if i == 0 else "-2x"
        im = rh.resized_h(fixed, h)
        e["f"][i] = rh.save_hashed(im, os.path.join(out_dir, f"thinking{sfx}"), "webp", 80)
        e["a"][i] = rh.save_hashed(im, os.path.join(out_dir, f"thinking{sfx}"), "avif", 55)
    print("stage gown thinking", e["f"][:2], e["a"][:2], flush=True)

    # 页首 usage = thinking
    fb = rh.face_box(fixed)
    assert fb, "gown/thinking 量不到脸"
    im = rh.page_canvas(fixed, fb, crop_frac=0.55)
    pe = assets["outfits"]["gown"]["pages"]["usage"]
    target_w = round(pe["ar"] * 360)
    if im.width != target_w:
        canvas = Image.new("RGBA", (target_w, 360), (0, 0, 0, 0))
        canvas.alpha_composite(im.crop((0, 0, min(im.width, target_w), 360)), (0, 0))
        im = canvas
    pe["f"] = rh.save_hashed(im, os.path.join(out_dir, "page-usage"), "webp", 80)
    pe["a"] = rh.save_hashed(im, os.path.join(out_dir, "page-usage"), "avif", 55)
    print("page gown usage", pe["f"], pe["a"], flush=True)

    # 写回前重读，只 patch 本任务的哈希键，避免覆盖并行任务对其他服装的更新
    fresh_assets = json.load(open(ASSETS))
    fe = fresh_assets["outfits"]["gown"]["thinking"]
    fe["f"][:2], fe["a"][:2] = e["f"][:2], e["a"][:2]
    fpe = fresh_assets["outfits"]["gown"]["pages"]["usage"]
    fpe["f"], fpe["a"] = pe["f"], pe["a"]
    json.dump(fresh_assets, open(ASSETS, "w"), ensure_ascii=False, separators=(",", ":"))
    open(ASSETS, "a").write("\n")
    print("apply done")


if __name__ == "__main__":
    main()
