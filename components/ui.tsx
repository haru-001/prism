"use client";
import { RinneFigure } from "./rinne/RinneFigure";
import { useRinne } from "./rinne/RinneProvider";

import { useEffect, useState } from "react";
import { Menu, X } from "lucide-react";
import type { Cap, ChannelType } from "@/lib/types";
import { brandOf } from "@/lib/models";
import { IdolAvatar } from "./Logo";
import { useApp } from "./AppContext";

export function Toggle({ on, onChange, disabled, label }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label?: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50 ${on ? "bg-acc" : "bg-rule-strong"}`}
    >
      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-all ${on ? "left-[22px]" : "left-0.5"}`} />
    </button>
  );
}

export function CapTags({ caps }: { caps: Cap[] }) {
  return (
    <span className="inline-flex gap-1">
      {caps.includes("chat") && <span className="tag-chat">对话</span>}
      {caps.includes("vision") && <span className="tag-vision">识图</span>}
      {caps.includes("image") && <span className="tag-image">生图</span>}
    </span>
  );
}

export function ModelAvatar({ model, type, size = 28 }: { model?: string; type?: ChannelType; size?: number }) {
  const b = brandOf(model, type);
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center rounded-lg font-bold text-white"
      style={{ width: size, height: size, background: b.color, fontSize: size * 0.45 }}
    >
      {b.letter}
    </span>
  );
}

export function Modal({
  open,
  onClose,
  title,
  children,
  wide,
}: {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  children: React.ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const on = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/45 p-0 sm:items-center sm:p-4" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : undefined}
        className={`card max-h-[92dvh] w-full overflow-hidden rounded-b-none shadow-lg sm:rounded-2xl ${wide ? "sm:max-w-2xl" : "sm:max-w-lg"} flex flex-col`}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-rule px-4 py-3 sm:px-5">
          <div className="min-w-0 truncate text-[15px] font-semibold">{title}</div>
          <button className="rounded-md p-1.5 text-muted transition-colors hover:bg-hover hover:text-ink" onClick={onClose} aria-label="关闭">
            <X size={18} />
          </button>
        </div>
        <div className="scroll-thin overflow-y-auto p-4 sm:p-5">{children}</div>
      </div>
    </div>
  );
}

/** 棱音说话的小气泡 */
export function IdolSay({ children, className = "", size = 36 }: { children: React.ReactNode; className?: string; size?: number }) {
  return (
    <div className={`flex items-start gap-3 ${className}`}>
      <IdolAvatar size={size} />
      <div className="rounded-xl rounded-tl-sm border border-rule bg-card px-3.5 py-2.5 text-sm leading-relaxed text-ink">{children}</div>
    </div>
  );
}

/** 空白页的棱音：显示立绘时用「静候」的半身像，关掉时退回头像 */
function EmptyFigure() {
  const { show } = useRinne();
  // rn-chat-fig 给出 --H 高度；只写 rn-empty-fig 时容器是 0×0，人物被 overflow 裁没（图库/渠道/日志/画图空状态都中招）
  return show ? <RinneFigure mood="waiting" size="chat" standalone className="rn-chat-fig rn-empty-fig" /> : <IdolAvatar size={88} />;
}

/** 空白页：棱音 + 一句话 */
export function Empty({ text, children }: { text: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
      <EmptyFigure />
      <p className="max-w-xs text-sm leading-relaxed text-muted text-balance">{text}</p>
      {children}
    </div>
  );
}

export function PageHeader({ title, sub, right }: { title: string; sub?: string; right?: React.ReactNode }) {
  const { setSidebarOpen } = useApp();
  return (
    <header className="sticky top-0 z-20 flex min-h-14 items-center gap-2 border-b border-rule bg-ground/90 px-3 py-2.5 backdrop-blur-md sm:gap-3 sm:px-4 md:px-8">
      <button className="-ml-1 rounded-md p-2 text-muted transition-colors hover:bg-hover hover:text-ink md:hidden" onClick={() => setSidebarOpen(true)} aria-label="打开菜单">
        <Menu size={20} />
      </button>
      <div className="min-w-0 flex-1">
        <h1 className="truncate text-[17px] font-semibold leading-tight tracking-tight">{title}</h1>
        {sub && <p className="mt-0.5 truncate text-xs text-muted">{sub}</p>}
      </div>
      {right}
    </header>
  );
}

// ===== 轻量 toast =====
type ToastItem = { id: number; text: string; kind: "ok" | "err" | "info"; fig?: boolean };
/** 同一类 toast 30 秒内只有第一条配立绘，连续触发时后面的只显示文字，不挤满屏幕 */
const lastFig: Record<ToastItem["kind"], number> = { ok: 0, err: 0, info: 0 };
const listeners = new Set<(t: ToastItem) => void>();
let seq = 0;
export function toast(text: string, kind: ToastItem["kind"] = "info") {
  const now = Date.now();
  const fig = now - lastFig[kind] > 30_000;
  if (fig) lastFig[kind] = now;
  const t = { id: ++seq, text, kind, fig };
  listeners.forEach((l) => l(t));
}

export function Toaster() {
  const { show } = useRinne();
  const [items, setItems] = useState<ToastItem[]>([]);
  useEffect(() => {
    const on = (t: ToastItem) => {
      // 最多同时叠 3 条，连续触发时旧的先让位，不遮住页首操作区
      setItems((x) => [...x, t].slice(-3));
      // 长提示多留一会儿读完；点一下可以提前关掉
      setTimeout(() => setItems((x) => x.filter((i) => i.id !== t.id)), Math.min(8000, 3200 + Math.max(0, t.text.length - 24) * 70));
    };
    listeners.add(on);
    return () => {
      listeners.delete(on);
    };
  }, []);
  return (
    <div className="pointer-events-none fixed left-1/2 top-4 z-[60] flex -translate-x-1/2 flex-col items-center gap-2">
      {items.map((t) => (
        <div
          key={t.id}
          role="status"
          onClick={() => setItems((x) => x.filter((i) => i.id !== t.id))}
          className={`pointer-events-auto flex cursor-pointer max-w-[calc(100vw-24px)] items-end gap-1 overflow-hidden rounded-xl border border-rule bg-card pr-4 text-sm shadow-lg ${t.fig && show ? "" : "pl-4"} ${
            t.kind === "err" ? "text-bad" : t.kind === "ok" ? "text-ok" : "text-ink"
          }`}
          data-testid="toast"
        >
          {/* toast 配一张小立绘（150px 档的专用小图，不拿大图缩小） */}
          {t.fig && show ? <RinneFigure mood={t.kind === "err" ? "error" : t.kind === "ok" ? "success" : "guide"} size="xs" className="rn-toast-fig shrink-0" standalone /> : null}
          <span className={`min-w-0 max-w-[60vw] break-words sm:max-w-xs ${t.fig && show ? "mb-4" : "my-3"}`}>{t.text}</span>
        </div>
      ))}
    </div>
  );
}

export function copyText(text: string, okMsg = "已复制") {
  void navigator.clipboard
    .writeText(text)
    .then(() => toast(okMsg, "ok"))
    .catch(() => toast("复制失败，请手动选中复制", "err"));
}
