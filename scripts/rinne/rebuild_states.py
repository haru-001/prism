#!/usr/bin/env python3
"""v2_13: 重建指定状态立绘(源图已更新),几何对齐旧状态:脸高/脚底/画布宽不变,
其余状态原样保留,hs 等元数据保持 v2_12 对齐值,只更新文件哈希。
用法: U2NET_HOME=~/workspace/prism-project/u2net \
  PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
  python3 scripts/rinne/rebuild_states.py suit:thinking gown:waiting ...
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image
import rebuild_headsize as rh

ROOT, MOODS = rh.ROOT, rh.MOODS
FEET_Y = 852


def new_still(outfit, mood, old_e):
    src_dir = rh.LAPIS_SRC if outfit == "lapis" else os.path.join(rh.SRC, outfit)
    still = rh.resized_h(rh.cutout(os.path.join(src_dir, f"{mood}.webp")), 860)
    fb = rh.face_box(still)
    assert fb, f"{outfit}/{mood} 量不到脸"
    u = old_e["face"] / fb[3]
    im = still.resize((round(still.width * u), round(still.height * u)), Image.LANCZOS)
    a = np.asarray(im)[..., 3]
    ys = np.where(a > 20)[0]
    old_w = round(old_e["ar"] * 860)
    canvas = Image.new("RGBA", (old_w, 860), (0, 0, 0, 0))
    x = round(old_e["bx"] * old_w - (fb[0] + fb[2] / 2) * u)
    canvas.alpha_composite(im, (x, round(FEET_Y - ys.max())))
    print(f"{outfit}/{mood}: face {fb[3]:.1f}->{fb[3]*u:.1f} (目标 {old_e['face']}) u={u:.3f}")
    return canvas


def main():
    targets = {}
    for arg in sys.argv[1:]:
        outfit, mood = arg.split(":")
        targets.setdefault(outfit, []).append(mood)
    assets_path = os.path.join(ROOT, "lib/rinne-assets.json")
    assets = json.load(open(assets_path))
    for outfit, moods in targets.items():
        old = json.loads(json.dumps(assets["outfits"][outfit]))
        stills = {}
        for mood in MOODS:
            if mood in moods:
                stills[mood] = new_still(outfit, mood, old[mood])
            else:
                e = old[mood]
                stills[mood] = Image.open(os.path.join(
                    ROOT, "public/img/rinne", outfit,
                    f"{mood}-2x.{e['f'][1]}.webp")).convert("RGBA")
        rh.build_outfit(outfit, stills, assets)
        for mood in MOODS:
            for k in ("hs", "face", "hx", "hy", "bx", "ar", "bw", "bc"):
                if k in old[mood]:
                    assets["outfits"][outfit][mood][k] = old[mood][k]
        for page in assets["outfits"][outfit]["pages"]:
            assets["outfits"][outfit]["pages"][page]["ar"] = old["pages"][page]["ar"]
        json.dump(assets, open(assets_path, "w"), ensure_ascii=False, separators=(",", ":"))
        print(outfit, "done", moods)
    open(assets_path, "a").write("\n")


if __name__ == "__main__":
    main()
