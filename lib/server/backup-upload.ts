import "server-only";
import { kv, P } from "./kv";
import { randomId } from "./crypto";
import { backupMaxBytes, FullBackupError } from "./fullbackup";

/**
 * 完整备份分片上传：Vercel 函数请求体上限约 4.5MB，带图片的备份通常远超这个数，
 * 所以前端把文件切成约 2MB 一片逐个传，分片暂存 kv（1 小时过期），传完拼起来校验恢复。
 */
const UPLOAD_PREFIX = P + "backup:upload:";
export const MAX_CHUNK_CHARS = 3_000_000;

interface UploadMeta {
  size: number;
  chunks: number;
  at: number;
}

const metaKey = (id: string) => `${UPLOAD_PREFIX}${id}:meta`;
const chunkKey = (id: string, i: number) => `${UPLOAD_PREFIX}${id}:${i}`;
const validId = (id: unknown): id is string => typeof id === "string" && /^[A-Za-z0-9_-]{8,32}$/.test(id);

export async function startUpload(size: unknown, chunks: unknown): Promise<string> {
  const max = backupMaxBytes();
  const n = Number(chunks);
  const sz = Number(size);
  if (!Number.isFinite(sz) || sz <= 0 || sz > max)
    throw new FullBackupError(`备份文件超过上限 ${Math.round(max / 1024 / 1024)}MB（PRISM_BACKUP_MAX_MB 可调）`);
  if (!Number.isInteger(n) || n < 1 || n > Math.ceil(max / 100_000) + 2) throw new FullBackupError("上传分片数不对");
  const id = randomId(16);
  await kv().set(metaKey(id), { size: sz, chunks: n, at: Date.now() } satisfies UploadMeta, { ex: 3600 });
  return id;
}

export async function putChunk(id: unknown, index: unknown, data: unknown): Promise<void> {
  if (!validId(id)) throw new FullBackupError("上传会话不对，请重新选择文件");
  const meta = await kv().get<UploadMeta>(metaKey(id));
  if (!meta) throw new FullBackupError("上传会话已过期，请重新选择文件");
  const i = Number(index);
  if (!Number.isInteger(i) || i < 0 || i >= meta.chunks) throw new FullBackupError("上传分片序号不对");
  if (typeof data !== "string" || data.length > MAX_CHUNK_CHARS) throw new FullBackupError("上传分片太大");
  await kv().set(chunkKey(id, i), data, { ex: 3600 });
}

export async function finishUpload(id: unknown): Promise<string> {
  if (!validId(id)) throw new FullBackupError("上传会话不对，请重新选择文件");
  const meta = await kv().get<UploadMeta>(metaKey(id));
  if (!meta) throw new FullBackupError("上传会话已过期，请重新选择文件");
  try {
    const parts: string[] = [];
    for (let i = 0; i < meta.chunks; i++) {
      const part = await kv().get<string>(chunkKey(id, i));
      if (typeof part !== "string") throw new FullBackupError(`备份文件还没传完（缺第 ${i + 1}/${meta.chunks} 片），请重试`);
      parts.push(part);
    }
    const text = parts.join("");
    if (text.length !== meta.size) throw new FullBackupError("备份文件传输不完整，请重试");
    return text;
  } finally {
    await kv().del(metaKey(id)).catch(() => {});
    for (let i = 0; i < meta.chunks; i++) await kv().del(chunkKey(id, i)).catch(() => {});
  }
}
