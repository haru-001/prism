import { guard } from "@/lib/server/auth";
import { bad, readJSON } from "@/lib/server/api";
import { FullBackupError, parseFullBackup, restoreFullBackup } from "@/lib/server/fullbackup";
import { finishUpload } from "@/lib/server/backup-upload";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 分片上传导入：传完 { uploadId } → 拼好、校验、整份覆盖恢复 */
async function POSTHandler(req: Request) {
  const g = await guard();
  if (g) return g;
  const b = await readJSON<{ uploadId?: string }>(req);
  try {
    const text = await finishUpload(b?.uploadId);
    const backup = parseFullBackup(text);
    return Response.json({ ok: true, ...(await restoreFullBackup(backup)) });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const POST = withDb(POSTHandler);
