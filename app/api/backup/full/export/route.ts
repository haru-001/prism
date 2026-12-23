import { guard } from "@/lib/server/auth";
import { collectFullBackup, fullBackupFilename } from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 导出完整备份 JSON（全部数据 + 图片 base64），直接下载 */
async function GETHandler() {
  const g = await guard();
  if (g) return g;
  const { backup, json } = await collectFullBackup();
  return new Response(json, {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Content-Disposition": `attachment; filename="${fullBackupFilename(backup.createdAt)}"`,
      "Cache-Control": "no-store",
      "X-Prism-Backup-Truncated": backup.truncated ? String(backup.skippedFiles || 0) : "0",
      "X-Prism-Backup-Counts": encodeURIComponent(JSON.stringify(backup.counts)),
    },
  });
}

export const GET = withDb(GETHandler);
