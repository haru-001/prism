import { safeEqual } from "@/lib/server/crypto";
import { createServerBackup } from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/**
 * Vercel Cron 每周调用（vercel.json 里配置）：做一份服务端备份，保留最近 4 份。
 * 鉴权：Vercel 会带 Authorization: Bearer <CRON_SECRET>；没配 CRON_SECRET 就拒绝，
 * 免得这个地址被任何人触发（没配时靠登录后 bootstrap 的兜底检查每周备份）。
 */
async function GETHandler(req: Request) {
  const secret = (process.env.CRON_SECRET || "").trim();
  if (!secret)
    return Response.json({ error: "还没配置 CRON_SECRET，Cron 备份未启用" }, { status: 503, headers: { "Cache-Control": "no-store" } });
  const auth = req.headers.get("authorization") || "";
  const token = /^bearer\s+/i.test(auth) ? auth.replace(/^bearer\s+/i, "").trim() : "";
  if (!token || !safeEqual(token, secret)) return Response.json({ error: "未授权" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  const meta = await createServerBackup("cron");
  return Response.json({ ok: true, backup: meta }, { headers: { "Cache-Control": "no-store" } });
}

export const GET = withDb(GETHandler);
