"use client";

import { useEffect, useRef, useState } from "react";
import { bustMeta, displayScale, moodMeta, type Mood, type OutfitId } from "@/lib/rinne";
import durations from "@/lib/clip-durations.json";

/**
 * 棱音短视频：和同一状态的静态立绘放在同一位置，两者只显示其一：
 * 播放中隐藏静态图（立绘和视频都是透明图，同时显示会叠出两只手，形成残影），播完或暂停立刻隐藏视频、换回静态图。
 * - idle-blink（等待）、login-wave（欢迎）、image-done（成功）、guide-point（指路）、
 *   think-loop（思考）、error-sorry（出错）、imaging-work（生图）
 * - 棱音七段全部由 scripts/rinne/make_motion_clip.py 用静态立绘生成（v3_7 平滑版：
 *   头部/脸完全静止不形变，只动头部以下——呼吸、肩臂随躯干轻摆、裙摆柔和摆动，
 *   单周期慢摆不抖；每套幅度/方向/呼吸深浅不同，人物高 860 与 2x 立绘一致）：
 *   不用 AI 视频，十套同一套生成方式。
 *   CLIP_FILES 记录实际存在的文件，没有的直接不渲染，不会去请求 404
 * - 视频画布比立绘左右各宽 CLIP_PAD_X、顶部高 CLIP_PAD_TOP（按立绘画布高比例的透明边距，
 *   给大动作留空间，不裁手/裙摆）；下面 style 按同样比例放大视频层，人物显示大小/位置
 *   与立绘完全一致，峰值时手/裙摆可以探出立绘框外一点。改比例必须同步改生成脚本的 PAD_*_FRAC
 * - 每套形象各一段，WebM VP9 带透明通道
 * - 进入视口才加载和播放（对话里有很多思考 / 出错气泡时不会一起下载），离开视口暂停
 * - replay：播完隔多少毫秒再播一次（默认约 1.4 秒，人物基本一直在动）
 * - Safari 的 VP9 透明支持不稳定，改播同名动图 WebP 回退版（scripts/rinne/make_safari_clips.py 生成，
 *   高 456、q50、15fps（bridal/gown 12fps）、只播一遍）；播完时机靠 lib/clip-durations.json 里的时长算
 * - 不播的情况：关掉动效 / 系统减少动态效果、省流量模式、加载出错，这时只剩静态图
 */
export type ClipId = "idle-blink" | "login-wave" | "image-done" | "guide-point" | "think-loop" | "error-sorry" | "imaging-work";
export const CLIP_MOOD: Record<ClipId, Mood> = {
  "idle-blink": "waiting",
  "login-wave": "welcome",
  "image-done": "success",
  "guide-point": "guide",
  "think-loop": "thinking",
  "error-sorry": "error",
  "imaging-work": "imaging",
};
/** 状态 → 默认短视频（调用处没指定 clip 时也能自动配上） */
export const MOOD_CLIP: Partial<Record<Mood, ClipId>> = Object.fromEntries(Object.entries(CLIP_MOOD).map(([c, m]) => [m, c])) as Partial<Record<Mood, ClipId>>;

/** public/img/rinne/clips/<outfit>/<clip>.webm 实际存在的文件。补拍一段就在这里加一项，并重跑 scripts/rinne/make_safari_clips.py 出回退版 */
/** 视频文件名不带哈希、又被 immutable 缓存一年：换了视频内容必须改这个版本号，否则老用户一直播旧视频 */
const CLIP_VERSION = "v39";
/** 视频画布透明边距（占立绘画布高）：左右各一份、顶部一份，与 make_motion_clip.py 的 PAD_X_FRAC / PAD_TOP_FRAC 同步 */
const CLIP_PAD_X = 0.06;
const CLIP_PAD_TOP = 0.045;
const BASE: ClipId[] = ["idle-blink", "login-wave", "image-done", "guide-point", "think-loop", "error-sorry", "imaging-work"];
export const CLIP_FILES: Record<OutfitId, ClipId[]> = {
  suit: [...BASE],
  gown: [...BASE],
  summer: [...BASE],
  home: [...BASE],
  trench: [...BASE],
  qipao: [...BASE],
  bridal: [...BASE],
  sport: [...BASE],
  winter: [...BASE],
  lapis: [...BASE],
};
export function hasClip(outfit: OutfitId, clip: ClipId) {
  return CLIP_FILES[outfit]?.includes(clip) ?? false;
}

type ClipMode = "webm" | "webp" | null;

/**
 * Safari 回退的动图 WebP：整段只下载一次，存成 Blob；每次重播用 Blob 新建一个 object URL，
 * 动图就会从第一帧重新播。以前靠给地址加 &r=N 重播，查询参数不同就是不同的缓存键，
 * 每播一次都会重新下载 150–450KB。
 */
