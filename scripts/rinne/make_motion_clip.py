#!/usr/bin/env python3
"""
不依赖视频模型的短视频：用静态立绘做全身动作形变，首尾完全等于静态图，叠在立绘上播放无缝。
七个状态全部用这个方法生成，不用 AI 视频——AI 视频里脸、手、头发会逐帧变形（穿模），
立绘形变则不会。（make_clip.py / fix_ai_clip.py 是旧的 AI 视频流程，保留备查，不再用。）

v3_5 动作大幅差异化（用户反馈：没感觉动、动作太相似；v3_4 实测 welcome 头部横移只有
3–12px、下摆≈0.5px，下半身基本冻结）。真差异不只是参数缩放，新增五条形变通道：
- 裙摆/下摆摇曳 skirt：下半身横向行波（相位随高度下行），礼服/旗袍/婚纱/冬裙/风衣强，
  短裤/长裤弱且在腿部收掉，不弯腿
- 扭腰 hip：腰部上下反相的 S 形横移（tanh 剖面），旗袍最强
- 转身感 turn：横向缩放 sx 模拟转身（头部权重减半，脸不明显变窄）+ 大重心移，风衣最强
- 捧花/抱臂圆周 orbit：上半身小幅圆周平移，婚纱（捧花轻晃）/冬日（抱臂轻晃）/居家强
- 弹跳压缩 squash：全身绕脚底竖向拉伸/落地压缩 + 横向微胀，夏季/运动最强
再叠加原有 lean/tilt/arm/nod/shift/hop/sy 并整体放大（lean≤9.5°、tilt≤11°、
hop≤0.046 人物高，约为 v3_4 的 2–3 倍）。每套有标志性动作组合，状态签名拉开：
职业=点头+手势拍点、礼服=裙摆行波+优雅侧倾、夏季=弹跳+挥手、居家=伸懒腰(sy 大拉伸)+
慵懒摇摆、风衣=转身+重心大移、旗袍=扭腰+裙摆、婚纱=捧花圆周+裙摆慢波、运动=高跳+
落地压缩、冬日=抱臂左右摇摆、lapis=大幅歪头+挥手。

画布边距：立绘左右只留约 7px，大动作必然裁手/裁裙摆。v3_5 只给视频画布加透明边距
（左右各 PAD_X、顶部 PAD_TOP，按立绘画布高比例），立绘文件和 assets meta 不动；
前端 RinneClip.tsx 按同样比例放大视频层，人物显示大小/位置与立绘完全一致，
动作峰值时手/裙摆可以探出立绘框外一点（舞台是透明底，不裁切；半身档窗口内裁切）。
改 PAD 比例必须同步改 components/rinne/RinneClip.tsx 的 CLIP_PAD_X / CLIP_PAD_TOP。

v3_6：抬手掩膜下沿收到腰以上并拉宽过渡（见 render 第 6 步注释），修 guide 状态
髋部衣物被剪切折叠出的黑块/黑洞；bridal 立绘画布收窄后按新 ar/bx 重生成七段。

- 分辨率和 2x 立绘一致（人物高 860），高分屏上播放时不会比静态图糊
- 缩放/旋转都在预乘 alpha 下做，发梢边缘不出白边
- 每段自动把角度收到不会被画布（含边距）裁边的范围，k<1 会在输出里报出来

用法：python3 scripts/rinne/make_motion_clip.py [--jobs N] [--outdir DIR] [outfit ...]
      （不填就做全部十套；outfit 也可以写 outfit/clip 只做一段）
"""
import argparse, hashlib, json, math, os, subprocess, sys

import cv2
import numpy as np
from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FH = 860  # 人物本身的高度：动作幅度/支点都按人物算，边距只给动作留空间
FPS = 20
OUTFITS = ["suit", "gown", "summer", "home", "trench", "qipao", "bridal", "sport", "winter", "lapis"]
# clip -> (mood, 秒数)
CLIPS = {"login-wave": ("welcome", 2.6), "guide-point": ("guide", 2.6), "think-loop": ("thinking", 3.2), "image-done": ("success", 2.6), "error-sorry": ("error", 2.4), "imaging-work": ("imaging", 2.6), "idle-blink": ("waiting", 3.0)}
WAIST = 0.47  # 腰（上半身支点）在画布高度上的位置
BAND = 0.07  # 上下半身过渡带（占画布高度）
PAD_X_FRAC = 0.06    # 视频画布左右透明边距（占立绘画布高），与 RinneClip.tsx 同步
PAD_TOP_FRAC = 0.045  # 视频画布顶部透明边距（占立绘画布高），与 RinneClip.tsx 同步


