import { readIcon } from "@/lib/server/icon";
import { ICON_FILES, type IconFile } from "@/lib/icons";

export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ file: string }> };

/**
 * 站点图标（公开，不需要登录：登录页的标签页和安卓主屏幕也要用）。
 * /api/icon/32.png、/api/icon/maskable-512.png ……
 * - 带 ?v=当前版本：浏览器缓存 7 天（换图标后版本号变，地址就变）
 * - 不带版本：缓存 5 分钟，之后用 ETag 回源确认（304，不传图片本身）
 * - ?src=custom&v=哈希：设置页预览自己上传的那张
 */
export async function GET(req: Request, ctx: Ctx) {
  const { file } = await ctx.params;
  const name = file.replace(/\.png$/, "") as IconFile;
  if (!ICON_FILES.includes(name)) return new Response("not found", { status: 404 });
  const sp = new URL(req.url).searchParams;
  const want = sp.get("v") || undefined;
  // ?src=custom：设置页预览上传的那张（不一定是正在用的）
  const preview = sp.get("src") === "custom" ? "custom" : undefined;
  let icon;
  try {
    icon = await readIcon(name, want, preview);
  } catch {
    icon = null;
  }
  if (!icon) return new Response("not found", { status: 404, headers: { "Cache-Control": "no-store" } });
  const cache = want && want === icon.v ? "public, max-age=604800" : "public, max-age=300, stale-while-revalidate=86400";
  const headers = { "Cache-Control": cache, ETag: icon.etag, "Content-Type": "image/png", "X-Content-Type-Options": "nosniff" };
  if (req.headers.get("if-none-match") === icon.etag) return new Response(null, { status: 304, headers });
  return new Response(new Uint8Array(icon.buf), { headers: { ...headers, "Content-Length": String(icon.buf.length) } });
}
