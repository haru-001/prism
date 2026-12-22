import { guard } from "@/lib/server/auth";
import { bad } from "@/lib/server/api";
import { withDb } from "@/lib/server/dbguard";
import { getSettings, saveSettings } from "@/lib/server/store";
import { buildCustomIcon, deleteCustomIcon, getCustomIcon, IconError, saveCustomIcon } from "@/lib/server/icon";
import { DEFAULT_ICON, ICON_UPLOAD_MAX } from "@/lib/icons";

export const dynamic = "force-dynamic";

/** 上传自定义图标：请求体就是图片本身（PNG / SVG / WebP / JPG，最大 2MB），服务端缩放出全部尺寸后保存并启用 */
async function POSTHandler(req: Request) {
  const g = await guard();
  if (g) return g;
  const len = Number(req.headers.get("content-length") || 0);
  if (len > ICON_UPLOAD_MAX) return bad("图片太大了，最大 2MB");
  const buf = Buffer.from(await req.arrayBuffer());
  if (!buf.length) return bad("没收到图片");
  if (buf.length > ICON_UPLOAD_MAX) return bad("图片太大了，最大 2MB");
  try {
    const icon = await buildCustomIcon(buf);
    await saveCustomIcon(icon);
    const settings = await saveSettings({ icon: "custom", iconV: icon.v });
    return Response.json({ settings, custom: { v: icon.v, bg: icon.bg } });
  } catch (e) {
    if (e instanceof IconError) return bad(e.message);
    throw e;
  }
}

/** 有没有自定义图标（设置页显示「我的图标」那一格用） */
async function GETHandler() {
  const g = await guard();
  if (g) return g;
  const c = await getCustomIcon();
  return Response.json({ custom: c ? { v: c.v, bg: c.bg } : null });
}

/** 删掉自定义图标；正在用它的话换回默认 */
async function DELETEHandler() {
  const g = await guard();
  if (g) return g;
  await deleteCustomIcon();
  const s = await getSettings({ fresh: true });
  const settings = s.icon === "custom" ? await saveSettings({ icon: DEFAULT_ICON, iconV: DEFAULT_ICON }) : s;
  return Response.json({ settings });
}

export const POST = withDb(POSTHandler);
export const GET = withDb(GETHandler);
export const DELETE = withDb(DELETEHandler);
