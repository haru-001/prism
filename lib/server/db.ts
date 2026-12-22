import "server-only";
import fs from "node:fs";
import { Pool, types, type PoolClient, type PoolConfig } from "pg";
import { attachDatabasePool } from "@vercel/functions";
import { env } from "./env";

/**
 * PostgreSQL 连接（Aiven / Neon / Supabase / 自建均可）。
 *
 * - 连接串用服务商给的 URI：postgres://用户:密码@主机:端口/库名?sslmode=require
 *   （postgresql:// 开头也可以；Aiven 的 Service URI、Neon/Supabase 的 pooled 连接串都行）
 * - CA 证书放在 DATABASE_CA_CERT（整段 PEM，或它的 base64），用来校验服务器证书；
 *   没填时连接仍加密（sslmode=require）但不校验，本地连接默认不走 SSL
 * - 每个函数实例只建一个小连接池，挂在 globalThis 上跨请求复用；
 *   用 @vercel/functions 的 attachDatabasePool 让实例在挂起前先把空闲连接关掉，避免连接泄漏
 * - 免费套餐连接数通常很少（Aiven/Neon 免费档十几到几十条），所以池子默认只开 3 条；
 *   用带连接池的地址（Neon 的 -pooler、Supabase 的 6543 端口）时可以适当调大 DB_POOL_SIZE
 *
 * SQL 写法沿用 ? 占位符（IN (?) 传数组会自动展开），在这里统一翻译成 pg 的 $1、$2……
 */

export type Row = Record<string, any>;

export const T = {
  kv: "prism_kv",
  hash: "prism_hash",
  list: "prism_list",
  files: "prism_files",
  usage: "prism_usage",
  logd: "prism_logd",
} as const;

