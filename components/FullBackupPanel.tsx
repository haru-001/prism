"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArchiveRestore, Download, FileUp, Loader2, RefreshCw } from "lucide-react";
import { toast } from "./ui";
import { api } from "@/lib/client/api";

interface ServerBackup {
  id: string;
  createdAt: number;
  size: number;
  jsonSize: number;
  trigger: "cron" | "auto" | "manual";
  counts: Record<string, number>;
  truncated?: boolean;
  skippedFiles?: number;
}
interface ServerInfo {
  backups: ServerBackup[];
  keep: number;
  intervalDays: number;
  maxMB: number;
  lastAt: number | null;
  nextDueAt: number | null;
}
interface Picked {
  name: string;
  text: string;
  exportedAt: string;
  counts: Record<string, number>;
  truncated?: boolean;
}

const TRIGGER_LABEL = { cron: "每周自动", auto: "每周自动", manual: "手动" } as const;
// 分片大小（字符数）：Vercel 请求体上限约 4.5MB，2MB 一片留足余量
const CHUNK = 2_000_000;

function fmtSize(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
const fmtTime = (ts: number) => new Date(ts).toLocaleString("zh-CN", { hour12: false });

async function download(url: string, fallbackName: string) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) {
    const j = await res.json().catch(() => ({}));
    throw new Error(j.error || `下载失败（${res.status}）`);
  }
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || fallbackName;
  const u = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = u;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 5000);
  return res;
}