def bump(t):  # 0→1→0，两端速度为 0
    return (1 - math.cos(2 * math.pi * t)) / 2


def ease_ends(t, w=0.12):
    """首尾各 12% 时长内把动作幅度平滑收到 0：从静态图起步、回到静态图时速度为 0，不会“咯噔”一下"""
    return float(smooth(min(t, 1 - t) / w))


def wave(t, n, e, phase=0.0):  # n 个来回的正弦，首尾收到 0（phase 只挪中间节奏，首尾仍为 0）
    return math.sin(2 * math.pi * n * t + phase) * e


# 每套服装的性格档案。amp 总幅度、tempo 节奏（拍子数取整缩放）、原有通道权重、
# hops 庆祝跳跃次数，以及 v3_5 新通道权重：
# skirt 裙摆行波（skirt_hem 裙摆下沿位置、skirt_taper 裙摆以下收掉的程度，防弯腿）、
# hip 扭腰、turn 转身 sx、orbit 上半身圆周、bounce 弹跳压缩。
PROFILES = {
    #          amp   tempo lean tilt arm  hop  nod  shift sy   hops skirt hem  taper hip  turn orbit bounce
    "suit":   dict(amp=0.82, tempo=0.90, lean=0.75, tilt=0.70, arm=0.85, hop=0.65, nod=1.50, shift=0.75, sy=0.85, hops=1, skirt=0.45, skirt_hem=0.66, skirt_taper=0.55, hip=0.45, turn=0.20, orbit=0.25, bounce=0.30),
    "gown":   dict(amp=0.95, tempo=0.75, lean=1.20, tilt=1.05, arm=0.90, hop=0.35, nod=0.80, shift=1.15, sy=1.00, hops=1, skirt=1.00, skirt_hem=0.98, skirt_taper=0.00, hip=0.80, turn=0.45, orbit=0.60, bounce=0.15),
    "summer": dict(amp=1.25, tempo=1.30, lean=1.10, tilt=1.10, arm=1.30, hop=1.45, nod=1.05, shift=1.20, sy=1.05, hops=3, skirt=0.30, skirt_hem=0.56, skirt_taper=0.85, hip=0.70, turn=0.35, orbit=0.40, bounce=1.00),
    "home":   dict(amp=0.90, tempo=0.70, lean=1.15, tilt=1.20, arm=0.80, hop=0.30, nod=0.85, shift=0.95, sy=1.50, hops=1, skirt=0.35, skirt_hem=0.57, skirt_taper=0.85, hip=0.55, turn=0.25, orbit=0.70, bounce=0.25),
    "trench": dict(amp=1.10, tempo=1.05, lean=1.25, tilt=0.85, arm=1.10, hop=0.85, nod=0.90, shift=1.50, sy=0.95, hops=2, skirt=0.85, skirt_hem=0.72, skirt_taper=0.40, hip=0.60, turn=1.00, orbit=0.35, bounce=0.50),
    "qipao":  dict(amp=1.00, tempo=0.90, lean=1.30, tilt=1.20, arm=1.00, hop=0.40, nod=0.95, shift=1.25, sy=1.05, hops=1, skirt=0.90, skirt_hem=0.70, skirt_taper=0.30, hip=1.30, turn=0.50, orbit=0.55, bounce=0.20),
    "bridal": dict(amp=0.80, tempo=0.70, lean=0.90, tilt=1.10, arm=0.80, hop=0.25, nod=1.10, shift=0.80, sy=0.90, hops=1, skirt=1.00, skirt_hem=0.98, skirt_taper=0.00, hip=0.55, turn=0.35, orbit=1.00, bounce=0.10),
    "sport":  dict(amp=1.35, tempo=1.40, lean=1.15, tilt=0.95, arm=1.35, hop=1.65, nod=1.10, shift=1.25, sy=1.10, hops=3, skirt=0.65, skirt_hem=0.57, skirt_taper=0.80, hip=0.75, turn=0.40, orbit=0.40, bounce=1.15),
    "winter": dict(amp=0.92, tempo=0.80, lean=1.05, tilt=1.20, arm=0.85, hop=0.75, nod=1.00, shift=1.00, sy=1.30, hops=1, skirt=0.75, skirt_hem=0.64, skirt_taper=0.70, hip=0.60, turn=0.30, orbit=0.85, bounce=0.35),
    "lapis":  dict(amp=1.08, tempo=1.00, lean=1.05, tilt=1.35, arm=1.20, hop=0.95, nod=1.05, shift=1.10, sy=1.05, hops=2, skirt=0.20, skirt_hem=0.58, skirt_taper=0.90, hip=0.60, turn=0.45, orbit=0.60, bounce=0.65),
}