const clipBlobs = new Map<string, Promise<Blob>>();
function clipBlob(src: string): Promise<Blob> {
  let p = clipBlobs.get(src);
  if (!p) {
    p = fetch(src).then((r) => {
      if (!r.ok) throw new Error(String(r.status));
      return r.blob();
    });
    p.catch(() => clipBlobs.delete(src));
    clipBlobs.set(src, p);
  }
  return p;
}
let support: ClipMode | undefined;
function clipMode(): ClipMode {
  if (support !== undefined) return support;
  if (typeof window === "undefined") return null;
  // 省流量模式（Android Chrome 的「精简模式」/ Save-Data）下不下载视频，只显示立绘
  const saveData = !!(navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData;
  if (saveData) return (support = null);
  const ua = navigator.userAgent;
  const safari = /Safari\//.test(ua) && !/(Chrome|Chromium|CriOS|Edg|Firefox|FxiOS)\//.test(ua);
  const v = document.createElement("video");
  support = !safari && v.canPlayType('video/webm; codecs="vp9"') ? "webm" : "webp";
  return support;
}

export function RinneClip({ clip, outfit, bust, replay = 0, flip = false }: { clip: ClipId; outfit: OutfitId; bust: boolean; replay?: number; flip?: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [mode, setMode] = useState<ClipMode>(null);
  useEffect(() => setMode(clipMode()), []);
  useEffect(() => {
    const v = ref.current;
    if (mode !== "webm" || !v) return;
    let t: ReturnType<typeof setTimeout> | undefined;
    const fig = v.closest(".rn-fig");
    // 等第一帧真正画到屏幕上再藏立绘：只听 playing 时偶尔会先藏了立绘、视频还没出帧，闪一下空白
    type RVFC = HTMLVideoElement & { requestVideoFrameCallback?: (cb: () => void) => number };
    const on = () => {
      const rv = v as RVFC;
      if (rv.requestVideoFrameCallback) rv.requestVideoFrameCallback(() => !v.paused && fig?.classList.add("rn-clip-on"));
      else fig?.classList.add("rn-clip-on");
    };
    // 重播间隔加一点随机，页面上几个棱音不会整齐划一地同时动
    const gap = () => Math.round(replay * (0.8 + Math.random() * 0.6));
    // 换回静态图时不走淡入（否则静态图从透明慢慢出现，人物会闪一下）：临时关掉过渡，两帧后恢复
    const off = () => {
      if (!fig?.classList.contains("rn-clip-on")) return;
      fig.classList.add("rn-clip-swap");
      fig.classList.remove("rn-clip-on");
      requestAnimationFrame(() => requestAnimationFrame(() => fig.classList.remove("rn-clip-swap")));
    };
    const ended = () => {
      off();
      v.currentTime = 0;
      if (replay > 0)
        t = setTimeout(() => {
          t = undefined;
          v.play().catch(() => {});
        }, gap());
    };
    v.addEventListener("playing", on);
    v.addEventListener("pause", off);
    v.addEventListener("ended", ended);
    v.addEventListener("error", off);
    // 进入视口才挂 src 并播放；离开视口暂停（等下次进来从头播）
    let seen = false;
    const io =
      typeof IntersectionObserver !== "undefined"
        ? new IntersectionObserver(
            (es) => {
              const vis = es.some((e) => e.isIntersecting);
              visible = vis;
              if (vis) {
                if (!seen) {
                  seen = true;
                  if (!v.getAttribute("src") && v.dataset.src) v.src = v.dataset.src;
                }
                if (v.paused && !t && !document.hidden) v.play().catch(off);
              } else if (!v.paused) {
                if (t) clearTimeout(t);
                t = undefined;
                v.pause();
                v.currentTime = 0;
              }
            },
            { rootMargin: "120px" },
          )
        : null;
    // 切到别的标签页 / 最小化时暂停，回来再接着播（省电，也不会回来时一堆动作叠在一起）
    let visible = false;
    const onVis = () => {
      if (document.hidden) {
        if (t) clearTimeout(t);
        t = undefined;
        if (!v.paused) {
          v.pause();
          v.currentTime = 0;
        }
      } else if (visible && v.paused && v.getAttribute("src")) t = setTimeout(() => ((t = undefined), v.play().catch(off)), 400);
    };
    document.addEventListener("visibilitychange", onVis);
    if (io) io.observe(fig ?? v);
    else {
      if (!v.getAttribute("src") && v.dataset.src) v.src = v.dataset.src;
      v.play().catch(off);
    }
    return () => {
      io?.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      off();
      v.removeEventListener("playing", on);
      v.removeEventListener("pause", off);
      v.removeEventListener("ended", ended);
      v.removeEventListener("error", off);
      if (t) clearTimeout(t);
    };
  }, [mode, replay, clip, outfit]);
  // Safari 回退：动图 WebP 只播一遍，靠时长算播完；重播时用缓存的 Blob 新建 object URL（不重新下载）
  useEffect(() => {
    const img = imgRef.current;
    if (mode !== "webp" || !img) return;
    const fig = img.closest(".rn-fig");
    const seconds = (durations as Record<string, number>)[`${outfit}/${clip}`] ?? 3;
    let visible = false;
    let alive = true;
    let objUrl: string | undefined;
    const src = `/img/rinne/clips/${outfit}/${clip}.webp?v=${CLIP_VERSION}`;
    const revoke = () => {
      if (objUrl) URL.revokeObjectURL(objUrl);
      objUrl = undefined;
    };
    let timer: ReturnType<typeof setTimeout> | undefined;
    let gapTimer: ReturnType<typeof setTimeout> | undefined;
    const off = () => {
      if (!fig?.classList.contains("rn-clip-on")) return;
      fig.classList.add("rn-clip-swap");
      fig.classList.remove("rn-clip-on");
      requestAnimationFrame(() => requestAnimationFrame(() => fig.classList.remove("rn-clip-swap")));
    };
    const stop = () => {
      if (timer) clearTimeout(timer);
      if (gapTimer) clearTimeout(gapTimer);
      timer = gapTimer = undefined;
      off();
      img.removeAttribute("src");
      revoke();
    };
    const start = () => {
      if (!visible || document.hidden) return;
      img.onload = () => {
        fig?.classList.add("rn-clip-on");
        timer = setTimeout(() => {
          timer = undefined;
          off();
          if (replay > 0 && visible)
            gapTimer = setTimeout(start, Math.round(replay * (0.8 + Math.random() * 0.6)));
        }, seconds * 1000);
      };
      img.onerror = () => setMode(null);
      clipBlob(src).then(
        (b) => {
          if (!alive || !visible || document.hidden) return;
          revoke();
          objUrl = URL.createObjectURL(b);
          img.src = objUrl;
        },
        () => alive && setMode(null),
      );
    };
    const io =
      typeof IntersectionObserver !== "undefined"
        ? new IntersectionObserver(
            (es) => {
              visible = es.some((e) => e.isIntersecting);
              if (visible) {
                if (!timer && !gapTimer && !img.getAttribute("src")) start();
              } else stop();
            },
            { rootMargin: "120px" },
          )
        : null;
    const onVis = () => (document.hidden ? stop() : visible && start());
    document.addEventListener("visibilitychange", onVis);
    if (io) io.observe(fig ?? img);
    else {
      visible = true;
      start();
    }
    return () => {
      alive = false;
      io?.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      stop();
    };
  }, [mode, replay, clip, outfit]);
  if (!mode || !hasClip(outfit, clip)) return null;
  const mood = CLIP_MOOD[clip];
  const hs = displayScale(outfit, mood, bust);
  const lb = bust ? bustMeta(outfit, mood) : null;
  // 视频画布带透明边距：层高按 (1+PAD_TOP) 放大、半身档再把头顶/头部中心偏移加上边距，
  // 人物在画布里的位置不变，显示大小/位置与立绘层完全重合（首尾帧无缝）
  const style = {
    zIndex: 2,
    "--hs": hs,
    "--tx": moodMeta(outfit, mood).tx,
    ...(lb
      ? {
          width: `calc(var(--H) / var(--k) * ${hs} * ${lb.ar + 2 * CLIP_PAD_X})`,
          height: `calc(var(--H) / var(--k) * ${hs} * ${1 + CLIP_PAD_TOP})`,
          top: `calc(var(--H) * 0.05 - var(--H) / var(--k) * ${hs} * ${lb.ty + CLIP_PAD_TOP})`,
          // 镜像时半身窗口的对齐点同步镜像（bx → 1-bx），人物位置不变、只换朝向
          left: `calc(50% - var(--H) / var(--k) * ${hs} * ${lb.ar * (flip ? 1 - lb.bx : lb.bx) + CLIP_PAD_X})`,
        }
      : { width: "auto", height: `calc(100% * ${1 + CLIP_PAD_TOP})` }),
  } as unknown as React.CSSProperties;
  if (mode === "webp")
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        ref={imgRef}
        key={`${outfit}/${clip}`}
        className={`rn-layer rn-clip ${flip ? "rn-flip" : ""}`}
        alt=""
        aria-hidden="true"
        draggable={false}
        data-rinne-clip={`${outfit}/${clip}`}
        style={style}
      />
    );
  return (
    <video
      ref={ref}
      key={`${outfit}/${clip}`}
      className={`rn-layer rn-clip ${flip ? "rn-flip" : ""}`}
      data-src={`/img/rinne/clips/${outfit}/${clip}.webm?v=${CLIP_VERSION}`}
      muted
      playsInline
      preload="auto"
      aria-hidden="true"
      data-rinne-clip={`${outfit}/${clip}`}
      disablePictureInPicture
      onError={() => setMode(null)}
      style={style}
    />
  );
}
