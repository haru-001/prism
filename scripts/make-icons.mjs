// 生成内置站点图标预设：public/icons/<预设>/<尺寸>.png
// 用法：node scripts/make-icons.mjs   （只在改了预设时跑一次，产物随仓库提交）
// 每个预设出 32（浏览器标签页）、180（apple-touch，安卓有的启动器也读）、192 / 512（PWA）
// 以及 maskable-192 / maskable-512（安卓自适应图标：内容缩进安全区，四周铺满底色）。
import sharp from "sharp";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const out = path.join(root, "public", "icons");
const assets = JSON.parse(fs.readFileSync(path.join(root, "lib", "rinne-assets.json"), "utf8"));

const SIZES = [32, 180, 192, 512];

// 棱镜标志（和 components/Logo.tsx 同一个图形）
const prismSvg = (bg, fg) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" fill="${bg}"/>
<line x1="6" y1="35" x2="25" y2="35" stroke="${fg}" stroke-width="3" stroke-linecap="round" opacity=".9"/>
<path d="M32 14 L48 44 L16 44 Z" fill="${fg}"/>
<line x1="40" y1="30" x2="58" y2="22" stroke="#a78bfa" stroke-width="3" stroke-linecap="round"/>
<line x1="41" y1="34" x2="58" y2="34" stroke="#60a5fa" stroke-width="3" stroke-linecap="round"/>
<line x1="40" y1="38" x2="58" y2="46" stroke="#2dd4bf" stroke-width="3" stroke-linecap="round"/></svg>`;

// 字母标：只画几何图形（不依赖字体），「P」由竖线 + 半圆组成
const monoSvg = (bg, fg) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" fill="${bg}"/>
<path d="M24 46 V18 H34 a9 9 0 0 1 0 18 H24" fill="none" stroke="${fg}" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>
<circle cx="44" cy="45" r="3.2" fill="#8b8dff"/></svg>`;

const rinneAvatar = (outfit) => {
  const h = assets.outfits[outfit].welcome.f[5];
  return path.join(root, "public", "img", "rinne", outfit, `welcome-avatar-2x.${h}.webp`);
};

/** 圆角方块里放一张图；maskable 时内容缩到 80%（安全区），bottom=true 时贴底（头像下沿是肩膀，贴底才不像悬空） */
async function compose(src, size, { bg, radius, scale = 1, maskable = false, bottom = false }) {
  const inner = Math.round(size * (maskable ? 0.8 : scale));
  const img = await sharp(src, { density: 384 }).resize(inner, inner, { fit: "cover", kernel: "lanczos3" }).png().toBuffer();
  const r = maskable ? 0 : Math.round(size * radius);
  const base = Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}"><rect width="${size}" height="${size}" rx="${r}" fill="${bg}"/></svg>`);
  const off = Math.round((size - inner) / 2);
  let buf = await sharp(base).composite([{ input: img, left: off, top: bottom && maskable ? size - inner : off }]).png().toBuffer();
  if (r) {
    // 圆角外面要透明：用圆角矩形做蒙版
    const mask = Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}"><rect width="${size}" height="${size}" rx="${r}" fill="#fff"/></svg>`);
    buf = await sharp(buf).composite([{ input: mask, blend: "dest-in" }]).png().toBuffer();
  }
  return sharp(buf).png({ compressionLevel: 9, palette: true, quality: 90, effort: 10 }).toBuffer();
}

const PRESETS = {
  prism: { src: Buffer.from(prismSvg("#1f1f23", "#ffffff")), bg: "#1f1f23", radius: 0.22 },
  "prism-light": { src: Buffer.from(prismSvg("#ffffff", "#1f1f23")), bg: "#ffffff", radius: 0.22 },
  mono: { src: Buffer.from(monoSvg("#1f1f23", "#ffffff")), bg: "#1f1f23", radius: 0.22 },
  "rinne-suit": { src: rinneAvatar("suit"), bg: "#ecebf2", radius: 0.5 },
  "rinne-gown": { src: rinneAvatar("gown"), bg: "#e8eaf2", radius: 0.5 },
  "rinne-qipao": { src: rinneAvatar("qipao"), bg: "#f2ebe8", radius: 0.5 },
  "rinne-winter": { src: rinneAvatar("winter"), bg: "#ebeef0", radius: 0.5 },
  lapis: { src: rinneAvatar("lapis"), bg: "#e9e7f2", radius: 0.5 },
};

for (const [id, p] of Object.entries(PRESETS)) {
  const dir = path.join(out, id);
  fs.mkdirSync(dir, { recursive: true });
  // 头像类：圆形；图形类：圆角方块（图形本身是满版的，scale=1）
  for (const s of SIZES) fs.writeFileSync(path.join(dir, `${s}.png`), await compose(p.src, s, { bg: p.bg, radius: s === 180 ? 0 : p.radius }));
  for (const s of [192, 512]) fs.writeFileSync(path.join(dir, `maskable-${s}.png`), await compose(p.src, s, { bg: p.bg, radius: 0, maskable: true, bottom: id.startsWith("rinne-") || id === "lapis" }));
  console.log("ok", id);
}