def seed_jitter(outfit, mood):
    """outfit+mood 固定种子微差：每段幅度 ±6%、相位错开、歪头/侧倾带一点不对称，
    同套不同状态、不同套同状态都不会完全同步；种子固定，重跑结果可复现。
    v3_5 标志性动作本身差异已经很大，微差比 v3_4 收小，免得冲淡签名。"""
    h = hashlib.md5(f"{outfit}/{mood}".encode()).digest()
    u = [b / 255.0 for b in h[:8]]
    return dict(
        amp=0.94 + 0.12 * u[0],
        lean=0.92 + 0.16 * u[1],
        tilt=0.92 + 0.16 * u[2],
        arm=0.92 + 0.16 * u[3],
        phase=(u[4] - 0.5) * 1.2,          # 正弦相位 ±0.6 rad
        asym=(u[5] - 0.5) * 1.4,           # 侧倾不对称（度，乘 bump）
        tilt_bias=(u[6] - 0.5) * 1.2,      # 歪头偏置（度，乘 bump）
        tempo_jitter=0.94 + 0.12 * u[7],
    )


def beats(t, n):  # n 次 0→1→0 的拍子
    return (1 - math.cos(2 * math.pi * n * t)) / 2


def motion(mood, t, side, outfit="lapis"):
    """动作参数。角度为度（正值逆时针，side=手伸出方向）；shift/hop/nod/hip/orbit/skirt
    为人物高 FH 的比例；sy 竖向缩放；turn 横向缩放的收窄量（sx=1-turn）；
    squash 全身绕脚底的竖向拉伸量（正=腾空拉伸，负=落地压缩）。
    skirt_s/skirt_c 是裙摆行波的正弦/余弦分量（渲染时按高度拼行波相位），
    orbit_x/orbit_y 是上半身圆周平移。
    状态签名 × 服装性格档案 × outfit+mood 固定种子微差。所有通道首尾都收到 0，
    首尾帧与立绘完全一致；时长不变。"""
    p = PROFILES.get(outfit, PROFILES["lapis"])
    j = seed_jitter(outfit, mood)
    tempo = p["tempo"] * j["tempo_jitter"]
    def n(x):  # 拍子数按节奏取整（整数保证首尾归零）：慢的套 1-2 拍，活泼的套 3-5 拍
        return max(1, int(x * tempo + 0.5))
    b, e = bump(t), ease_ends(t)
    ph = j["phase"]
    m = dict(lean=0.0, tilt=0.0, nod=0.0, arm=0.0, shift=0.0, hop=0.0, sy=1 + 0.016 * b,
             hip=0.0, turn=0.0, orbit_x=0.0, orbit_y=0.0, squash=0.0,
             skirt_amp=0.0, skirt_cycles=1, orbit_amp=0.0, orbit_cycles=1)
    if mood == "welcome":  # 挥手：大幅摆臂 + 左右摇摆 + 标志通道全开
        hops_w = n(2)
        m.update(lean=3.2 * side * b + 2.2 * wave(t, n(2), e, ph), tilt=6.5 * side * b,
                 arm=(5.5 * b + 6.0 * wave(t, n(3), e, ph)) * side,
                 shift=0.014 * wave(t, 1, e, ph), nod=0.010 * beats(t, n(3)) * e,
                 hop=0.013 * abs(math.sin(math.pi * hops_w * t)) * e,
                 hip=0.011 * wave(t, n(2), e, ph + 1.2), turn=0.09 * b,
                 skirt_amp=0.020, skirt_cycles=n(2), orbit_amp=0.014, orbit_cycles=1,
                 squash=0.016 * math.sin(2 * math.pi * hops_w * t) * e, sy=1 + 0.020 * b)
    elif mood == "guide":  # 身体朝手的方向大倾、重心压过去、抬手连点三下；风衣转身指路
        m.update(lean=6.5 * side * b, tilt=4.5 * side * b,
                 arm=(8.0 * b + 4.5 * beats(t, n(3)) * b) * side,
                 nod=0.014 * beats(t, n(3)) * b, shift=0.020 * side * b,
                 hop=0.012 * b, hip=0.008 * wave(t, n(2), e, ph), turn=0.11 * b,
                 skirt_amp=0.014, skirt_cycles=n(2), orbit_amp=0.008, orbit_cycles=1,
                 squash=0.015 * math.sin(2 * math.pi * t) * e, sy=1 + 0.018 * b)
    elif mood == "thinking":  # 大歪头保持 + 缓慢左右晃 + 扭腰/裙摆慢波；运动/夏季原地小弹跳
        m.update(lean=2.6 * wave(t, 1, e, ph),
                 tilt=8.5 * math.sin(math.pi * t) ** 2 * side + 2.5 * wave(t, n(2), e, ph),
                 shift=0.016 * wave(t, 1, e, ph + 0.7), nod=0.009 * beats(t, n(3)) * e,
                 arm=2.5 * side * b, hop=0.008 * abs(math.sin(math.pi * n(3) * t)) * e,
                 hip=0.010 * wave(t, 1, e, ph + 1.2), turn=0.07 * b,
                 skirt_amp=0.012, skirt_cycles=1, orbit_amp=0.010, orbit_cycles=1,
                 squash=0.022 * math.sin(2 * math.pi * n(3) * t) * e, sy=1 + 0.022 * b)
    elif mood == "success":  # 庆祝：跳跃+落地压缩（夏季/运动 3 下）、裙摆旋波、转身收窄
        hops = p["hops"]
        air = max(0.0, math.sin(2 * math.pi * hops * t)) * e
        m.update(lean=2.5 * side * b + 2.0 * wave(t, n(2), e, ph),
                 tilt=5.5 * side * b + 2.0 * wave(t, n(2), e, ph + 0.8),
                 arm=(7.0 * b + 5.0 * wave(t, n(3), e, ph)) * side,
                 hop=0.026 * air, nod=0.012 * beats(t, n(2)) * e,
                 shift=0.016 * wave(t, 1, e, ph), hip=0.014 * wave(t, n(3), e, ph + 1.2),
                 turn=0.10 * beats(t, n(2)) * e, skirt_amp=0.026, skirt_cycles=n(3),
                 orbit_amp=0.012, orbit_cycles=n(2),
                 squash=0.030 * math.sin(2 * math.pi * hops * t) * e,
                 sy=1 + 0.030 * b + 0.015 * air)
    elif mood == "error":  # 鞠躬缩肩、连连点头道歉、裙摆收势
        d = beats(t, n(3))
        m.update(lean=1.5 * side * d + 2.0 * wave(t, 1, e, ph), tilt=6.0 * side * b,
                 nod=0.024 * d, sy=1 - 0.038 * d, shift=0.010 * side * b, arm=3.0 * side * d,
                 hip=0.006 * wave(t, n(2), e, ph), turn=0.04 * b,
                 skirt_amp=0.010 * (1 - 0.4 * t), skirt_cycles=n(2), squash=-0.012 * d,
                 orbit_amp=0.006, orbit_cycles=1)
    elif mood == "imaging":  # 专注：前倾 + 头/手拍点律动（职业最明显）+ 裙摆微波
        m.update(lean=3.5 * side * b + 1.8 * wave(t, n(2), e, ph),
                 tilt=3.0 * side * b + 4.0 * wave(t, n(2), e, ph),
                 nod=0.013 * beats(t, n(4)) * e, arm=(4.0 * b + 3.5 * beats(t, n(4)) * b) * side,
                 sy=1 + 0.024 * b, shift=0.012 * wave(t, 1, e, ph),
                 hop=0.006 * abs(math.sin(math.pi * n(3) * t)) * e,
                 hip=0.009 * wave(t, n(2), e, ph + 1.2), turn=0.06 * b,
                 skirt_amp=0.013, skirt_cycles=n(2), orbit_amp=0.009, orbit_cycles=n(2),
                 squash=0.018 * math.sin(2 * math.pi * n(3) * t) * e)
    elif mood == "waiting":  # 安静但看得见：深呼吸 + 重心左右倒 + 裙摆慢波；居家伸懒腰、冬日抱臂摇
        m.update(lean=4.2 * wave(t, 1, e, ph),
                 tilt=4.5 * side * b + 2.2 * wave(t, n(2), e, ph),
                 shift=0.020 * wave(t, 1, e, ph), sy=1 + 0.030 * b,
                 nod=0.007 * beats(t, n(2)) * e, arm=2.0 * side * b,
                 hip=0.012 * wave(t, 1, e, ph + 1.2), turn=0.09 * math.sin(math.pi * t) ** 2,
                 skirt_amp=0.016, skirt_cycles=1, orbit_amp=0.013, orbit_cycles=1,
                 squash=0.008 * math.sin(2 * math.pi * t) * e)
    amp = p["amp"] * j["amp"]
    # 上半身圆周（捧花/抱臂轻晃）：横向正弦 + 纵向半幅，首尾归零
    oa = m.pop("orbit_amp") * amp * p["orbit"]
    oc = m.pop("orbit_cycles")
    m["orbit_x"] = oa * math.sin(2 * math.pi * oc * t + ph) * e
    m["orbit_y"] = -oa * 0.55 * ((1 - math.cos(2 * math.pi * oc * t + ph)) - (1 - math.cos(ph))) * e
    # 裙摆行波分量：渲染时 dx = amp * sin(2π·cycles·t - 2.4·(y-腰)/FH + ph)
    sa = m.pop("skirt_amp") * amp * p["skirt"]
    sc = m.pop("skirt_cycles")
    m["skirt_s"] = sa * math.sin(2 * math.pi * sc * t + ph) * e
    m["skirt_c"] = sa * math.cos(2 * math.pi * sc * t + ph) * e
    # 性格档案 × 种子微差逐通道缩放；asym/tilt_bias 让每段的倾斜方向带一点自己的不对称
    m["lean"] = m["lean"] * amp * p["lean"] * j["lean"] + j["asym"] * b * amp
    m["tilt"] = m["tilt"] * amp * p["tilt"] * j["tilt"] + j["tilt_bias"] * b * amp
    m["arm"] = m["arm"] * amp * p["arm"] * j["arm"]
    m["hop"] = m["hop"] * amp * p["hop"]
    m["nod"] = m["nod"] * amp * p["nod"]
    m["shift"] = m["shift"] * amp * p["shift"]
    m["sy"] = 1 + (m["sy"] - 1) * amp * p["sy"]
    m["hip"] = m["hip"] * amp * p["hip"]
    m["turn"] = m["turn"] * amp * p["turn"]
    m["squash"] = m["squash"] * amp * p["bounce"]
    # 形变上限：幅度大也不能把脸/手拉变形（超过就封顶，节奏与通道差异仍在）
    m["arm"] = max(-17.0, min(17.0, m["arm"]))
    m["tilt"] = max(-11.0, min(11.0, m["tilt"]))
    m["lean"] = max(-9.5, min(9.5, m["lean"]))
    m["hop"] = min(0.046, m["hop"])
    m["shift"] = max(-0.027, min(0.027, m["shift"]))
    m["nod"] = min(0.030, m["nod"])
    m["sy"] = max(0.94, min(1.058, m["sy"]))
    m["turn"] = min(0.13, m["turn"])
    m["squash"] = max(-0.034, min(0.034, m["squash"]))
    m["hip"] = max(-0.016, min(0.016, m["hip"]))
    return m


