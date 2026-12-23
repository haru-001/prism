import { guard } from "@/lib/server/auth";
import { bad, readJSON } from "@/lib/server/api";
import { FullBackupError, parseFullBackup, restoreFullBackup } from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 导入完整备份（整份覆盖）：{ text: 备份 JSON }。大文件走分片上传（start/chunk/finish） */
async function POSTHandler(req: Request) {
  const g = await guard();
  if (g) return g;
  const b = await readJSON<{ text?: string }>(req);
  if (!b?.text || typeof b.text !== "string") return bad("请先选择备份文件");
  try {
    const backup = parseFullBackup(b.text);
    return Response.json({ ok: true, ...(await restoreFullBackup(backup)) });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const POST = withDb(POSTHandler);
