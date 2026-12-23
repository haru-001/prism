#!/usr/bin/env python3
"""Lapis 七段透明 WebM 逐帧强力去白边后重编码（原尺寸/帧率）。
用法: PYTHONPATH=~/workspace/prism-project/.pylibs:~/workspace/prism-project/pylibs \
      python3 scripts/rinne/clean_lapis_clips.py"""
import glob, os, shutil, subprocess, sys, tempfile
import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))
from rebuild_headsize import clean

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def fps_of(f):
    r = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", f]).decode().strip()
    a, b = r.split("/")
    return float(a) / float(b)


def main():
    for f in sorted(glob.glob(os.path.join(ROOT, "public/img/rinne/clips/lapis/*.webm"))):
        fps = fps_of(f)
        with tempfile.TemporaryDirectory() as td:
            subprocess.check_call(["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", f,
                                   "-pix_fmt", "rgba", os.path.join(td, "f_%04d.png")])
            frames = sorted(glob.glob(os.path.join(td, "f_*.png")))
            for p in frames:
                arr = np.array(Image.open(p).convert("RGBA"))
                # 视频高 430 左右，内缩 1px + 灰白残留压 alpha
                Image.fromarray(clean(arr, erode=1, choke=14)).save(p)
            tmp = os.path.join(td, "out.webm")
            subprocess.check_call(
                ["ffmpeg", "-v", "error", "-y", "-framerate", f"{fps:g}",
                 "-i", os.path.join(td, "f_%04d.png"), "-c:v", "libvpx-vp9",
                 "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "34", "-row-mt", "1",
                 "-auto-alt-ref", "0", "-metadata:s:v:0", "alpha_mode=1", tmp])
            before = os.path.getsize(f)
            shutil.move(tmp, f)
        print(os.path.basename(f), len(frames), "frames", before, "->", os.path.getsize(f), flush=True)


if __name__ == "__main__":
    main()
