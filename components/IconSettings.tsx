"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ImageUp, Loader2, Trash2 } from "lucide-react";
import { useApp } from "./AppContext";
import { toast } from "./ui";
import { api } from "@/lib/client/api";
import type { Settings } from "@/lib/types";
import {
  DEFAULT_ICON,
  ICON_PRESETS,
  ICON_STROKES,
  ICON_STROKE_KEY,
  ICON_UPLOAD_MAX,
  ICON_UPLOAD_TYPES,
  type IconChoice,
  type IconStroke,
} from "@/lib/icons";

/** 设置 →「图标」：站点图标（标签页 + 安卓主屏幕）和界面图标的线条粗细 */
export default function IconSettings() {
  const { settings, updateSettings, patchBoot } = useApp();
  const cur: IconChoice = settings.icon || DEFAULT_ICON;
  const [custom, setCustom] = useState<{ v: string; bg: string } | null>(null);
  const [busy, setBusy] = useState<"up" | "del" | null>(null);
  const [stroke, setStroke] = useState<IconStroke>("regular");
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api<{ custom: { v: string; bg: string } | null }>("/api/icon")
      .then((r) => setCustom(r.custom))
      .catch(() => {});
    setStroke((localStorage.getItem(ICON_STROKE_KEY) as IconStroke) || "regular");
  }, []);

  async function pick(id: IconChoice) {
    if (id === cur) return;
    try {
      await updateSettings({ icon: id });
      toast("站点图标已更换", "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  async function upload(f: File) {
    if (!ICON_UPLOAD_TYPES.includes(f.type)) return toast("只支持 PNG、SVG、WebP、JPG", "err");
    if (f.size > ICON_UPLOAD_MAX) return toast("图片太大了，最大 2MB", "err");
    setBusy("up");
    try {
      const res = await fetch("/api/icon", { method: "POST", headers: { "Content-Type": f.type }, body: f });
      const j = (await res.json().catch(() => null)) as { settings?: Settings; custom?: { v: string; bg: string }; error?: string } | null;
      if (!res.ok || !j?.settings) throw new Error(j?.error || `上传失败（${res.status}）`);
      setCustom(j.custom || null);
      patchBoot((b) => ({ ...b, settings: j.settings! }));
      toast("已换成你上传的图标", "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
      if (file.current) file.current.value = "";
    }
  }

  async function remove() {
    if (!confirm("删除上传的图标？正在用的话会换回默认图标。")) return;
    setBusy("del");
    try {
      const r = await api<{ settings: Settings }>("/api/icon", { method: "DELETE" });
      setCustom(null);
      patchBoot((b) => ({ ...b, settings: r.settings }));
      toast("已删除", "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
    }
  }

  function setStrokePref(s: IconStroke) {
    setStroke(s);
    localStorage.setItem(ICON_STROKE_KEY, s);
    document.documentElement.setAttribute("data-icons", s);
  }

  const tiles: { id: IconChoice; name: string; short: string; src: string }[] = [
    ...ICON_PRESETS.map((p) => ({ id: p.id as IconChoice, name: p.name, short: p.short, src: `/icons/${p.id}/192.png` })),
    ...(custom ? [{ id: "custom" as IconChoice, name: "我上传的", short: "我上传的", src: `/api/icon/192.png?src=custom&v=${custom.v}` }] : []),
  ];
  const active = tiles.find((t) => t.id === cur) || tiles[0];
  const maskSrc = cur === "custom" && custom ? `/api/icon/maskable-192.png?src=custom&v=${custom.v}` : `/icons/${active.id}/maskable-192.png`;

  return (
    <div className="space-y-5">
      <div>
        <div className="label">站点图标</div>
        <div className="grid grid-cols-4 gap-2 sm:grid-cols-[repeat(auto-fill,minmax(68px,1fr))]" role="radiogroup" aria-label="站点图标">
          {tiles.map((t) => {
            const on = t.id === cur;
            return (
              <button
                key={t.id}
                type="button"
                role="radio"
                aria-checked={on}
                aria-label={t.name}
                title={t.name}
                onClick={() => pick(t.id)}
                className={`group relative flex flex-col items-center gap-1.5 rounded-lg border p-2 transition ${on ? "border-acc bg-soft" : "border-rule hover:bg-hover"}`}
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={t.src} alt="" width={40} height={40} loading="lazy" decoding="async" className="h-10 w-10 rounded-[10px] ring-1 ring-black/5 dark:ring-white/10" />
                <span className={`w-full truncate text-center text-[11px] leading-tight ${on ? "text-acc-ink" : "text-muted"}`}>{t.short}</span>
                {on && (
                  <span className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-acc text-white">
                    <Check size={10} style={{ strokeWidth: 3 }} />
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input
            ref={file}
            type="file"
            accept={ICON_UPLOAD_TYPES.join(",")}
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void upload(f);
            }}
          />
          <button type="button" className="btn-ghost btn-sm" onClick={() => file.current?.click()} disabled={!!busy}>
            {busy === "up" ? <Loader2 size={14} className="animate-spin" /> : <ImageUp size={14} />} {custom ? "换一张" : "上传自己的"}
          </button>
          {custom && (
            <button type="button" className="btn-danger btn-sm" onClick={remove} disabled={!!busy}>
              {busy === "del" ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />} 删除上传的
            </button>
          )}
          <span className="text-xs text-muted">PNG / SVG，建议 512×512 以上的方图，最大 2MB</span>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-6 rounded-lg bg-soft px-4 py-3">
        <div className="flex flex-col items-center gap-1.5">
          <div className="flex h-8 items-center gap-1.5 rounded-md border border-rule bg-card px-2 text-xs">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={active.src} alt="" width={16} height={16} className="h-4 w-4" />
            <span className="max-w-24 truncate">Prism · 棱音</span>
          </div>
          <span className="text-[11px] text-muted">浏览器标签页</span>
        </div>
        <div className="flex flex-col items-center gap-1.5">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={maskSrc} alt="" width={48} height={48} className="h-12 w-12 rounded-full ring-1 ring-rule" />
          <span className="text-[11px] text-muted">安卓主屏幕</span>
        </div>
        <p className="min-w-48 flex-1 text-xs leading-relaxed text-muted">
          安卓 Chrome：菜单 →「添加到主屏幕」。已经添加过的图标由 Chrome 自己更新，可能要等一两天；想马上换可以删掉后重新添加。
        </p>
      </div>

      <div>
        <div className="label">界面图标线条</div>
        <div className="flex flex-wrap gap-2">
          {ICON_STROKES.map((s) => (
            <button key={s.id} type="button" className={`chip px-3 py-1.5 text-sm ${stroke === s.id ? "chip-on" : ""}`} onClick={() => setStrokePref(s.id)}>
              <svg viewBox="0 0 24 24" width={16} height={16} fill="none" stroke="currentColor" strokeWidth={s.w} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <circle cx="12" cy="12" r="8" />
                <path d="M8.5 12.5l2.5 2.5 4.5-5" />
              </svg>
              {s.name}
            </button>
          ))}
        </div>
        <p className="mt-2 text-xs text-muted">侧边栏、按钮里的图标统一用一套线条；只在这台设备上生效。</p>
      </div>
    </div>
  );
}
