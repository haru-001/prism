import { guard } from "@/lib/server/auth";
import { bad } from "@/lib/server/api";
import { FullBackupError, fullBackupFilename, listServerBackups, readServerBackup } from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 下载一份服务端备份（JSON，和导出文件同格式） */
async function GETHandler(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const g = await guard();
  if (g) return g;
  const { id } = await ctx.params;
  try {
    const json = await readServerBackup(id);
    if (!json) return bad("这份服务端备份不存在", 404);
    const meta = (await listServerBackups()).find((x) => x.id === id);
    return new Response(json, {
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Disposition": `attachment; filename="${fullBackupFilename(meta?.createdAt || Date.now())}"`,
        "Cache-Control": "no-store",
      },
    });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const GET = withDb(GETHandler);