def premul(im):
    a = np.asarray(im.convert("RGBA"), dtype=np.float32)
    a[..., :3] *= a[..., 3:4] / 255
    return a


def unpremul(p):
    a = p[..., 3:4]
    out = p.copy()
    out[..., :3] = np.where(a > 0.5, p[..., :3] * 255 / np.maximum(a, 1e-3), 0)
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGBA")


def smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def rot_inv(x, y, cx, cy, deg):
    """把输出坐标按逆时针 deg 的旋转反推回原图坐标（deg 可以是逐像素数组）"""
    th = np.radians(deg)
    c, s = np.cos(th), np.sin(th)
    dx, dy = x - cx, y - cy
    return cx + dx * c - dy * s, cy + dx * s + dy * c


def geometry(still_rgba, meta, W, H, outfit):
    a = np.asarray(still_rgba)[..., 3] > 128
    pad_l, pad_t = meta.get("pad", [0, 0])  # 立绘自带边距（举臂状态）：支点按人物原位置算
    wy = pad_t + WAIST * FH
    ty_fig = (meta.get("ty", 0.03) * H - pad_t) / FH
    ny = pad_t + (ty_fig + 0.115) * FH
    cx = meta.get("bx", 0.5) * W
    rows = np.where(a.any(axis=1))[0]
    fy = float(rows[-1]) if len(rows) else H - 1.0
    # 手伸向哪边：上半身不透明像素多的那一侧
    left = a[: int(wy), : int(cx)].sum()
    right = a[: int(wy), int(cx):].sum()
    side = 1 if left > right else -1  # 逆时针 = 头往左
    # 躯干半宽：用另一侧（没伸手那侧）胸口那几行的宽度估计；肩膀在躯干边缘、颈下方一点
    band = a[int(ny + 0.06 * FH): int(ny + 0.12 * FH)]
    if side == 1:
        far = np.where(band[:, int(cx):].any(axis=0))[0]
        half = (far.max() + 1) if len(far) else 0.12 * W
    else:
        far = np.where(band[:, : int(cx)].any(axis=0))[0]
        half = (int(cx) - far.min()) if len(far) else 0.12 * W
    half = float(min(max(half, 0.06 * FH), 0.16 * FH))
    sx = cx - side * (half + 0.01 * FH)
    # 伸手那侧躯干外面有多少东西：几乎没有（手垂在身侧、画布很窄）就不做抬手，免得把头发、袖口拉变形
    region = a[int(ny): int(wy)]
    xs = np.arange(W)[None, :]
    outside = ((sx - xs) * side > 0.03 * FH) & region
    arm_w = float(np.clip(outside.sum() / (0.004 * FH * FH) - 0.3, 0, 1))
    # 视频画布边距（偶数，VP9 要求）：左右对称、只加顶部，脚底基线不动
    px = int(round(PAD_X_FRAC * H / 2)) * 2
    pt = int(round(PAD_TOP_FRAC * H / 2)) * 2
    return {"cx": cx, "wy": wy, "ny": ny, "fy": fy, "side": side,
            "shoulder": (sx, ny + 0.05 * FH), "arm_w": arm_w,
            "W": W, "H": H, "px": px, "pt": pt, "outfit": outfit, "_fields": {}}


