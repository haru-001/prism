/**
 * 站点图标（浏览器标签页 favicon + 安卓「添加到主屏幕」/ PWA 图标）。
 * 内置预设由 scripts/make-icons.mjs 生成到 public/icons/<预设>/；自定义图标上传后在服务端缩放，存进数据库。
 * 浏览器统一从 /api/icon/<文件名> 取，换图标时地址不变，靠 ETag 和 ?v= 版本号刷新。
 */
export const ICON_PRESETS = [
  { id: "prism", name: "棱镜 · 深色", short: "棱镜" },
  { id: "prism-light", name: "棱镜 · 浅色", short: "棱镜浅" },
  { id: "mono", name: "字母 P", short: "字母 P" },
  { id: "rinne-suit", name: "棱音 · 职业装", short: "职业装" },
  { id: "rinne-gown", name: "棱音 · 礼服", short: "礼服" },
  { id: "rinne-qipao", name: "棱音 · 新中式", short: "新中式" },
  { id: "rinne-winter", name: "棱音 · 冬日", short: "冬日" },
  { id: "lapis", name: "Lapis · 青金石", short: "Lapis" },
] as const;

export type IconPresetId = (typeof ICON_PRESETS)[number]["id"];
/** 设置里存的值：预设 id 或 custom（用自己上传的） */
export type IconChoice = IconPresetId | "custom";

export const DEFAULT_ICON: IconPresetId = "prism";

/** /api/icon/ 下的文件名，每个都是 PNG */
export const ICON_FILES = ["32", "180", "192", "512", "maskable-192", "maskable-512"] as const;
export type IconFile = (typeof ICON_FILES)[number];

export function isIconPreset(v: unknown): v is IconPresetId {
  return typeof v === "string" && ICON_PRESETS.some((p) => p.id === v);
}
export function isIconChoice(v: unknown): v is IconChoice {
  return v === "custom" || isIconPreset(v);
}

/** 自定义图标上传限制 */
export const ICON_UPLOAD_MAX = 2 * 1024 * 1024;
export const ICON_UPLOAD_TYPES = ["image/png", "image/svg+xml", "image/webp", "image/jpeg"];

/** 界面图标线条粗细（只存在浏览器里，和主题一样在首帧前生效） */
export const ICON_STROKES = [
  { id: "thin", name: "细", w: 1.5 },
  { id: "regular", name: "标准", w: 1.75 },
  { id: "bold", name: "粗", w: 2.1 },
] as const;
export type IconStroke = (typeof ICON_STROKES)[number]["id"];
export const ICON_STROKE_KEY = "prism-icon-stroke";
