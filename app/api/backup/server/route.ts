import { guard } from "@/lib/server/auth";
import { bad } from "@/lib/server/api";
import {
  AUTO_INTERVAL_MS,
  SERVER_KEEP,
  FullBackupError,
  backupMaxBytes,
  createServerBackup,
  listServerBackups,
} from "@/lib/server/fullbackup";
import { withDb } from "@/lib/server/dbguard";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** 服务端备份列表 + 配置（上限、保留份数、自动间隔、上次/下次时间） */
async function GETHandler() {
  const g = await guard();
  if (g) return g;
  const backups = await listServerBackups();
  const lastAt = backups[0]?.createdAt || null;
  return Response.json({
    backups,
    keep: SERVER_KEEP,
    intervalDays: Math.round(AUTO_INTERVAL_MS / 86400_000),
    maxMB: Math.round(backupMaxBytes() / 1024 / 1024),
    lastAt,
    nextDueAt: lastAt ? lastAt + AUTO_INTERVAL_MS : null,
  });
}

/** 立即做一份服务端备份 */
async function POSTHandler() {
  const g = await guard();
  if (g) return g;
  try {
    const meta = await createServerBackup("manual");
    return Response.json({ ok: true, backup: meta, backups: await listServerBackups() });
  } catch (e) {
    if (e instanceof FullBackupError) return bad(e.message);
    throw e;
  }
}

export const GET = withDb(GETHandler);
export const POST = withDb(POSTHandler);