def fields(geo, extra):
    """与时间无关的形变场权重（只依赖 y 的剖面 + 坐标网格），每段算一次缓存。
    坐标系 = 立绘坐标：输出画布 x∈[-px, W+px]、y∈[-pt, H]，extra 是 lost() 测量时
    在画布外再扩的范围。"""
    if extra in geo["_fields"]:
        return geo["_fields"][extra]
    W, H, px, pt = geo["W"], geo["H"], geo["px"], geo["pt"]
    wy, ny, fy = geo["wy"], geo["ny"], geo["fy"]
    p = PROFILES[geo["outfit"]]
    Y, X = np.mgrid[-pt - extra:H + extra, -px - extra:W + px + extra].astype(np.float32)
    y = Y[:, :1]  # 列向量剖面，广播到全宽
    ww = smooth((wy + BAND * FH / 2 - y) / (BAND * FH))            # 腰以上权重
    wn = smooth((ny + 0.03 * FH - y) / (0.06 * FH))                # 颈以上权重
    # 裙摆权重：腰下渐入、裙摆处最强、裙摆以下按 taper 收掉（长裙不收，短裤/靴子收）
    hem = p["skirt_hem"] * FH + (H - FH)  # 立绘自带顶部边距时裙摆位置下移
    w_skirt = smooth((y - (wy - 0.02 * FH)) / (0.20 * FH)) * \
        (1 - p["skirt_taper"] * smooth((y - hem) / (0.22 * FH)))
    skirt_phase = -2.4 * (y - wy) / FH  # 行波相位随高度滞后，波浪向下传
    hip_prof = np.tanh((y - wy) / (0.11 * FH))  # 扭腰 S 形剖面：腰上/腰下反相
    # 转身权重：躯干/裙摆全量、头部减半（脸不变窄）、脚踝附近收一点（脚站稳）
    w_turn = (0.55 + 0.45 * smooth((y - ny) / (0.08 * FH))) * \
        (1 - 0.40 * smooth((y - (fy - 0.18 * FH)) / (0.15 * FH)))
    f = dict(X=X, Y=Y, ww=ww.astype(np.float32), wn=wn.astype(np.float32),
             w_skirt=w_skirt.astype(np.float32),
             skirt_sin=np.sin(skirt_phase).astype(np.float32),
             skirt_cos=np.cos(skirt_phase).astype(np.float32),
             hip_prof=hip_prof.astype(np.float32), w_turn=w_turn.astype(np.float32))
    geo["_fields"][extra] = f
    return f


