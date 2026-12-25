#!/usr/bin/env python3
"""
v3_8：脚站稳（w_body 膝盖以下渐出到 0、脚底静止，只留裙摆摆动，头部仍锁定；
见 fields 的 leg_fade）+ WebM 编码 VP9 crf 33→40（-b:v 0）降体积，alpha 通道不变。

v3_7 平滑版（用户反馈：人物太抖动，不行就不要图片变形；只做头部以下的）：
头部/脸完全静止不形变——所有位移乘 w_body 权重，下巴/颈部以上恒为 0、胸口渐入到 1，
头部像素逐帧与立绘完全一致。只动头部以下：呼吸（躯干竖向微缩放）、肩臂随躯干轻摆、
裙摆柔和摆动、躯干缓慢侧倾。去掉扭腰/转身/弹跳压缩/圆周/摆臂旋转/点头/歪头等
高频或大形变通道；每段只有一个慢周期正弦/隆起，帧间位移平滑连续、不抖。每套差异
保留在幅度/方向/相位/呼吸深浅/裙摆强弱（性格），状态差异在侧倾方向与呼吸/抬肩量。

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
    "suit":   dict(amp=0.82, tempo=0.90, lean=0.75, tilt=0.70, arm=0.85, hop=0.65, nod=1.50, shift=0.75, sy=0.85, hops=1, skirt=0.45, skirt_hem=0.66, skirt_taper=0.55, hip=0.45, turn=0.20, orbit=0.25, bounce=0.30, g_amp=0.60, g_sway=0.70, g_breath=0.80, g_skirt=0.40, g_lean=0.70),
    "gown":   dict(amp=0.95, tempo=0.75, lean=1.20, tilt=1.05, arm=0.90, hop=0.35, nod=0.80, shift=1.15, sy=1.00, hops=1, skirt=1.00, skirt_hem=0.98, skirt_taper=0.00, hip=0.80, turn=0.45, orbit=0.60, bounce=0.15, g_amp=0.80, g_sway=0.90, g_breath=1.00, g_skirt=1.00, g_lean=0.90),
    "summer": dict(amp=1.25, tempo=1.30, lean=1.10, tilt=1.10, arm=1.30, hop=1.45, nod=1.05, shift=1.20, sy=1.05, hops=3, skirt=0.30, skirt_hem=0.56, skirt_taper=0.85, hip=0.70, turn=0.35, orbit=0.40, bounce=1.00, g_amp=1.15, g_sway=1.20, g_breath=1.00, g_skirt=0.35, g_lean=1.10),
    "home":   dict(amp=0.90, tempo=0.70, lean=1.15, tilt=1.20, arm=0.80, hop=0.30, nod=0.85, shift=0.95, sy=1.50, hops=1, skirt=0.35, skirt_hem=0.57, skirt_taper=0.85, hip=0.55, turn=0.25, orbit=0.70, bounce=0.25, g_amp=0.75, g_sway=0.85, g_breath=1.45, g_skirt=0.40, g_lean=1.00),
    "trench": dict(amp=1.10, tempo=1.05, lean=1.25, tilt=0.85, arm=1.10, hop=0.85, nod=0.90, shift=1.50, sy=0.95, hops=2, skirt=0.85, skirt_hem=0.72, skirt_taper=0.40, hip=0.60, turn=1.00, orbit=0.35, bounce=0.50, g_amp=0.95, g_sway=1.15, g_breath=0.90, g_skirt=0.80, g_lean=1.15),
    "qipao":  dict(amp=1.00, tempo=0.90, lean=1.30, tilt=1.20, arm=1.00, hop=0.40, nod=0.95, shift=1.25, sy=1.05, hops=1, skirt=0.90, skirt_hem=0.70, skirt_taper=0.30, hip=1.30, turn=0.50, orbit=0.55, bounce=0.20, g_amp=0.85, g_sway=1.05, g_breath=1.00, g_skirt=0.90, g_lean=1.10),
    "bridal": dict(amp=0.80, tempo=0.70, lean=0.90, tilt=1.10, arm=0.80, hop=0.25, nod=1.10, shift=0.80, sy=0.90, hops=1, skirt=1.00, skirt_hem=0.98, skirt_taper=0.00, hip=0.55, turn=0.35, orbit=1.00, bounce=0.10, g_amp=0.65, g_sway=0.75, g_breath=0.95, g_skirt=1.00, g_lean=0.75),
    "sport":  dict(amp=1.35, tempo=1.40, lean=1.15, tilt=0.95, arm=1.35, hop=1.65, nod=1.10, shift=1.25, sy=1.10, hops=3, skirt=0.65, skirt_hem=0.57, skirt_taper=0.80, hip=0.75, turn=0.40, orbit=0.40, bounce=1.15, g_amp=1.25, g_sway=1.25, g_breath=1.10, g_skirt=0.60, g_lean=1.15),
    "winter": dict(amp=0.92, tempo=0.80, lean=1.05, tilt=1.20, arm=0.85, hop=0.75, nod=1.00, shift=1.00, sy=1.30, hops=1, skirt=0.75, skirt_hem=0.64, skirt_taper=0.70, hip=0.60, turn=0.30, orbit=0.85, bounce=0.35, g_amp=0.80, g_sway=0.90, g_breath=1.25, g_skirt=0.70, g_lean=0.95),
    "lapis":  dict(amp=1.08, tempo=1.00, lean=1.05, tilt=1.35, arm=1.20, hop=0.95, nod=1.05, shift=1.10, sy=1.05, hops=2, skirt=0.20, skirt_hem=0.58, skirt_taper=0.90, hip=0.60, turn=0.45, orbit=0.60, bounce=0.65, g_amp=0.95, g_sway=1.00, g_breath=1.05, g_skirt=0.25, g_lean=1.00),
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
    """v3_7 平滑动作参数（只动头部以下）：sway 躯干横移、lean 躯干侧倾（度）、
    breath 呼吸竖向缩放增量、lift 肩部上抬、skirt_s/c 裙摆柔和摆动分量；
    sway/lift/skirt 为人物高 FH 的比例。全部是单个慢周期：正弦来回一次或
    bump 隆起一次，首尾归零、速度连续，没有拍点/跳跃/高频扭曲，帧间不抖。
    头部静止由渲染层 w_body 权重保证（颈以上位移恒为 0），这里不再有
    tilt/nod/arm/hip/turn/squash/orbit 通道。"""
    p = PROFILES.get(outfit, PROFILES["lapis"])
    j = seed_jitter(outfit, mood)
    b, e = bump(t), ease_ends(t)
    ph = j["phase"] * 0.5  # 相位微差收小，节奏仍是单周期慢摆
    # 状态签名：(sway 系数, lean 度, breath 系数, lift 系数, skirt 系数)
    # sway/lift/skirt 乘单周期正弦（来回摆），lean/breath 乘 bump（隆起保持再落回）
    sig = {
        "welcome":  (1.00, 1.1 * side, 1.00, 0.80, 1.00),   # 朝手侧轻倾 + 摇摆
        "guide":    (0.55, 1.8 * side, 0.85, 0.50, 0.80),   # 朝指路方向稳稳倾过去保持
        "thinking": (0.70, 0.7 * side, 1.10, 0.35, 0.70),   # 慢摇 + 深呼吸
        "success":  (1.15, 1.0 * side, 1.05, 1.60, 1.25),   # 肩部上抬 + 裙摆摆开（不跳）
        "error":    (0.40, 0.5 * side, -0.90, -0.70, 0.55), # 缩肩垂落（呼吸反相、肩下沉）
        "imaging":  (0.60, 0.9 * side, 1.15, 0.45, 0.75),   # 专注微倾 + 呼吸律动
        "waiting":  (0.85, 0.6 * side, 1.30, 0.60, 0.90),   # 安静深呼吸 + 重心慢倒
    }[mood]
    amp = p["g_amp"] * j["amp"]
    sway = 0.0075 * sig[0] * amp * p["g_sway"] * math.sin(2 * math.pi * t + ph) * e
    lean = sig[1] * amp * p["g_lean"] * j["lean"] * b
    breath = 0.011 * sig[2] * amp * p["g_breath"] * b
    lift = 0.0045 * sig[3] * amp * math.sin(2 * math.pi * t + ph) * e
    sa = 0.0065 * sig[4] * amp * p["g_skirt"] * e
    return dict(sway=sway, lean=lean, breath=breath, lift=lift,
                skirt_s=sa * math.sin(2 * math.pi * t + ph),
                skirt_c=sa * math.cos(2 * math.pi * t + ph))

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
    # v3_8 脚站稳：膝盖（脚底上约 0.30FH）以下身体位移渐出、脚踝（0.08FH）处到 0，
    # 脚底逐帧静止不再滑。裙摆摆动单独保留（见下面 w_skirt 乘法）：长裙 taper=0
    # 裙摆下沿照常摆，短裤/长裤 taper 大、裙摆权重在小腿以下也收到近 0，鞋不动。
    leg_fade = smooth((y - (fy - 0.30 * FH)) / (0.22 * FH))
    skirt_phase = -2.4 * (y - wy) / FH  # 行波相位随高度滞后，波浪向下传
    hip_prof = np.tanh((y - wy) / (0.11 * FH))  # 扭腰 S 形剖面：腰上/腰下反相
    # 转身权重：躯干/裙摆全量、头部减半（脸不变窄）、脚踝附近收一点（脚站稳）
    w_turn = (0.55 + 0.45 * smooth((y - ny) / (0.08 * FH))) * \
        (1 - 0.40 * smooth((y - (fy - 0.18 * FH)) / (0.15 * FH)))
    # v3_7 头部静止权重：下巴/颈部（ny 附近）以上恒 0，胸口（ny+0.085FH）渐入到 1；
    # 所有位移乘它，头部像素逐帧与立绘一致，颈肩过渡带只承受平滑剪切不撕裂。
    # v3_8 再乘膝下渐出：w_body 在膝盖以下渐到 0、脚底静止（头部锁定不变）。
    w_head = smooth((y - (ny - 0.005 * FH)) / (0.085 * FH))
    w_body = w_head * (1 - leg_fade)
    # 裙摆只受头部权重约束、不受膝下渐出约束（长裙下沿继续摆），
    # 但按 taper 在小腿以下收掉，短装的鞋/脚不被裙摆通道带动
    w_skirt = w_skirt * w_head * (1 - min(1.0, p["skirt_taper"] * 1.4) * leg_fade)
    # 躯干横移剖面：胸腰最强、向脚踝收掉（脚站稳，膝下 w_body 已为 0），头部为 0
    sway_prof = w_body * (1 - 0.78 * smooth((y - (fy - 0.28 * FH)) / (0.28 * FH)))
    f = dict(X=X, Y=Y, ww=ww.astype(np.float32), wn=wn.astype(np.float32),
             w_body=w_body.astype(np.float32), sway_prof=sway_prof.astype(np.float32),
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
    wb = f["w_body"]  # 颈以上恒 0：头部/脸完全静止不形变
    # 1. 躯干横移（肩臂随躯干轻摆）+ 肩部上抬 + 裙摆柔和摆动，全部乘头部静止权重
    # w_skirt 已含头部权重（颈以上为 0）且膝下只按 taper 收：长裙摆继续摆、脚底静止
    dx = k * FH * (m["sway"] * f["sway_prof"]
                   + f["w_skirt"] * (m["skirt_s"] * f["skirt_cos"] + m["skirt_c"] * f["skirt_sin"]))
    dy = -k * FH * m["lift"] * wb * f["ww"]  # 肩部上抬（胸口以上躯干，头部不动）
    x0, y0 = X - dx, Y - dy
    # 2. 躯干绕腰缓慢侧倾（权重在颈部收掉，头不跟着歪）
    x1, y1 = rot_inv(x0, y0, cx, wy, m["lean"] * k * wb * f["ww"])
    # 3. 呼吸：上半身以腰为基准竖向微缩放（头部权重为 0，不拉脸）
    sy = 1 + m["breath"] * k
    y2 = y1 + wb * f["ww"] * ((wy - (wy - y1) / sy) - y1)
    x2 = x1
    out = cv2.remap(src, x2.astype(np.float32), y2.astype(np.float32), cv2.INTER_LANCZOS4,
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
                             # v3_8 压缩：crf 33 -> 40（-b:v 0 恒定质量）；yuva420p 透明通道不变，
                             # alpha 边缘质量靠 crf 一起控制，试跑已核对深色底无明显白边/锯齿加重
                             "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "40", "-row-mt", "1",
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
