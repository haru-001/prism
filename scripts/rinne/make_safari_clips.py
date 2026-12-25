#!/usr/bin/env python3
"""
给每段透明 WebM 生成 Safari 用的动图 WebP 回退版（同目录、同名、.webp 后缀）。

Safari 对 VP9 透明通道支持不稳定，之前直接不播短视频、只显示静态立绘；
动图 WebP 带透明通道且 Safari 14+ 能播。回退版高 456（宽封顶 364 = 高×0.8，
与旧版 300 高/240 宽同比例）、preset picture、只播一遍（loop=1），
前端播完换回静态图、重播时重新加载。只有 Safari 会下载。

v3_8 降体积（v3_7 是 456px/15fps/q65，总约 30MB）：高度保持 456 不降
（大屏舞台 430–500px 高，降高度会糊），改降质量 q65→q50；bridal / gown
画布最宽、裙摆面积大、单段最占体积，这两套帧率 15→12fps（动作是单周期
慢摆，12fps 仍平滑），其余保持 15fps。实际总积以脚本输出为准。

同时把每段时长写进 lib/clip-durations.json，前端靠它知道动图播完的时机
（<img> 没有 ended 事件）。--outdir 试跑时不写 lib，只报体积。

用法：python3 scripts/rinne/make_safari_clips.py [--force] [--outdir DIR]
      （默认跳过比 WebM 新的 WebP；--outdir 把 WebP 写到别处试跑，不覆盖成品）
"""
import concurrent.futures
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CLIPS = os.path.join(ROOT, "public/img/rinne/clips")
HEIGHT = 456          # 回退图高度（>=430，大屏不糊）
QUALITY = 50          # v3_8：q65 -> q50
FPS = 15
# 画布宽、裙摆大的两套降帧率换体积；动作是慢摆，12fps 不抖
FPS_BY_OUTFIT = {"bridal": 12, "gown": 12}


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True, text=True, check=True).stdout.strip()
    return round(float(out), 2)


def convert(task):
    webm, outdir = task
    rel = os.path.relpath(webm, CLIPS)
    outfit = rel.split(os.sep)[0]
    fps = FPS_BY_OUTFIT.get(outfit, FPS)
    webp = os.path.join(outdir, rel[: -len(".webm")] + ".webp")
    os.makedirs(os.path.dirname(webp), exist_ok=True)
    if "--force" not in sys.argv and os.path.exists(webp) and os.path.getmtime(webp) >= os.path.getmtime(webm):
        return webp, False
    max_w = int(HEIGHT * 0.8)  # 364，宽封顶与高度同比例
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-c:v", "libvpx-vp9", "-i", webm,
         "-vf", f"fps={fps},scale=w='trunc(min({max_w},iw*{HEIGHT}/ih)/2)*2':h=-2",
         "-c:v", "libwebp_anim", "-lossless", "0",
         "-q:v", str(QUALITY), "-preset", "1", "-loop", "1", "-an", webp],
        check=True)
    return webp, True


def main():
    outdir = CLIPS
    if "--outdir" in sys.argv:
        outdir = os.path.abspath(sys.argv[sys.argv.index("--outdir") + 1])
    webms = sorted(glob.glob(os.path.join(CLIPS, "*", "*.webm")))
    durations = {}
    for webm in webms:
        rel = os.path.relpath(webm, CLIPS)[: -len(".webm")]
        durations[rel] = duration(webm)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for webp, made in ex.map(convert, [(w, outdir) for w in webms]):
            rel = os.path.relpath(webp, outdir)
            print(("生成 " if made else "跳过 ") + rel, f"{os.path.getsize(webp)//1024}KB")
    total = sum(os.path.getsize(os.path.join(outdir, os.path.relpath(w, CLIPS)[: -5] + ".webp")) for w in webms)
    if outdir == CLIPS:
        out = os.path.join(ROOT, "lib/clip-durations.json")
        with open(out, "w") as fh:
            json.dump(durations, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        print(f"共 {len(webms)} 段，WebP 回退版总计 {total/1e6:.1f}MB，时长已写入 lib/clip-durations.json")
    else:
        print(f"试跑 {len(webms)} 段 -> {outdir}，WebP 总计 {total/1e6:.1f}MB（未写 lib/clip-durations.json）")


if __name__ == "__main__":
    main()