def render(src, mood, t, k, geo, extra=0, raw=False):
    """src: 预乘 alpha 的立绘（H×W×4 float32）。
    整张图用一个连续的形变场（输出坐标 → 原图坐标）一次采样：每个动作只作用在平滑过渡的区域里
    （腰以上、颈以上、肩膀外侧的手臂、腰以下裙摆），过渡带里是拉伸而不是切开，
    不会重影、断裂或出现缺块。输出画布比立绘左右各宽 px、顶部高 pt（透明边距）。"""
    m = motion(mood, t, geo["side"], geo["outfit"])
    cx, wy, ny, fy = geo["cx"], geo["wy"], geo["ny"], geo["fy"]
    f = fields(geo, extra)
    X, Y = f["X"], f["Y"]
    # 0. 整体上跳 + 重心平移 + 上半身圆周（脚底不动，越往上偏得越多，到腰部以上整段平移）
    y0 = Y + m["hop"] * k * FH - m["orbit_y"] * k * FH * f["ww"]
    lift = np.clip((fy - y0) / max(fy - wy, 1), 0, 1)
    x0 = X - m["shift"] * k * FH * smooth(lift) - m["orbit_x"] * k * FH * f["ww"]
    # 1. 弹跳压缩：全身绕脚底竖向拉伸/压缩，横向反向微胀（落地压缩看得见，脸只变 ≤3.4%）
    sq = m["squash"] * k
    if sq:
        y0 = fy - (fy - y0) / (1 + sq)
        x0 = cx + (x0 - cx) / (1 - 0.45 * sq)
    # 2. 转身感：横向收窄 sx=1-turn（头部权重减半，见 fields 的 w_turn）
    if m["turn"]:
        x0 = cx + (x0 - cx) / (1 - m["turn"] * k * f["w_turn"])
    # 3. 扭腰：腰上/腰下反相横移（S 形）
    if m["hip"]:
        x0 = x0 - m["hip"] * k * FH * f["hip_prof"]
    # 4. 裙摆行波：下半身横向波浪，相位随高度下行
    if m["skirt_s"] or m["skirt_c"]:
        x0 = x0 - k * FH * f["w_skirt"] * (m["skirt_s"] * f["skirt_cos"] + m["skirt_c"] * f["skirt_sin"])
    # 5. 上半身绕腰侧倾
    x1, y1 = rot_inv(x0, y0, cx, wy, m["lean"] * k * f["ww"])
    # 6. 伸出去的那只手绕肩膀抬起：只动躯干外侧、肩以下腰以上的部分，边界是平滑过渡
    #    下边界必须在腰以上宽幅收掉（v3_6 修 suit/trench guide 髋部黑块/D 形黑洞）：
    #    旧掩膜下沿到腰下、过渡只有 0.05·FH，腰侧裙/风衣边缘被部分旋转角剪切折叠
    #    （位移梯度 >1 时映射翻折，拉出尖角/透出透明洞）。现在下沿收到腰上 0.02·FH、
    #    过渡拉宽到 0.14·FH，横向过渡也拉宽到 0.09·FH，剪切梯度降到折叠阈值以下；
    #    伸出的手在肩高附近仍是全权重，髋部衣物完全不受抬手形变影响。
    if m["arm"] and geo["arm_w"] > 0:
        sx, sy_ = geo["shoulder"]
        out = (sx - x1) * geo["side"]  # 往手伸出方向为正
        wa = smooth(out / (0.09 * FH)) * smooth((y1 - (ny - 0.01 * FH)) / (0.04 * FH)) * smooth((wy - 0.02 * FH - y1) / (0.14 * FH))
        x1, y1 = rot_inv(x1, y1, sx, sy_, -m["arm"] * k * geo["arm_w"] * wa)
    # 7. 歪头 + 点头
    x2, y2 = rot_inv(x1, y1, cx, ny, m["tilt"] * k * f["wn"])
    y2 = y2 - m["nod"] * k * FH * f["wn"]
    # 8. 上半身以腰为基准竖向缩放（呼吸 / 伸懒腰 / 缩肩）
    sy = 1 + (m["sy"] - 1) * k
    y3 = y2 + f["ww"] * ((wy - (wy - y2) / sy) - y2)
    out = cv2.remap(src, x2.astype(np.float32), y3.astype(np.float32), cv2.INTER_LANCZOS4,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    out = np.clip(out, 0, 255)
    out[..., :3] = np.minimum(out[..., :3], out[..., 3:4])  # 三次插值的过冲不能超过 alpha（否则边缘发白）
    return out if raw else unpremul(out)


def lost(src, mood, k, geo, n, extra=56):
    """在视频画布（含边距）外再扩 extra 渲染，统计落到画布外面（会被裁掉）的人物像素占比。
    只算真正出界的部分：低头、缩肩时上下身重叠导致的面积变化不算缺失"""
    worst = 0.0
    px, pt, W, H = geo["px"], geo["pt"], geo["W"], geo["H"]
    for i in range(0, n + 1, max(1, n // 16)):
        a = render(src, mood, i / n, k, geo, extra=extra, raw=True)[..., 3].astype(np.float64)
        tot = a.sum()
        inner = a[extra:extra + H + pt, extra:extra + W + 2 * px].sum()
        worst = max(worst, (tot - inner) / max(tot, 1))
    return worst


# 原 AI 视频和立绘对不上（衣服颜色不同）时，用立绘动作代替：python3 make_motion_clip.py qipao/login-wave
EXTRA = {"login-wave": ("welcome", 2.6), "idle-blink": ("waiting", 3.0), "image-done": ("success", 2.6)}


def make_one(task):
    o, clip, (mood, secs), outdir = task
    assets = json.load(open(os.path.join(ROOT, "lib", "rinne-assets.json")))
    meta = assets["outfits"][o][mood]
    path = os.path.join(ROOT, "public/img/rinne", o, f"{mood}-2x.{meta['f'][1]}.webp")
    still = Image.open(path).convert("RGBA")
    H = still.height + (still.height % 2)
    W = still.width + (still.width % 2)
    if still.size != (W, H):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c.paste(still, (0, 0))
        still = c
    src = premul(still)
    geo = geometry(still, meta, W, H, o)
    px, pt = geo["px"], geo["pt"]
    # 首尾帧 = 立绘贴进带边距的画布，与立绘显示完全重合
    padded = Image.new("RGBA", (W + 2 * px, H + pt), (0, 0, 0, 0))
    padded.paste(still, (px, pt))
    n = int(secs * FPS)
    k = 1.0
    # 动作大到人物被画布（含边距）裁边时收小幅度：出界像素要几乎为 0（头发丝级别）
    allow = 0.0006
    while k > 0.55 and lost(src, mood, k, geo, n) > allow:
        k -= 0.05
    out = os.path.join(outdir, o, f"{clip}.webm")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    # 原始 RGBA 帧直接管道给 ffmpeg，不落 PNG（快很多，画质不变）
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba",
                             "-s", f"{W + 2 * px}x{H + pt}", "-framerate", str(FPS), "-i", "-",
                             "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "33", "-row-mt", "1",
                             "-deadline", "good", "-cpu-used", "3",
                             "-auto-alt-ref", "0", "-metadata:s:v:0", "alpha_mode=1", out],
                            stdin=subprocess.PIPE)
    for i in range(n + 1):
        f = padded if i in (0, n) else render(src, mood, i / n, k, geo)
        proc.stdin.write(np.asarray(f).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed: {o} {clip}")
    return f"{o} {clip} {W + 2 * px}x{H + pt} k={k:.2f} {os.path.getsize(out)}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--outdir", default=os.path.join(ROOT, "public/img/rinne/clips"))
    ap.add_argument("targets", nargs="*")
    args = ap.parse_args()
    todo = []
    for a in args.targets or OUTFITS:
        if "/" in a:
            o, c = a.split("/")
            todo.append((o, c, (CLIPS.get(c) or EXTRA[c]), args.outdir))
        else:
            todo += [(a, c, v, args.outdir) for c, v in CLIPS.items()]
    if args.jobs > 1:
        import multiprocessing as mp
        with mp.Pool(args.jobs) as pool:
            for line in pool.imap_unordered(make_one, todo):
                print(line, flush=True)
    else:
        for task in todo:
            print(make_one(task), flush=True)


if __name__ == "__main__":
    main()
