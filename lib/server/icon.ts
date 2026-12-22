import "server-only";
import fs from "node:fs/promises";
import path from "node:path";
import crypto from "node:crypto";
import { kv, P } from "./kv";
import { getSettings } from "./store";
import { DEFAULT_ICON, ICON_FILES, isIconPreset, type IconChoice, type IconFile } from "../icons";

/**
 * 站点图标的读取和生成。
 * - 内置预设：public/icons/<预设>/<文件>.png（scripts/make-icons.mjs 生成，部署时由 next.config.ts 打进 /api/icon 的函数包）
 * - 自定义：上传后用 sharp 缩放出全部尺寸，以 base64 存在 KV 的 prism:icon:custom 里（一共几十 KB）
 * 读出的字节按「选择 + 版本 + 文件名」缓存在实例内存里，图标请求基本不碰数据库以外的东西。
 */

export const ICON_KEY = P + "icon:custom";

export interface CustomIcon {
  /** 内容哈希（10 位），也是浏览器缓存用的版本号 */
  v: string;
  at: number;
  /** maskable / 180 图标铺的底色 */
  bg: string;
  files: Record<IconFile, string>;
}

export function isCustomIcon(x: unknown): x is CustomIcon {
  const c = x as CustomIcon;
  return !!c && typeof c.v === "string" && typeof c.bg === "string" && !!c.files && ICON_FILES.every((f) => typeof c.files[f] === "string");
}

const mem = new Map<string, { buf: Buffer; etag: string }>();
const etagOf = (b: Buffer) => `"${crypto.createHash("sha1").update(b).digest("hex").slice(0, 16)}"`;

async function presetFile(id: string, file: IconFile) {
  const k = `p:${id}:${file}`;
  const hit = mem.get(k);
  if (hit) return hit;
  const buf = await fs.readFile(path.join(process.cwd(), "public", "icons", id, `${file}.png`));
  const v = { buf, etag: etagOf(buf) };
  mem.set(k, v);
  return v;
}

export async function getCustomIcon(opts?: { fresh?: boolean }) {
  const c = await kv().get<CustomIcon>(ICON_KEY, opts);
  return isCustomIcon(c) ? c : null;
}

/** 当前图标的版本号（放进 URL 的 ?v=），读不到数据库时退回默认预设 */
export function iconVersion(choice: IconChoice | undefined, v: string | undefined) {
  if (choice === "custom" && v) return v;
  return isIconPreset(choice) ? choice : DEFAULT_ICON;
}

/**
 * 取一个图标文件；want 是请求带的 ?v=，和当前版本对不上时直接读库再确认一次（可能别的实例刚换了图标）。
 * preview：设置页预览「我的图标」用，不管当前选的是哪个，都取上传的那张（没上传过返回 null）。
 */
export async function readIcon(file: IconFile, want?: string, preview?: "custom"): Promise<{ buf: Buffer; etag: string; v: string } | null> {
  let choice: IconChoice = DEFAULT_ICON;
  let v: string = DEFAULT_ICON;
  if (preview === "custom") {
    const c = await getCustomIcon({ fresh: true }).catch(() => null);
    if (!c) return null;
    const buf = Buffer.from(c.files[file], "base64");
    return { buf, etag: etagOf(buf), v: c.v };
  }
  try {
    let s = await getSettings();
    if (want && iconVersion(s.icon, s.iconV) !== want) s = await getSettings({ fresh: true });
    v = iconVersion(s.icon, s.iconV);
    choice = s.icon === "custom" ? "custom" : (v as IconChoice);
  } catch {
    // 数据库睡着了：标签页图标不该跟着坏，用默认的
  }
  if (choice === "custom") {
    const k = `c:${v}:${file}`;
    const hit = mem.get(k);
    if (hit) return { ...hit, v };
    const c = await getCustomIcon().catch(() => null);
    if (c && c.v === v) {
      const buf = Buffer.from(c.files[file], "base64");
      const e = { buf, etag: etagOf(buf) };
      mem.set(k, e);
      return { ...e, v };
    }
    v = DEFAULT_ICON;
    choice = DEFAULT_ICON;
  }
  return { ...(await presetFile(choice, file)), v };
}

export class IconError extends Error {}

/** 把上传的图片做成全部尺寸。SVG 在服务端栅格化，原文件不会再发给浏览器（避免 SVG 里的脚本） */
export async function buildCustomIcon(input: Buffer): Promise<CustomIcon> {
  const sharp = (await import("sharp")).default;
  let meta;
  try {
    meta = await sharp(input, { density: 300, limitInputPixels: 40_000_000 }).metadata();
  } catch {
    throw new IconError("读不出这张图片，换一张 PNG 或 SVG 试试");
  }
  if (!meta.width || !meta.height) throw new IconError("读不出图片尺寸");
  if (!["png", "svg", "webp", "jpeg"].includes(meta.format || "")) throw new IconError("只支持 PNG、SVG、WebP、JPG");
  // SVG 按 512 的目标尺寸提高渲染密度，避免先渲染成小图再放大发虚
  const density = meta.format === "svg" ? Math.min(2400, Math.max(72, Math.ceil((72 * 512) / Math.min(meta.width, meta.height)))) : undefined;
  const src = () => sharp(input, { density, limitInputPixels: 40_000_000 }).rotate();

  // 底色：左上角不透明就用它（多半是图片自带的底），否则用白色
  const px = await src().resize(16, 16, { fit: "fill" }).ensureAlpha().raw().toBuffer();
  const bg = px[3] >= 250 ? "#" + [px[0], px[1], px[2]].map((n) => n.toString(16).padStart(2, "0")).join("") : "#ffffff";

  const any = (s: number) =>
    src().resize(s, s, { fit: "contain", background: { r: 0, g: 0, b: 0, alpha: 0 }, kernel: "lanczos3" }).png({ compressionLevel: 9, palette: true, quality: 90 }).toBuffer();
  const flat = async (s: number, ratio: number) => {
    const inner = Math.round(s * ratio);
    const img = await src().resize(inner, inner, { fit: "contain", background: { r: 0, g: 0, b: 0, alpha: 0 } }).png().toBuffer();
    return sharp({ create: { width: s, height: s, channels: 4, background: bg } })
      .composite([{ input: img, gravity: "center" }])
      .png({ compressionLevel: 9, palette: true, quality: 90 })
      .toBuffer();
  };
  const out: Record<string, Buffer> = {
    "32": await any(32),
    "180": await flat(180, 1),
    "192": await any(192),
    "512": await any(512),
    "maskable-192": await flat(192, 0.8),
    "maskable-512": await flat(512, 0.8),
  };
  const v = crypto.createHash("sha1").update(out["512"]).digest("hex").slice(0, 10);
  const files = Object.fromEntries(ICON_FILES.map((f) => [f, out[f].toString("base64")])) as Record<IconFile, string>;
  return { v, at: Date.now(), bg, files };
}

export async function saveCustomIcon(c: CustomIcon) {
  await kv().set(ICON_KEY, c);
}

export async function deleteCustomIcon() {
  await kv().del(ICON_KEY);
}
