import "server-only";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import zlib from "node:zlib";
import { env } from "./env";
import { kv, P, storageKind, type KvDump } from "./kv";
import { q, T, type Row } from "./db";
import { readBlob, clearFileCache } from "./files";
import { clearUsageCache, type UsageRow } from "./stats";
import { forgetLibManifestCache } from "./promptlib";
import { randomId } from "./crypto";

/**
 * 完整备份（JSON）+ 服务端每周自动备份，和 backup.ts 的加密备份并存：
 * - 导出：kv/hash/list 全部键（渠道、对话、设置、令牌、图库、日志、预设、提示词、视频配置、图标、访问密码哈希等）
 *   + prism_files 图片/视频二进制（base64）+ Blob 里的图片（按引用抓回来）+ 用量表 + 日志详情
 * - 导入：整份覆盖恢复（备份里没有的现有数据会被删掉），服务端备份索引不受影响
 * - 服务端备份：同一份 JSON gzip 后存 prism_files（id 以 backup- 开头）或本地 .data/backups/，只留最近 4 份
 * - 大小上限 PRISM_BACKUP_MAX_MB（默认 128MB，指 JSON 文件大小）：图片按新→旧装，装不下的跳过并在结果里标明
 */

export const FULL_FORMAT = "prism-full-backup";
export const FULL_VERSION = 1;
export const SERVER_KEEP = 4;
export const AUTO_INTERVAL_MS = 7 * 86400_000;

export function backupMaxBytes(): number {
  const mb = Number(process.env.PRISM_BACKUP_MAX_MB);
  return Math.round((Number.isFinite(mb) && mb >= 1 ? Math.min(mb, 1024) : 128) * 1024 * 1024);
}

export class FullBackupError extends Error {}

/** 不进备份的键：备份自身的索引/上传分片、容量快照、登录失败计数、各种锁和临时任务 */
const EXCLUDE_PREFIXES = [
  P + "backups:",
  P + "backup:",
  P + "dbsize",
  P + "login:fail:",
  P + "auth:setup-lock",
  P + "plib:lock",
  P + "vtask:",
];
/** 覆盖恢复时保留的键（服务端备份索引和正在进行的上传不能被恢复冲掉） */
const KEEP_PREFIXES = [P + "backups:", P + "backup:"];

const INDEX_KEY = P + "backups:index";
const LOCK_KEY = P + "backups:lock";

export interface BackupFileEntry {
  /** prism_files / 本地 prism:file:<id> 的 id（Blob 文件没有） */
  id?: string;
  /** Blob pathname，如 prism/images/xxx.png */
  pathname?: string;
  /** 公开 Blob 的 host（恢复成公开 Blob 或改写引用时用） */
  host?: string;
  access?: "public" | "private";
  mime: string;
  size: number;
  createdAt?: number;
  /** base64 */
  data: string;
}

