"use client";

import { GUIDE_FLIP, pageSrc, type PageId } from "@/lib/rinne";
import { IdolSay } from "@/components/ui";
import { RinneBubble } from "./RinneBubble";
import { useRinne } from "./RinneProvider";

/**
 * 功能页页首：左边棱音的台词气泡，右边这一页专属的半身像（头顶到大腿，整张入画，下沿渐隐），
 * 一根渐变线从气泡接到她手里的道具。每套服装每页一张，换装时淡入。
 * 「显示棱音」关掉时退回原来的小头像台词。
 */
export function RinnePageHead({
  page,
  title,
  children,
  tone,
}: {
  page: PageId;
  title?: React.ReactNode;
  children: React.ReactNode;
  tone?: "normal" | "bad" | "ok";
}) {
  const { show, outfit, animate } = useRinne();
  const s = show ? pageSrc(outfit, page) : null;
  if (!s) return <IdolSay>{children}</IdolSay>;
  const { ar, hx, hy } = s.meta;
  const [px0, px1] = s.trim;
  // 渠道页首像是 guide 姿势、气泡在左：本来指向右边的服装镜像指向气泡（hx 是左侧连接点，不镜像）
  const flip = page === "channels" && GUIDE_FLIP.has(outfit);
  return (
    <div
      className={`rn-ph ${animate ? "" : "rn-still"}`}
      style={{ "--ar": ar, "--hx": hx, "--hy": hy * s.ps, "--ps": s.ps, "--px0": px0, "--px1": px1 } as React.CSSProperties}
      data-testid="rinne-page-head"
      data-rinne-page={page}
      data-outfit={outfit}
    >
      <div className="rn-ph-say">
        <RinneBubble title={title} tone={tone}>
          {children}
        </RinneBubble>
      </div>
      <div className="rn-ph-fig">
        {/* 连线在裁切层外：以前 wire 在 overflow:hidden 的 .rn-ph-fig 里，
            伸向气泡的那段被裁掉、图内那段又被 picture 盖住，整根线看不见 */}
        <span className="rn-wire rn-ph-wire" aria-hidden="true" data-rinne-wire="" />
        <div className="rn-ph-crop">
          <picture key={`${outfit}/${page}`}>
            <source type="image/avif" srcSet={s.avif} />
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={s.webp} width={s.width} height={s.height} alt={s.alt} decoding="async" draggable={false} className={`rn-ph-img ${flip ? "rn-ph-flip" : ""}`} data-rinne-img={`${outfit}/page-${page}`} />
          </picture>
        </div>
      </div>
    </div>
  );
}
