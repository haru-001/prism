import { guard } from "@/lib/server/auth";
import { bad, readJSON } from "@/lib/server/api";
import { FullBackupError } from "@/lib/server/fullbackup";
import { putChunk } from "@/lib/server/backup-upload";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/** 分片上传导入：一片 { uploadId, index, data } */
async function POSTHandler(req: Request) {
  const g = await guard();
  if (g) return g;
  const b = await readJSON<{ uploadId?: string; index?: number; data?: string }>(req);
  try {
    await putChunk(b?.uploadId, b?.index, b?.data);
    return Response.json({ ok: true });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const POST = withDb(POSTHandler);
