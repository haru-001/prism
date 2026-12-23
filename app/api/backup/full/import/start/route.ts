import { guard } from "@/lib/server/auth";
import { bad, readJSON } from "@/lib/server/api";
import { FullBackupError } from "@/lib/server/fullbackup";
import { startUpload } from "@/lib/server/backup-upload";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/** 分片上传导入：开始 { size, chunks } → { uploadId } */
async function POSTHandler(req: Request) {
  const g = await guard();
  if (g) return g;
  const b = await readJSON<{ size?: number; chunks?: number }>(req);
  try {
    return Response.json({ uploadId: await startUpload(b?.size, b?.chunks) });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const POST = withDb(POSTHandler);