export interface FullBackup {
  app: "prism";
  format: typeof FULL_FORMAT;
  version: number;
  exportedAt: string;
  createdAt: number;
  counts: Record<string, number>;
  /** 有图片因为超过大小上限没装进来 */
  truncated?: boolean;
  skippedFiles?: number;
  data: {
    kv: Record<string, unknown>;
    hash: Record<string, Record<string, unknown>>;
    list: Record<string, unknown[]>;
    files: BackupFileEntry[];
    usage: UsageRow[];
    logDetails: Record<string, unknown>[];
  };
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

// ===== 导出 =====

/** 从全部数据里找出 Blob 图片引用（私有 b/、公开 bp/、旧数据的公开直链），按 pathname 去重 */
function blobRefs(dump: KvDump): { pathname: string; host?: string; access: "public" | "private" }[] {
  const text = JSON.stringify(dump);
  const found = new Map<string, { pathname: string; host?: string; access: "public" | "private" }>();
  const dec = (s: string) => {
    try {
      return decodeURIComponent(s);
    } catch {
      return s;
    }
  };
  for (const m of text.matchAll(/\/api\/files\/bp\/([a-z0-9-]+\.public\.blob\.vercel-storage\.com)\/(prism\/[^"?\\\s]+)/gi)) {
    const pathname = dec(m[2]);
    found.set(pathname, { pathname, host: m[1].toLowerCase(), access: "public" });
  }
  for (const m of text.matchAll(/https:\/\/([a-z0-9-]+\.public\.blob\.vercel-storage\.com)\/(prism\/[^"?\\\s]+)/gi)) {
    const pathname = dec(m[2]);
    if (!found.has(pathname)) found.set(pathname, { pathname, host: m[1].toLowerCase(), access: "public" });
  }
  for (const m of text.matchAll(/\/api\/files\/b\/(prism\/[^"?\\\s]+)/g)) {
    const pathname = dec(m[1]);
    if (!found.has(pathname)) found.set(pathname, { pathname, access: "private" });
  }
  return [...found.values()];
}

export async function collectFullBackup(): Promise<{ backup: FullBackup; json: string }> {
  const maxBytes = backupMaxBytes();
  const dump = await kv().dump(EXCLUDE_PREFIXES);

  // 本地模式：prism:file:<id> 是图片本体，挪到 files 里统一处理（恢复到 PostgreSQL 也能落表）
  const localFiles: BackupFileEntry[] = [];
  for (const [k, v] of Object.entries(dump.kv)) {
    if (!k.startsWith(P + "file:")) continue;
    const f = v as { mime?: string; data?: string };
    if (typeof f?.data === "string") {
      localFiles.push({ id: k.slice((P + "file:").length), mime: f.mime || "application/octet-stream", size: Buffer.byteLength(f.data, "base64"), data: f.data });
      delete dump.kv[k];
    }
  }
  // 本地模式：同步下来的提示词库文件在 .data/prompt-lib/<ver>/，合成和 PostgreSQL 一样的 kv 键
  if (storageKind() === "local") {
    const root = path.join(process.cwd(), ".data", "prompt-lib");
    const vers = await fs.readdir(root).catch(() => [] as string[]);
    for (const ver of vers) {
      if (!/^[0-9a-f]{6,40}$/.test(ver)) continue;
      for (const name of await fs.readdir(path.join(root, ver)).catch(() => [] as string[])) {
        const m = /^(index|py|p\d{1,3})\.json\.gz$/.exec(name);
        if (!m) continue;
        const buf = await fs.readFile(path.join(root, ver, name)).catch(() => null);
        if (buf) dump.kv[`${P}plib:f:${ver}:${m[1]}`] = buf.toString("base64");
      }
    }
  }

  // 用量 / 日志详情：PostgreSQL 是独立表，本地是 hash；统一成数组，恢复时按目标存储落位
  let usage: UsageRow[] = [];
  let logDetails: Record<string, unknown>[] = [];
  if (storageKind() === "postgres") {
    const [u, d] = await Promise.all([
      q<Row[]>(`SELECT day, model, channel, token, requests, fails, in_tok, out_tok FROM ${T.usage}`),
      q<Row[]>(`SELECT v FROM ${T.logd} ORDER BY seq`),
    ]);
    usage = u.map((r) => ({
      day: String(r.day),
      model: String(r.model),
      channel: String(r.channel),
      token: String(r.token),
      requests: Number(r.requests),
      fails: Number(r.fails),
      inTok: Number(r.in_tok),
      outTok: Number(r.out_tok),
    }));
    logDetails = d.map((r) => JSON.parse(r.v) as Record<string, unknown>);
  } else {
    usage = Object.values(dump.hash[P + "usage"] || {}) as UsageRow[];
    logDetails = Object.values(dump.hash[P + "logd"] || {}) as Record<string, unknown>[];
    delete dump.hash[P + "usage"];
    delete dump.hash[P + "logd"];
  }

  const backup: FullBackup = {
    app: "prism",
    format: FULL_FORMAT,
    version: FULL_VERSION,
    exportedAt: new Date().toISOString(),
    createdAt: Date.now(),
    counts: {},
    data: { kv: dump.kv, hash: dump.hash, list: dump.list, files: [], usage, logDetails },
  };
  // 先算非图片部分的体积，剩下的额度给图片（base64 约放大 4/3）
  let used = Buffer.byteLength(JSON.stringify(backup));
  let skipped = 0;
  const fits = (b64Len: number) => used + b64Len + 256 <= maxBytes;

  // prism_files 里的图片/视频：新的优先装
  if (storageKind() === "postgres") {
    const metas = await q<Row[]>(`SELECT id, mime, size, created_at FROM ${T.files} WHERE id NOT LIKE 'backup-%' ORDER BY created_at DESC`);
    const take: Row[] = [];
    for (const m of metas) {
      const b64Len = Math.ceil(Number(m.size) / 3) * 4;
      if (fits(b64Len)) {
        take.push(m);
        used += b64Len + 256;
      } else skipped++;
    }
    for (let i = 0; i < take.length; i += 50) {
      const part = take.slice(i, i + 50);
      const rows = await q<Row[]>(`SELECT id, data FROM ${T.files} WHERE id IN (?)`, [part.map((m) => m.id)]);
      const byId = new Map(rows.map((r) => [r.id as string, r.data as Buffer]));
      for (const m of part) {
        const buf = byId.get(m.id);
        if (!buf) continue;
        backup.data.files.push({ id: m.id, mime: m.mime, size: Number(m.size), createdAt: Number(m.created_at), data: Buffer.from(buf).toString("base64") });
      }
    }
  }
  for (const f of localFiles) {
    if (fits(f.data.length)) {
      backup.data.files.push(f);
      used += f.data.length + 256;
    } else skipped++;
  }
  // Blob 里的图片：逐个抓回来（抓不到的跳过，引用还在，恢复到原环境仍能打开）
  for (const ref of blobRefs(dump)) {
    try {
      const segs = ref.access === "public" && ref.host ? ["bp", ref.host, ...ref.pathname.split("/")] : ["b", ...ref.pathname.split("/")];
      const r = await readBlob(segs);
      if (!r) {
        skipped++;
        continue;
      }
      const buf = Buffer.from(await new Response(r.body).arrayBuffer());
      const b64Len = Math.ceil(buf.length / 3) * 4;
      if (!fits(b64Len)) {
        skipped++;
        continue;
      }
      used += b64Len + 256;
      backup.data.files.push({ pathname: ref.pathname, host: ref.host, access: ref.access, mime: r.mime, size: buf.length, data: buf.toString("base64") });
    } catch {
      skipped++;
    }
  }

  const convCount = Object.keys(dump.hash[P + "conv:meta"] || {}).length;
  backup.counts = {
    channels: Array.isArray(dump.kv[P + "channels"]) ? (dump.kv[P + "channels"] as unknown[]).length : 0,
    conversations: convCount,
    tokens: Array.isArray(dump.kv[P + "tokens"]) ? (dump.kv[P + "tokens"] as unknown[]).length : 0,
    gallery: (dump.list[P + "gallery"] || []).length,
    logs: (dump.list[P + "logs"] || []).length,
    files: backup.data.files.length,
    usageRows: usage.length,
    logDetails: logDetails.length,
    kvKeys: Object.keys(dump.kv).length,
  };
  if (skipped) {
    backup.truncated = true;
    backup.skippedFiles = skipped;
  }
  return { backup, json: JSON.stringify(backup) };
}

export function fullBackupFilename(createdAt: number): string {
  const d = new Date(createdAt);
  const p = (n: number) => String(n).padStart(2, "0");
  return `prism-full-backup-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}.json`;
}

// ===== 校验（导入的 JSON 不可信，逐项查） =====

const KEY_RE = /^prism:[A-Za-z0-9:_.\-]{1,200}$/;
const FILE_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const PATHNAME_RE = /^prism\/(images|videos)\/[A-Za-z0-9._-]{1,120}$/;
const MIME_RE = /^[\w.+-]+\/[\w.+-]+$/;
const B64_RE = /^[A-Za-z0-9+/]*={0,2}$/;

function checkDeep(v: unknown, depth: number, budget: { n: number }) {
  if (++budget.n > 2_000_000) throw new FullBackupError("备份文件内容太多，不像是 Prism 的备份");
  if (depth > 64) throw new FullBackupError("备份文件嵌套太深，不像是 Prism 的备份");
  if (Array.isArray(v)) {
    for (const x of v) checkDeep(x, depth + 1, budget);
  } else if (isObj(v)) {
    for (const [k, x] of Object.entries(v)) {
      if (k === "__proto__" || k === "constructor" || k === "prototype") throw new FullBackupError("备份文件里有不允许的字段名");
      checkDeep(x, depth + 1, budget);
    }
  }
}

export function parseFullBackup(text: string): FullBackup {
  const maxBytes = backupMaxBytes();
  if (Buffer.byteLength(text) > maxBytes)
    throw new FullBackupError(`备份文件超过上限 ${Math.round(maxBytes / 1024 / 1024)}MB（PRISM_BACKUP_MAX_MB 可调）`);
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new FullBackupError("这不是 Prism 的完整备份文件（JSON 格式不对）");
  }
  if (!isObj(raw) || raw.app !== "prism" || raw.format !== FULL_FORMAT)
    throw new FullBackupError("这不是 Prism 的完整备份文件（格式标识不对）");
  if (typeof raw.version !== "number" || raw.version < 1) throw new FullBackupError("备份文件版本号不对");
  if (raw.version > FULL_VERSION) throw new FullBackupError(`备份文件版本 ${raw.version} 太新，先把 Prism 升级到最新版再导入`);
  const d = raw.data;
  if (!isObj(d) || !isObj(d.kv) || !isObj(d.hash) || !isObj(d.list) || !Array.isArray(d.files))
    throw new FullBackupError("备份文件结构不对（缺 data.kv / hash / list / files）");
  checkDeep(raw, 0, { n: 0 });

  const checkKey = (k: string) => {
    if (!KEY_RE.test(k)) throw new FullBackupError(`备份文件里有不认识的键：${k.slice(0, 60)}`);
    if (EXCLUDE_PREFIXES.some((x) => k.startsWith(x))) throw new FullBackupError(`备份文件里不该有这个键：${k.slice(0, 60)}`);
  };
  for (const k of Object.keys(d.kv)) checkKey(k);
  for (const [k, h] of Object.entries(d.hash)) {
    checkKey(k);
    if (!isObj(h)) throw new FullBackupError(`备份文件里 ${k} 不是哈希结构`);
    for (const f of Object.keys(h)) if (!f || f.length > 200) throw new FullBackupError("备份文件里有过长的哈希字段名");
  }
  for (const [k, arr] of Object.entries(d.list)) {
    checkKey(k);
    if (!Array.isArray(arr) || arr.length > 100_000) throw new FullBackupError(`备份文件里 ${k} 不是列表结构`);
  }
  if (d.files.length > 20_000) throw new FullBackupError("备份文件里的图片数量异常");
  for (const f of d.files as BackupFileEntry[]) {
    if (!isObj(f) || typeof f.data !== "string" || typeof f.mime !== "string" || !MIME_RE.test(f.mime))
      throw new FullBackupError("备份文件里有损坏的图片条目");
    if (f.data.length % 4 !== 0 || !B64_RE.test(f.data)) throw new FullBackupError("备份文件里有损坏的图片数据（base64 不对）");
    if (f.id !== undefined && (typeof f.id !== "string" || !FILE_ID_RE.test(f.id) || f.id.startsWith("backup-")))
      throw new FullBackupError("备份文件里有不允许的图片 id");
    if (f.pathname !== undefined && (typeof f.pathname !== "string" || !PATHNAME_RE.test(f.pathname)))
      throw new FullBackupError("备份文件里有不允许的图片路径");
    if (!f.id && !f.pathname) throw new FullBackupError("备份文件里有没标识的图片条目");
  }
  const usage = Array.isArray(d.usage) ? (d.usage as UsageRow[]) : [];
  if (usage.length > 200_000) throw new FullBackupError("备份文件里的用量行数异常");
  for (const r of usage) {
    if (!isObj(r) || typeof r.day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(r.day) || typeof r.model !== "string" || typeof r.channel !== "string" || typeof r.token !== "string")
      throw new FullBackupError("备份文件里有损坏的用量行");
    for (const n of [r.requests, r.fails, r.inTok, r.outTok]) if (typeof n !== "number" || !Number.isFinite(n) || n < 0) throw new FullBackupError("备份文件里有损坏的用量数字");
  }
  const logDetails = Array.isArray(d.logDetails) ? (d.logDetails as Record<string, unknown>[]) : [];
  if (logDetails.length > 5000) throw new FullBackupError("备份文件里的日志详情数量异常");
  for (const x of logDetails) if (!isObj(x) || typeof x.id !== "string" || !FILE_ID_RE.test(x.id)) throw new FullBackupError("备份文件里有损坏的日志详情");

  return {
    app: "prism",
    format: FULL_FORMAT,
    version: raw.version,
    exportedAt: typeof raw.exportedAt === "string" ? raw.exportedAt : "",
    createdAt: typeof raw.createdAt === "number" ? raw.createdAt : 0,
    counts: isObj(raw.counts) ? (raw.counts as Record<string, number>) : {},
    truncated: raw.truncated === true,
    skippedFiles: typeof raw.skippedFiles === "number" ? raw.skippedFiles : undefined,
    data: {
      kv: d.kv as Record<string, unknown>,
      hash: d.hash as Record<string, Record<string, unknown>>,
      list: d.list as Record<string, unknown[]>,
      files: d.files as BackupFileEntry[],
      usage,
      logDetails,
    },
  };
}

// ===== 恢复（整份覆盖） =====

const EXT: Record<string, string> = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif", "video/mp4": "mp4", "video/webm": "webm" };

/** 把数据里所有字符串中的旧图片引用换成新引用 */
function rewriteRefs(v: unknown, map: Map<string, string>): unknown {
  if (typeof v === "string") {
    let s = v;
    for (const [from, to] of map) if (s.includes(from)) s = s.split(from).join(to);
    return s;
  }
  if (Array.isArray(v)) return v.map((x) => rewriteRefs(x, map));
  if (isObj(v)) {
    const o: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v)) o[k] = rewriteRefs(x, map);
    return o;
  }
  return v;
}

export async function restoreFullBackup(backup: FullBackup): Promise<{ counts: Record<string, number>; relogin: boolean }> {
  const beforePw = await kv().get<string>(P + "auth:pw", { fresh: true }).catch(() => null);
  const data = structuredClone(backup.data);
  const rewrites = new Map<string, string>();
  const dbFiles: { id: string; mime: string; buf: Buffer; createdAt: number }[] = [];

  // 1) 图片先落位：Blob 文件尽量放回 Blob，放不回去就存数据库/本地并改写引用
  for (const f of data.files) {
    const buf = Buffer.from(f.data, "base64");
    if (f.pathname && env.blobToken) {
      const want = f.access === "public" ? "public" : "private";
      let placed: { access: "public" | "private"; host?: string } | null = null;
      for (const access of [want, want === "public" ? "private" : "public"] as const) {
        try {
          const { put } = await import("@vercel/blob");
          const r = await put(f.pathname, buf, { access, contentType: f.mime, token: env.blobToken, addRandomSuffix: false, allowOverwrite: true });
          placed = { access, host: access === "public" ? new URL(r.url).hostname : undefined };
          break;
        } catch {
          /* 换另一种 access 再试 */
        }
      }
      if (placed) {
        if (placed.access !== want) {
          // 公开↔私有变了，引用要跟着改
          if (want === "public" && f.host) rewrites.set(`/api/files/bp/${f.host}/${f.pathname}`, `/api/files/b/${f.pathname}`);
          if (want === "private" && placed.host) rewrites.set(`/api/files/b/${f.pathname}`, `/api/files/bp/${placed.host}/${f.pathname}`);
        }
        continue;
      }
    }
    if (f.pathname) {
      // 没有 Blob（或放不回去）：存成站内文件，引用改到 /api/files/<id>.<ext>
      const id = crypto.createHash("sha256").update(f.pathname).digest("base64url").slice(0, 22);
      dbFiles.push({ id, mime: f.mime, buf, createdAt: f.createdAt || Date.now() });
      const to = `/api/files/${id}.${EXT[f.mime] || "bin"}`;
      rewrites.set(`/api/files/b/${f.pathname}`, to);
      if (f.host) {
        rewrites.set(`/api/files/bp/${f.host}/${f.pathname}`, to);
        rewrites.set(`https://${f.host}/${f.pathname}`, to);
      }
    } else if (f.id) {
      dbFiles.push({ id: f.id, mime: f.mime, buf, createdAt: f.createdAt || Date.now() });
    }
  }
  if (rewrites.size) {
    data.kv = rewriteRefs(data.kv, rewrites) as typeof data.kv;
    data.hash = rewriteRefs(data.hash, rewrites) as typeof data.hash;
    data.list = rewriteRefs(data.list, rewrites) as typeof data.list;
  }

  // 2) 本地模式：提示词库文件写回 .data/prompt-lib，图片写回 prism:file:<id>，用量/日志详情写回 hash
  const plibFiles: { ver: string; name: string; buf: Buffer }[] = [];
  if (storageKind() === "local") {
    for (const [k, v] of Object.entries(data.kv)) {
      const m = /^prism:plib:f:([0-9a-f]{6,40}):(index|py|p\d{1,3})$/.exec(k);
      if (m && typeof v === "string") {
        plibFiles.push({ ver: m[1], name: m[2], buf: Buffer.from(v, "base64") });
        delete data.kv[k];
      }
    }
    for (const f of dbFiles) data.kv[P + "file:" + f.id] = { mime: f.mime, data: f.buf.toString("base64") };
    if (data.usage.length) {
      const h: Record<string, unknown> = {};
      for (const r of data.usage) h[[r.day, r.model, r.channel, r.token].join("\t")] = r;
      data.hash[P + "usage"] = h;
    }
    if (data.logDetails.length) {
      const h: Record<string, unknown> = {};
      for (const x of data.logDetails) h[String(x.id)] = x;
      data.hash[P + "logd"] = h;
    }
  }

  // 3) kv/hash/list 整份覆盖（备份索引保留）
  await kv().replaceAll({ kv: data.kv, hash: data.hash, list: data.list }, KEEP_PREFIXES);

  // 4) PostgreSQL 的独立表整份覆盖（服务端备份文件保留）
  if (storageKind() === "postgres") {
    await q(`DELETE FROM ${T.files} WHERE id NOT LIKE 'backup-%'`);
    for (let i = 0; i < dbFiles.length; i += 50) {
      const part = dbFiles.slice(i, i + 50);
      const ph = part.map(() => "(?, ?, ?, ?, ?)").join(", ");
      await q(
        `INSERT INTO ${T.files} (id, mime, size, data, created_at) VALUES ${ph} ON CONFLICT (id) DO UPDATE SET mime = EXCLUDED.mime, size = EXCLUDED.size, data = EXCLUDED.data, created_at = EXCLUDED.created_at`,
        part.flatMap((f) => [f.id, f.mime, f.buf.length, f.buf, f.createdAt]),
      );
    }
    await q(`DELETE FROM ${T.usage}`);
    for (let i = 0; i < data.usage.length; i += 200) {
      const part = data.usage.slice(i, i + 200);
      const ph = part.map(() => "(?, ?, ?, ?, ?, ?, ?, ?)").join(", ");
      await q(
        `INSERT INTO ${T.usage} (day, model, channel, token, requests, fails, in_tok, out_tok) VALUES ${ph} ON CONFLICT (day, model, channel, token) DO UPDATE SET requests = EXCLUDED.requests, fails = EXCLUDED.fails, in_tok = EXCLUDED.in_tok, out_tok = EXCLUDED.out_tok`,
        part.flatMap((r) => [r.day, r.model.slice(0, 160), r.channel.slice(0, 120), r.token.slice(0, 64), Math.round(r.requests), Math.round(r.fails), Math.round(r.inTok), Math.round(r.outTok)]),
      );
    }
    await q(`DELETE FROM ${T.logd}`);
    for (let i = 0; i < data.logDetails.length; i += 100) {
      const part = data.logDetails.slice(i, i + 100);
      const ph = part.map(() => "(?, ?)").join(", ");
      await q(`INSERT INTO ${T.logd} (id, v) VALUES ${ph} ON CONFLICT (id) DO UPDATE SET v = EXCLUDED.v`, part.flatMap((x) => [String(x.id), JSON.stringify(x)]));
    }
  } else if (plibFiles.length) {
    const root = path.join(process.cwd(), ".data", "prompt-lib");
    await fs.rm(root, { recursive: true, force: true }).catch(() => {});
    for (const f of plibFiles) {
      await fs.mkdir(path.join(root, f.ver), { recursive: true });
      await fs.writeFile(path.join(root, f.ver, f.name + ".json.gz"), f.buf);
    }
  }

  clearFileCache();
  clearUsageCache();
  forgetLibManifestCache();
  const afterPw = typeof data.kv[P + "auth:pw"] === "string" ? (data.kv[P + "auth:pw"] as string) : null;
  return { counts: backup.counts, relogin: !env.accessPassword && beforePw !== afterPw };
}

// ===== 服务端备份（每周自动 + 手动，保留最近 4 份） =====

export interface ServerBackupMeta {
  id: string;
  createdAt: number;
  /** 存储大小（gzip 后字节数） */
  size: number;
  jsonSize: number;
  trigger: "cron" | "auto" | "manual";
  counts: Record<string, number>;
  truncated?: boolean;
  skippedFiles?: number;
}

export async function listServerBackups(): Promise<ServerBackupMeta[]> {
  const idx = (await kv().get<ServerBackupMeta[]>(INDEX_KEY, { fresh: true })) || [];
  return idx.filter((x) => x && typeof x.id === "string").sort((a, b) => b.createdAt - a.createdAt);
}

const localBackupFile = (id: string) => path.join(process.cwd(), ".data", "backups", id + ".json.gz");

async function storeServerBackup(id: string, gz: Buffer, createdAt: number) {
  if (storageKind() === "postgres") {
    await q(`INSERT INTO ${T.files} (id, mime, size, data, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET size = EXCLUDED.size, data = EXCLUDED.data, created_at = EXCLUDED.created_at`, [
      id,
      "application/gzip",
      gz.length,
      gz,
      createdAt,
    ]);
  } else {
    await fs.mkdir(path.dirname(localBackupFile(id)), { recursive: true });
    await fs.writeFile(localBackupFile(id), gz);
  }
}

async function dropServerBackup(id: string) {
  if (storageKind() === "postgres") await q(`DELETE FROM ${T.files} WHERE id = ?`, [id]).catch(() => {});
  else await fs.rm(localBackupFile(id), { force: true }).catch(() => {});
}

export async function readServerBackup(id: string): Promise<string | null> {
  if (!/^backup-[A-Za-z0-9_-]{4,40}$/.test(id)) return null;
  let gz: Buffer | null = null;
  if (storageKind() === "postgres") {
    const rows = await q<Row[]>(`SELECT data FROM ${T.files} WHERE id = ?`, [id]);
    if (rows[0]) gz = Buffer.from(rows[0].data);
  } else {
    gz = await fs.readFile(localBackupFile(id)).catch(() => null);
  }
  if (!gz) return null;
  try {
    return zlib.gunzipSync(gz, { maxOutputLength: backupMaxBytes() + 1024 * 1024 }).toString("utf8");
  } catch {
    throw new FullBackupError("这份服务端备份已损坏，读不出来");
  }
}

/** 做一份服务端备份并轮换到最近 4 份。onlyIfDue 时距上次不足 7 天就跳过（返回 null） */
export async function createServerBackup(trigger: ServerBackupMeta["trigger"], opts?: { onlyIfDue?: boolean }): Promise<ServerBackupMeta | null> {
  if (opts?.onlyIfDue) {
    const last = (await listServerBackups())[0];
    if (last && Date.now() - last.createdAt < AUTO_INTERVAL_MS) return null;
  }
  // 多实例并发时只让一个做备份：锁键 incr 到 1 的那个做，其余跳过；锁 15 分钟自动过期
  const n = await kv().incr(LOCK_KEY, 900);
  if (n > 1) {
    if (opts?.onlyIfDue) return null;
    throw new FullBackupError("正在备份中，稍等一下再试");
  }
  try {
    if (opts?.onlyIfDue) {
      const last = (await listServerBackups())[0];
      if (last && Date.now() - last.createdAt < AUTO_INTERVAL_MS) return null;
    }
    const { backup, json } = await collectFullBackup();
    const gz = zlib.gzipSync(Buffer.from(json, "utf8"), { level: 6 });
    const id = `backup-${Date.now().toString(36)}-${randomId(6)}`;
    await storeServerBackup(id, gz, backup.createdAt);
    const meta: ServerBackupMeta = {
      id,
      createdAt: backup.createdAt,
      size: gz.length,
      jsonSize: Buffer.byteLength(json),
      trigger,
      counts: backup.counts,
      ...(backup.truncated ? { truncated: true, skippedFiles: backup.skippedFiles } : {}),
    };
    const idx = [meta, ...(await listServerBackups()).filter((x) => x.id !== id)];
    const keep = idx.slice(0, SERVER_KEEP);
    await kv().set(INDEX_KEY, keep);
    for (const old of idx.slice(SERVER_KEEP)) await dropServerBackup(old.id);
    return meta;
  } finally {
    await kv().del(LOCK_KEY).catch(() => {});
  }
}

const g = globalThis as unknown as { __prismAutoBackupCheck?: number };

/**
 * 请求时兜底：没有 Cron 的环境（本地、自建、没配 CRON_SECRET）靠它每周备份一次。
 * 登录后的 bootstrap 调用；同一实例每小时最多检查一次，真正备份在后台做，不拖慢请求。
 */
export function maybeAutoBackup() {
  const now = Date.now();
  if (g.__prismAutoBackupCheck && now - g.__prismAutoBackupCheck < 3600_000) return;
  g.__prismAutoBackupCheck = now;
  void import("./defer").then(({ defer }) =>
    defer(async () => {
      await createServerBackup("auto", { onlyIfDue: true });
    }, "每周自动备份"),
  );
}
