"use client";

import { useRef, useState } from "react";
import { OUTFITS, moodAlt, thumbSrc, type OutfitId, type RinneMotion } from "@/lib/rinne";
import { prefetchOutfit } from "@/lib/client/rinne-load";
import { Toggle } from "@/components/ui";
import { useRinne } from "./RinneProvider";
import { RinneFigure } from "./RinneFigure";

const MOTIONS: { v: RinneMotion; t: string }[] = [
  { v: "system", t: "跟随系统" },
  { v: "on", t: "开" },
  { v: "off", t: "关" },
];

/**
 * 设置里的「形象 / 衣柜」：棱音九套服装 + Lapis 形象，选择存在设置里。
 * 悬停（或键盘聚焦）缩略图时左边先预览那一套，移开就回到当前这套；点下去才真正换上。
 * 手机上没有悬停：预览区吸顶，点缩略图先预览（吸顶区看大图），再点一次或点「换上这套」才换。
 * 打开「自动换装」后按时段和季节圈出几套，每次访问随机挑一套（同一次访问内不变，尽量不和上次重复）；选中的那套会进工作日白天的候选。
 */
export function Wardrobe() {
  const { outfit, chosen, motion, show, auto, pinnedUntil, setPrefs } = useRinne();
  const until = pinnedUntil ? new Date(pinnedUntil).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }) : null;
  const [hover, setHover] = useState<OutfitId | null>(null);
  // 触摸点选：第一次点只预览，第二次点同一套（或点吸顶区的按钮）才换上
  const [tapped, setTapped] = useState<OutfitId | null>(null);
  const touchRef = useRef(0);
  const pick = (o: OutfitId) => {
    setHover(null);
    setTapped(null);
    setPrefs({ outfit: o });
  };
  const onThumbClick = (id: OutfitId) => {
    const isTouch = Date.now() - touchRef.current < 700;
    if (isTouch && id !== chosen && tapped !== id) {
      setTapped(id);
      warm(id);
      return;
    }
    pick(id);
  };
  const warm = (o: OutfitId) => {
    prefetchOutfit(o, ["welcome"], "md");
    setHover(o);
  };
  const preview = hover ?? outfit;
  const cur = OUTFITS.find((o) => o.id === preview);
  return (
    <div className="sm:grid sm:grid-cols-[auto_1fr] sm:gap-5" data-testid="wardrobe">
      {/* 手机：预览吸顶（页头 56 + 设置导航约 41 之下），往下翻缩略图时大图一直在眼前 */}
      <div className="mb-4 flex justify-center max-sm:sticky max-sm:top-[104px] max-sm:z-[5] max-sm:rounded-2xl max-sm:bg-card/95 max-sm:py-2 max-sm:shadow-md max-sm:backdrop-blur-sm max-sm:pointer-events-none sm:mb-0 sm:block sm:w-[208px]">
        <div className="flex flex-col items-center gap-1">
          <RinneFigure mood="welcome" size="md" outfit={preview} standalone className="rn-wd-preview" />
          <div className="flex items-center gap-2 text-xs text-muted" data-testid="wardrobe-current">
            <span>{hover && hover !== outfit ? `预览：${cur?.name}` : `${cur?.name}${auto && outfit !== chosen ? "（自动换装）" : ""}`}</span>
            {hover && hover !== chosen && (
              <button type="button" className="btn-primary btn-sm pointer-events-auto sm:hidden" onClick={() => pick(hover)}>
                换上这套
              </button>
            )}
          </div>
        </div>
      </div>
      <div className="min-w-0">
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-5" role="radiogroup" aria-label="形象选择">
          {OUTFITS.map((o) => {
            const t = thumbSrc(o.id);
            const on = o.id === chosen;
            return (
              <button
                key={o.id}
                type="button"
                role="radio"
                aria-checked={on}
                data-outfit={o.id}
                onPointerEnter={(e) => { if (e.pointerType === "mouse") warm(o.id); }}
                onPointerLeave={(e) => { if (e.pointerType === "mouse") setHover(null); }}
                onFocus={() => warm(o.id)}
                onBlur={() => { if (!tapped) setHover(null); }}
                onTouchStart={() => { touchRef.current = Date.now(); warm(o.id); }}
                onClick={() => onThumbClick(o.id)}
                className={`group relative overflow-hidden rounded-xl border text-left transition ${
                  on
                    ? "border-[var(--acc)] ring-2 ring-[var(--acc)]/40"
                    : hover === o.id
                      ? "border-[var(--acc)]/60 ring-2 ring-[var(--acc)]/20"
                      : "border-rule hover:border-[var(--acc)]/60"
                }`}
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={t.src}
                  srcSet={t.srcSet}
                  alt={moodAlt(o.id, "welcome")}
                  width={120}
                  height={160}
                  loading="lazy"
                  decoding="async"
                  className="rn-thumb block aspect-[3/4] w-full object-contain"
                />
                {auto && o.id === outfit && o.id !== chosen && (
                  <span className="absolute left-1 top-1 rounded-full bg-primary/85 px-1.5 py-px text-[10px] font-medium text-on-primary">穿着中</span>
                )}
                <div className="px-1.5 py-1">
                  <div className="truncate text-[12px] font-medium">{o.name}</div>
                  <div className="line-clamp-2 min-h-[27px] text-[10px] leading-[1.35] text-muted">{o.note}</div>
                </div>
              </button>
            );
          })}
        </div>
        <div className="mt-4 space-y-3 text-sm">
          <div className="flex items-center gap-3">
            <Toggle on={show} onChange={(v) => setPrefs({ show: v })} label="在界面里显示立绘" />
            <button type="button" className="text-left" onClick={() => setPrefs({ show: !show })}>
              在界面里显示立绘
            </button>
          </div>
          <div className="flex items-start gap-3">
            <Toggle on={auto} onChange={(v) => setPrefs({ auto: v })} label="按时段自动换装" />
            <span>
              <button type="button" className="text-left" onClick={() => setPrefs({ auto: !auto })}>
                按时段自动换装
              </button>
              <span className="block text-xs text-muted">深夜居家、周末便装、周五周六晚礼服；手动选的保持到本时段结束。</span>
              {auto && until && (
                <span className="mt-1 block text-xs text-[var(--acc)]" data-testid="wardrobe-pinned">
                  手动换上的这套会保持到 {until}，之后恢复自动换装
                </span>
              )}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-muted">换装动效</span>
            {MOTIONS.map((m) => (
              <button key={m.v} type="button" aria-pressed={motion === m.v} className={`chip px-3 py-1 text-xs ${motion === m.v ? "chip-on" : ""}`} onClick={() => setPrefs({ motion: m.v })}>
                {m.t}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
