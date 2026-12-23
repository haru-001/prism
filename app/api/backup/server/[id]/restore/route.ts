import { guard } from "@/lib/server/auth";
import { bad } from "@/lib/server/api";
import { FullBackupError, parseFullBackup, readServerBackup, restoreFullBackup } from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 从一份服务端备份整份覆盖恢复 */
async function POSTHandler(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const g = await guard();
  if (g) return g;
  const { id } = await ctx.params;
  try {
    const json = await readServerBackup(id);
    if (!json) return bad("这份服务端备份不存在", 404);
    const backup = parseFullBackup(json);
    return Response.json({ ok: true, ...(await restoreFullBackup(backup)) });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const POST = withDb(POSTHandler);
