#!/usr/bin/env python3
"""
给每段透明 WebM 生成 Safari 用的动图 WebP 回退版（同目录、同名、.webp 后缀）。

Safari 对 VP9 透明通道支持不稳定，之前直接不播短视频、只显示静态立绘；
动图 WebP 带透明通道且 Safari 14+ 能播。回退版高 456（宽封顶 364 = 高×0.8，与旧版
300 高/240 宽同比例）、15fps、q65、preset picture、只播一遍（loop=1），
前端播完换回静态图、重播时重新加载。只有 Safari 会下载。
v3_6 从 300px/12fps/q60 提高清晰度：实测 480px/15fps/q65 全 70 段约 37.7MB，
超过约 35MB 的总回退目标，故取 456px（约 480 的 95%）+ preset picture 守住上限，
实际总积以脚本输出为准。

同时把每段时长写进 lib/clip-durations.json，前端靠它知道动图播完的时机
（<img> 没有 ended 事件）。

用法：python3 scripts/rinne/make_safari_clips.py [--force]   （默认跳过比 WebM 新的 WebP）
"""
import concurrent.futures
import glob
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CLIPS = os.path.join(ROOT, "public/img/rinne/clips")


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True, text=True, check=True).stdout.strip()
    return round(float(out), 2)


def convert(webm):
    webp = webm[: -len(".webm")] + ".webp"
    if "--force" not in sys.argv and os.path.exists(webp) and os.path.getmtime(webp) >= os.path.getmtime(webm):
        return webp, False
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-c:v", "libvpx-vp9", "-i", webm,
         "-vf", "fps=15,scale=w='trunc(min(364,iw*456/ih)/2)*2':h=-2", "-c:v", "libwebp_anim", "-lossless", "0",
         "-q:v", "65", "-preset", "1", "-loop", "1", "-an", webp],
        check=True)
    return webp, True


def main():
    webms = sorted(glob.glob(os.path.join(CLIPS, "*", "*.webm")))
    durations = {}
    for webm in webms:
        rel = os.path.relpath(webm, CLIPS)[: -len(".webm")]
        durations[rel] = duration(webm)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for webp, made in ex.map(convert, webms):
            rel = os.path.relpath(webp, CLIPS)
            print(("生成 " if made else "跳过 ") + rel, f"{os.path.getsize(webp)//1024}KB")
    out = os.path.join(ROOT, "lib/clip-durations.json")
    with open(out, "w") as fh:
        json.dump(durations, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    total = sum(os.path.getsize(p[: -5] + ".webp") for p in webms)
    print(f"共 {len(webms)} 段，WebP 回退版总计 {total/1e6:.1f}MB，时长已写入 lib/clip-durations.json")


if __name__ == "__main__":
    main()