// 改表结构时同步修改 scripts/migrate-mysql-to-postgres.mjs 里的同名 SQL
// 键和字段用 TEXT（PG 的主键索引对长度没有 MySQL 那种 191 字符限制）；
// v 存 JSON 字符串，BYTEA 存图片/视频原件
export const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS ${T.kv} (
    k TEXT NOT NULL,
    v TEXT NOT NULL,
    exp BIGINT NULL,
    PRIMARY KEY (k)
  )`,
  `CREATE INDEX IF NOT EXISTS idx_prism_kv_exp ON ${T.kv} (exp)`,
  `CREATE TABLE IF NOT EXISTS ${T.hash} (
    k TEXT NOT NULL,
    f TEXT NOT NULL,
    v TEXT NOT NULL,
    PRIMARY KEY (k, f)
  )`,
  `CREATE TABLE IF NOT EXISTS ${T.list} (
    id BIGSERIAL PRIMARY KEY,
    k TEXT NOT NULL,
    v TEXT NOT NULL
  )`,
  `CREATE INDEX IF NOT EXISTS idx_prism_list_k_id ON ${T.list} (k, id)`,
  `CREATE TABLE IF NOT EXISTS ${T.files} (
    id VARCHAR(64) NOT NULL,
    mime VARCHAR(64) NOT NULL,
    size INT NOT NULL,
    data BYTEA NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (id)
  )`,
  `CREATE INDEX IF NOT EXISTS idx_prism_files_created ON ${T.files} (created_at)`,
  // 用量统计：按「天 × 模型 × 渠道 × 令牌」聚合，一年也就几千行
  `CREATE TABLE IF NOT EXISTS ${T.usage} (
    day CHAR(10) NOT NULL,
    model VARCHAR(160) NOT NULL,
    channel VARCHAR(120) NOT NULL,
    token VARCHAR(64) NOT NULL,
    requests INT NOT NULL DEFAULT 0,
    fails INT NOT NULL DEFAULT 0,
    in_tok BIGINT NOT NULL DEFAULT 0,
    out_tok BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (day, model, channel, token)
  )`,
  `CREATE INDEX IF NOT EXISTS idx_prism_usage_token ON ${T.usage} (token)`,
  // 日志详情：和日志一样只留最近 500 条，单条已截断控制在几十 KB 内
  `CREATE TABLE IF NOT EXISTS ${T.logd} (
    seq BIGSERIAL PRIMARY KEY,
    id VARCHAR(40) NOT NULL UNIQUE,
    v TEXT NOT NULL
  )`,
];

/** 读 CA 证书：支持整段 PEM、把换行写成 \n 的 PEM、PEM 的 base64，或本地文件路径 DATABASE_CA_FILE */
export function readCa(): string | undefined {
  let v = env.databaseCa.trim();
  if (!v && env.databaseCaFile) {
    try {
      v = fs.readFileSync(env.databaseCaFile, "utf8");
    } catch {
      console.error("[prism] 读不到 DATABASE_CA_FILE：" + env.databaseCaFile);
    }
  }
  if (!v) return undefined;
  if (!v.includes("-----BEGIN")) {
    try {
      const d = Buffer.from(v, "base64").toString("utf8");
      if (d.includes("-----BEGIN")) v = d;
    } catch {}
  }
  v = v.replace(/\\n/g, "\n");
  // 粘贴时换行变成了空格也没关系：把每张证书重新整理成标准 PEM（支持多张证书，服务商轮换 CA 时会给一组）
  const blocks = [...v.matchAll(/-----BEGIN CERTIFICATE-----([\s\S]*?)-----END CERTIFICATE-----/g)];
  if (!blocks.length) return v;
  return blocks
    .map((m) => {
      const body = m[1].replace(/\s+/g, "");
      return `-----BEGIN CERTIFICATE-----\n${body.match(/.{1,64}/g)?.join("\n")}\n-----END CERTIFICATE-----\n`;
    })
    .join("");
}

function safeUrl(s: string): URL | null {
  try {
    return s ? new URL(s) : null;
  } catch {
    return null;
  }
}

export function sslMode(): "verify" | "insecure" | "off" {
  const u = safeUrl(env.databaseUrl);
  if (!u) return "off";
  const mode = (u.searchParams.get("sslmode") || u.searchParams.get("ssl-mode") || "").toLowerCase();
  const local = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(u.hostname);
  if (mode === "disable" || mode === "disabled" || (local && !mode && !readCa())) return "off";
  // verify-ca / verify-full、或填了 CA 证书时做完整校验；require/prefer 没填 CA 时只加密不校验
  if (mode.startsWith("verify") || readCa()) return "verify";
  if (mode || !local) return "insecure";
  return "off";
}

export function poolOptions(): PoolConfig {
  const u = safeUrl(env.databaseUrl);
  if (!u || !/^postgres(ql)?:$/.test(u.protocol))
    throw new Error("DATABASE_URL 不是合法的 PostgreSQL 连接串，应该长这样：postgres://用户:密码@主机:端口/库名?sslmode=require");
  const mode = sslMode();
  const ca = readCa();
  if (mode === "insecure") console.warn("[prism] 没有设置 DATABASE_CA_CERT：数据库连接仍然加密，但不校验服务器证书。建议把服务商的 CA 证书填进去。");
  if (mode === "verify" && !ca) console.warn("[prism] sslmode 要求校验证书但没有 DATABASE_CA_CERT，将用系统 CA 校验（Neon/Supabase 等公网证书可以，Aiven 需要填 CA）。");
  return {
    host: u.hostname.replace(/^\[|\]$/g, ""),
    port: Number(u.port || 5432),
    user: decodeURIComponent(u.username),
    password: decodeURIComponent(u.password),
    database: decodeURIComponent(u.pathname.replace(/^\//, "")) || "postgres",
    ssl: mode === "off" ? undefined : mode === "verify" ? { ca, rejectUnauthorized: true } : { rejectUnauthorized: false },
    max: env.dbPoolSize,
    // 空闲连接留着复用，10 秒没人用再关（重新做 TCP + SSL 握手跨区域时要好几个往返）
    idleTimeoutMillis: 10_000,
    connectionTimeoutMillis: 10_000,
    keepAlive: true,
    keepAliveInitialDelayMillis: 10_000,
    // COUNT(*)/BIGINT 默认返回字符串；这里的值都是毫秒时间戳和计数，远在 2^53 以内，直接转数字
    types: {
      getTypeParser: (oid: number, format?: "text" | "binary") => {
        if (oid === 20) return (v: string) => Number(v); // int8
        if (oid === 1700) return (v: string) => Number(v); // numeric（SUM 的结果）
        return types.getTypeParser(oid, format as "text");
      },
    },
  };
}

const g = globalThis as unknown as { __prismPool?: Pool; __prismSchema?: Promise<void>; __prismDbDown?: { until: number; err: DbDownError } };

export function pool(): Pool {
  if (!g.__prismPool) {
    const p = new Pool(poolOptions());
    // 空闲连接被服务端断开时 pg 会在池子上 emit error，不接住会让整个进程崩掉
    p.on("error", (e) => console.error("[prism] 数据库连接池空闲连接出错", e));
    g.__prismPool = p;
    // 让 Vercel 在实例挂起前等空闲连接关掉（只在 Vercel 上生效）
    try {
      attachDatabasePool(p as unknown as Parameters<typeof attachDatabasePool>[0]);
    } catch (e) {
      console.warn("[prism] attachDatabasePool 失败", e);
    }
  }
  return g.__prismPool;
}

// 只重试「连接用着用着断了」和死锁这类情况；连不上（服务关机）重试也没用
const RETRYABLE = new Set(["ECONNRESET", "EPIPE", "40P01", "55P03", "57P01", "57P02"]);

/**
 * 数据库不可用（免费档被关机/暂停、网络不通、连接数满、账号或证书配置不对）。
 * digest 让 Next.js 在生产环境把错误类型带给前端的 error.tsx，好显示「数据库睡着了」而不是白屏。
 */
export type DbDownKind = "down" | "busy" | "config";
export class DbDownError extends Error {
  readonly kind: DbDownKind;
  readonly code: string;
  readonly digest: string;
  constructor(kind: DbDownKind, code: string, message: string) {
    super(message);
    this.name = "DbDownError";
    this.kind = kind;
    this.code = code;
    this.digest = "PRISM_DB_" + kind.toUpperCase();
  }
}

export function isDbDown(e: unknown): e is DbDownError {
  return e instanceof DbDownError || (e as { name?: string })?.name === "DbDownError";
}

const DOWN_CODES = new Set(["ECONNREFUSED", "ENOTFOUND", "ETIMEDOUT", "EAI_AGAIN", "EHOSTUNREACH", "ENETUNREACH", "ECONNRESET", "EPIPE", "57P03", "57P01", "57P02"]);

function friendly(e: unknown): Error {
  if (isDbDown(e)) return e;
  const err = e as { code?: string; message?: string };
  const code = err?.code || "";
  if (DOWN_CODES.has(code))
    return new DbDownError("down", code, `连不上 PostgreSQL 数据库（${code}）。如果用的是免费套餐，去服务商控制台看看服务是不是被暂停/关机了，恢复后就好。`);
  if (code === "53300" || code === "53400" || /too many clients/i.test(err?.message || ""))
    return new DbDownError("busy", code, `PostgreSQL 的连接数满了（${code}），稍等一会儿再试；也可以把 DB_POOL_SIZE 调小，或改用服务商的连接池地址。`);
  if (code === "28P01" || code === "28000" || code === "3D000")
    return new DbDownError("config", code, "PostgreSQL 用户名、密码或库名不对，检查一下 DATABASE_URL。");
  if (/certificate|self.signed|SSL|TLS/i.test(err?.message || ""))
    return new DbDownError("config", code || "SSL", "PostgreSQL 的 SSL 证书校验没通过：检查 DATABASE_CA_CERT 是不是从服务商控制台复制的完整 CA 证书。原始错误：" + err?.message);
  return e instanceof Error ? e : new Error(String(e));
}

/**
 * 熔断：发现数据库连不上后 15 秒内不再去连（每次连接最多要等 10 秒超时），直接报「数据库睡着了」，页面秒出提示。
 * 「重试」按钮走 pingDb()，不受熔断限制。
 */
const BREAK_MS = 15_000;
function tripped(): DbDownError | null {
  const d = g.__prismDbDown;
  return d && d.until > Date.now() ? d.err : null;
}
function noteResult(e?: unknown) {
  if (e === undefined) {
    g.__prismDbDown = undefined;
    return;
  }
  if (isDbDown(e) && e.kind !== "busy") g.__prismDbDown = { until: Date.now() + BREAK_MS, err: e };
}

/** 真正连一次数据库（不受熔断限制），给「重试」按钮和状态检查用 */
export async function pingDb(): Promise<{ ok: true; ms: number } | { ok: false; error: DbDownError | Error }> {
  const t = Date.now();
  try {
    await pool().query("SELECT 1");
    noteResult();
    return { ok: true, ms: Date.now() - t };
  } catch (e) {
    const err = friendly(e);
    noteResult(err);
    return { ok: false, error: err };
  }
}

/** 建表。不再每个实例启动都先跑一遍：平时直接查，只有查询报「表不存在」时才建表并重试 */
export async function ensureSchema(force = false) {
  if (force) g.__prismSchema = undefined;
  if (!g.__prismSchema) {
    g.__prismSchema = (async () => {
      const p = pool();
      for (const sql of SCHEMA) await p.query(sql);
    })().catch((e) => {
      g.__prismSchema = undefined;
      throw e;
    });
  }
  return g.__prismSchema;
}

const noTable = (e: unknown) => (e as { code?: string })?.code === "42P01";

/** 把 ? 占位符翻译成 $1、$2……；参数是数组时展开成一串占位符（IN (?) 用）。SQL 里不能出现字面量 ? */
export function translate(sql: string, params: unknown[]): { text: string; values: unknown[] } {
  const values: unknown[] = [];
  let i = 0;
  const text = sql.replace(/\?/g, () => {
    const p = params[i++];
    if (Array.isArray(p)) {
      if (!p.length) return "NULL";
      return p.map((v) => `$${values.push(v)}`).join(", ");
    }
    return `$${values.push(p)}`;
  });
  return { text, values };
}

type Runner = <X = Row[]>(sql: string, params?: unknown[]) => Promise<X>;

/** 执行 SQL：表不存在时自动建表；连接被服务端断开（实例被挂起后很常见）时自动重试一次 */
export async function q<R = Row[]>(sql: string, params: unknown[] = []): Promise<R> {
  const down = tripped();
  if (down) throw down;
  try {
    return await qRaw<R>(sql, params);
  } catch (e) {
    noteResult(e);
    throw e;
  }
}

async function qRaw<R>(sql: string, params: unknown[]): Promise<R> {
  let built = false;
  for (let attempt = 0; ; attempt++) {
    try {
      const { text, values } = translate(sql, params);
      const r = await pool().query(text, values);
      if (g.__prismDbDown) noteResult();
      return r.rows as R;
    } catch (e) {
      if (!built && noTable(e)) {
        built = true;
        await ensureSchema(true).catch((x) => {
          throw friendly(x);
        });
        attempt--;
        continue;
      }
      const code = (e as { code?: string })?.code || "";
      if (attempt === 0 && RETRYABLE.has(code)) continue;
      throw friendly(e);
    }
  }
}

/** 在同一条连接上执行一组语句（事务） */
export async function tx<R>(fn: (run: Runner) => Promise<R>): Promise<R> {
  const down = tripped();
  if (down) throw down;
  try {
    return await txRaw(fn);
  } catch (e) {
    noteResult(e);
    throw e;
  }
}

async function txRaw<R>(fn: (run: Runner) => Promise<R>): Promise<R> {
  let built = false;
  for (let attempt = 0; ; attempt++) {
    let conn: PoolClient | null = null;
    try {
      conn = await pool().connect();
      await conn.query("BEGIN");
      const c = conn;
      const out = await fn(async <X>(sql: string, params: unknown[] = []) => {
        const { text, values } = translate(sql, params);
        return (await c.query(text, values)).rows as X;
      });
      await conn.query("COMMIT");
      conn.release();
      return out;
    } catch (e) {
      const code = (e as { code?: string })?.code || "";
      if (conn) {
        try {
          await conn.query("ROLLBACK");
        } catch {}
        // 连接层面的错误把连接销毁，别放回池子；死锁/锁超时只是事务失败，连接还能用
        conn.release(RETRYABLE.has(code) && code !== "40P01" && code !== "55P03" ? (e as Error) : undefined);
      }
      if (!built && noTable(e)) {
        built = true;
        await ensureSchema(true).catch((x) => {
          throw friendly(x);
        });
        attempt--;
        continue;
      }
      if (attempt === 0 && RETRYABLE.has(code)) continue;
      throw friendly(e);
    }
  }
}

/** 用同一条连接跑几条语句，同样受熔断保护、报错转成中文 */
export async function withConn<R>(fn: (run: Runner) => Promise<R>): Promise<R> {
  const down = tripped();
  if (down) throw down;
  let conn: PoolClient | null = null;
  try {
    conn = await pool().connect();
    const c = conn;
    const out = await fn(async <X>(sql: string, params: unknown[] = []) => {
      const { text, values } = translate(sql, params);
      return (await c.query(text, values)).rows as X;
    });
    noteResult();
    return out;
  } catch (e) {
    const err = friendly(e);
    noteResult(err);
    throw err;
  } finally {
    conn?.release();
  }
}