/** 完整备份（JSON，含图片）+ 服务端每周自动备份。设置页「备份与恢复」的页签里，tab 决定显示哪一块；两块都不卸载，选好的文件不会因切页签丢掉。 */
export default function FullBackupPanel({ tab }: { tab: "full" | "server" }) {
  const [info, setInfo] = useState<ServerInfo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [picked, setPicked] = useState<Picked | null>(null);
  const [loadErr, setLoadErr] = useState(false);
  const [progress, setProgress] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      setInfo(await api<ServerInfo>("/api/backup/server"));
      setLoadErr(false);
    } catch {
      // 加载失败要说出来，不然下面显示的是默认数字，看着像真的
      setLoadErr(true);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function doExport() {
    if (busy) return;
    setBusy("export");
    try {
      const res = await download("/api/backup/full/export", "prism-full-backup.json");
      const skipped = Number(res.headers.get("x-prism-backup-truncated") || 0);
      toast(skipped ? `完整备份已下载。有 ${skipped} 张图片超过大小上限没装进去` : "完整备份已下载", skipped ? "err" : "ok");
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
    }
  }

  async function onFile(f: File | undefined) {
    setPicked(null);
    if (!f) return;
    if (fileRef.current) fileRef.current.value = ""; // 同一个文件也能重新选
    const maxMB = info?.maxMB || 128;
    if (f.size > maxMB * 1024 * 1024) return toast(`备份文件超过上限 ${maxMB}MB`, "err");
    try {
      const text = await f.text();
      const j = JSON.parse(text) as { app?: string; format?: string; version?: number; exportedAt?: string; counts?: Record<string, number>; truncated?: boolean };
      if (j.app !== "prism" || j.format !== "prism-full-backup") return toast("这不是 Prism 的完整备份文件", "err");
      setPicked({ name: f.name, text, exportedAt: j.exportedAt || "", counts: j.counts || {}, truncated: j.truncated });
    } catch {
      toast("这不是 Prism 的完整备份文件（JSON 格式不对）", "err");
    }
  }

  function afterRestore(relogin: boolean) {
    if (relogin) {
      toast("恢复完成，访问密码已随备份更换，请重新登录", "ok");
      setTimeout(() => (window.location.href = "/login"), 1200);
    } else {
      toast("恢复完成，正在刷新页面", "ok");
      setTimeout(() => window.location.reload(), 800);
    }
  }

  async function doImport() {
    if (!picked || busy) return;
    if (!confirm(`确定导入「${picked.name}」吗？当前全部数据（渠道、对话、设置、令牌、图库、日志、用量）会被这份备份整份覆盖，备份里没有的会被删掉。`)) return;
    setBusy("import");
    try {
      const chunks = Math.max(1, Math.ceil(picked.text.length / CHUNK));
      const { uploadId } = await api<{ uploadId: string }>("/api/backup/full/import/start", { body: { size: picked.text.length, chunks } });
      for (let i = 0; i < chunks; i++) {
        setProgress(chunks > 1 ? `上传中 ${i + 1}/${chunks}` : "上传中");
        await api("/api/backup/full/import/chunk", { body: { uploadId, index: i, data: picked.text.slice(i * CHUNK, (i + 1) * CHUNK) } });
      }
      setProgress("恢复中");
      const r = await api<{ relogin: boolean }>("/api/backup/full/import/finish", { body: { uploadId } });
      setPicked(null);
      if (fileRef.current) fileRef.current.value = "";
      afterRestore(r.relogin);
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
      setProgress("");
    }
  }

  async function doManual() {
    if (busy) return;
    setBusy("manual");
    try {
      const r = await api<{ backups: ServerBackup[] }>("/api/backup/server", { method: "POST" });
      setInfo((prev) => (prev ? { ...prev, backups: r.backups, lastAt: r.backups[0]?.createdAt ?? prev.lastAt } : prev));
      toast("服务端备份已完成", "ok");
      void load();
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(null);
    }
  }

  async function doServerRestore(b: ServerBackup) {
    if (busy) return;
    if (!confirm(`确定恢复到 ${fmtTime(b.createdAt)} 的服务端备份吗？当前全部数据会被整份覆盖，备份里没有的会被删掉。`)) return;
    setBusy("restore:" + b.id);
    try {
      const r = await api<{ relogin: boolean }>(`/api/backup/server/${b.id}/restore`, { method: "POST" });
      afterRestore(r.relogin);
    } catch (e) {
      toast((e as Error).message, "err");
      setBusy(null);
    }
  }

  const c = picked?.counts;
  return (
    <div data-testid="full-backup-panel">
      <div className={tab === "full" ? "" : "hidden"}>
        <div className="label">完整备份（JSON）</div>
        <p className="text-xs leading-relaxed text-muted">含全部数据与图片，导入是整份覆盖。文件上限 {info?.maxMB ?? 128}MB，超出时优先保留较新的图片。</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="btn-primary" onClick={() => void doExport()} disabled={!!busy}>
            {busy === "export" ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />} 导出完整备份
          </button>
          <input ref={fileRef} type="file" accept=".json,application/json" className="hidden" onChange={(e) => void onFile(e.target.files?.[0])} />
          <button className="btn-ghost max-w-full" onClick={() => fileRef.current?.click()} disabled={!!busy} title={picked?.name}>
            <FileUp size={14} className="shrink-0" /> <span className="truncate">{picked ? picked.name : "选择备份文件导入"}</span>
          </button>
        </div>
        {picked && (
          <div className="mt-3 rounded-xl border border-rule bg-soft/50 p-3 text-sm">
            <div className="text-xs leading-relaxed text-muted">
              备份时间：{picked.exportedAt ? fmtTime(Date.parse(picked.exportedAt)) : "未知"}
              {c && ` · 渠道 ${c.channels ?? 0}、对话 ${c.conversations ?? 0}、图库 ${c.gallery ?? 0}、图片 ${c.files ?? 0}、日志 ${c.logs ?? 0}`}
              {picked.truncated && " · 这份备份有图片因超上限未包含"}
            </div>
            <div className="mt-2 flex items-center justify-end gap-2">
              {progress && <span className="text-xs text-muted">{progress}</span>}
              <button className="btn-ghost btn-sm" onClick={() => setPicked(null)} disabled={!!busy}>
                取消
              </button>
              <button className="btn-primary btn-sm" onClick={() => void doImport()} disabled={!!busy}>
                {busy === "import" && <Loader2 size={14} className="animate-spin" />} 确认导入覆盖
              </button>
            </div>
          </div>
        )}
      </div>

      <div className={tab === "server" ? "" : "hidden"}>
        <div className="label">服务端备份</div>
        <p className="text-xs leading-relaxed text-muted">
          {loadErr && !info ? (
            <>
              服务端备份列表没加载出来。{" "}
              <button className="font-semibold text-acc-ink hover:underline" onClick={() => void load()}>
                重试
              </button>
            </>
          ) : (
            <>
              每 {info?.intervalDays ?? 7} 天自动备份一份到服务端，保留最近 {info?.keep ?? 4} 份。
              {info?.lastAt ? `上次：${fmtTime(info.lastAt)}。` : "还没有服务端备份。"}
              {info?.nextDueAt ? `下次预计：${fmtTime(info.nextDueAt)}。` : ""}
            </>
          )}
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="btn-ghost" onClick={() => void doManual()} disabled={!!busy}>
            {busy === "manual" ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} 立即备份
          </button>
        </div>
        {info && info.backups.length > 0 && (
          <ul className="mt-3 divide-y divide-rule rounded-xl border border-rule">
            {info.backups.map((b) => (
              <li key={b.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2.5 text-sm">
                <span className="font-medium">{fmtTime(b.createdAt)}</span>
                <span className="text-xs text-muted">
                  {TRIGGER_LABEL[b.trigger]} · {fmtSize(b.size)}
                  {b.truncated ? ` · ${b.skippedFiles ?? 0} 张图未包含` : ""}
                </span>
                <span className="ml-auto flex gap-1.5">
                  <button
                    className="btn-ghost btn-sm"
                    disabled={!!busy}
                    onClick={async () => {
                      setBusy("download:" + b.id);
                      try {
                        await download(`/api/backup/server/${b.id}`, "prism-full-backup.json");
                      } catch (e) {
                        toast((e as Error).message, "err");
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    {busy === "download:" + b.id ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} 下载
                  </button>
                  <button className="btn-ghost btn-sm" disabled={!!busy} onClick={() => void doServerRestore(b)}>
                    {busy === "restore:" + b.id ? <Loader2 size={13} className="animate-spin" /> : <ArchiveRestore size={13} />} 恢复
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
