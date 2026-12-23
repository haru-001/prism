import "server-only";
import fs from "node:fs";
import path from "node:path";
import { env } from "./env";
import { q, tx, T, type Row } from "./db";

/**
 * 极简 KV 抽象（接口沿用最初的 Redis 风格）：线上用 PostgreSQL，
 * 本地没配 DATABASE_URL 时落到 .data/kv.json，方便开发和测试。
 */
export interface KV {
  /** fresh: 跳过内存缓存直接读库（读-改-写时用，避免拿旧数据覆盖别的实例刚写的内容） */
  get<T>(key: string, opts?: { fresh?: boolean }): Promise<T | null>;
  /** 一次往返读多个普通键 */
  mget(keys: string[], opts?: { fresh?: boolean }): Promise<Record<string, unknown>>;
  set(key: string, value: unknown, opts?: { ex?: number }): Promise<void>;
  del(key: string): Promise<void>;
  incr(key: string, exSeconds?: number): Promise<number>;
  lpush(key: string, value: unknown, maxLen: number): Promise<void>;
  lrange<T>(key: string, start: number, stop: number): Promise<T[]>;
  hset(key: string, field: string, value: unknown): Promise<void>;
  hget<T>(key: string, field: string): Promise<T | null>;
  hdel(key: string, field: string): Promise<void>;
  hgetall<T>(key: string): Promise<Record<string, T>>;
  /** 全量导出（完整备份用）：list 每项按「新→旧」排列；excludePrefixes 命中的键不导出，带过期时间的键也不导出 */
  dump(excludePrefixes: string[]): Promise<KvDump>;
  /** 全量覆盖恢复：删掉现有 prism: 键（keepPrefixes 命中的保留，如服务端备份索引），再写入 dump 的内容 */
  replaceAll(data: KvDump, keepPrefixes: string[]): Promise<void>;
}

/** kv/hash/list 三类数据的全量快照（完整备份的骨架） */
export interface KvDump {
  kv: Record<string, unknown>;
  hash: Record<string, Record<string, unknown>>;
  list: Record<string, unknown[]>;
}

export const P = "prism:";

const J = (v: unknown) => (v === undefined ? "null" : JSON.stringify(v));
const parse = <T,>(s: string): T => JSON.parse(s) as T;

/** PostgreSQL：三张表分别存普通键、哈希和列表 */
class PostgresKV implements KV {
  private sweep() {
    // 偶尔顺手清掉过期的键（只有登录失败计数这类键会过期）
    if (Math.random() < 0.02) q(`DELETE FROM ${T.kv} WHERE exp IS NOT NULL AND exp < ?`, [Date.now()]).catch(() => {});
  }
  async get<T>(key: string) {
    const rows = await q<Row[]>(`SELECT v, exp FROM ${T.kv} WHERE k = ?`, [key]);
    const r = rows[0];
    if (!r) return null;
    if (r.exp != null && Number(r.exp) < Date.now()) {
      await q(`DELETE FROM ${T.kv} WHERE k = ? AND exp < ?`, [key, Date.now()]);
      return null;
    }
    return parse<T>(r.v);
  }
  async mget(keys: string[]) {
    const out: Record<string, unknown> = {};
    if (!keys.length) return out;
    const rows = await q<Row[]>(`SELECT k, v, exp FROM ${T.kv} WHERE k IN (?)`, [keys]);
    const now = Date.now();
    for (const k of keys) out[k] = null;
    for (const r of rows) if (r.exp == null || Number(r.exp) >= now) out[r.k] = parse(r.v);
    return out;
  }
  async set(key: string, value: unknown, opts?: { ex?: number }) {
    const exp = opts?.ex ? Date.now() + opts.ex * 1000 : null;
    await q(`INSERT INTO ${T.kv} (k, v, exp) VALUES (?, ?, ?) ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v, exp = EXCLUDED.exp`, [key, J(value), exp]);
    if (exp) this.sweep();
  }
  async del(key: string) {
    // 一个键只会在其中一张表里；三条删除并行发出，只等一个往返（原来是事务里串行 5 次往返）
    await Promise.all([
      q(`DELETE FROM ${T.kv} WHERE k = ?`, [key]),
      q(`DELETE FROM ${T.hash} WHERE k = ?`, [key]),
      q(`DELETE FROM ${T.list} WHERE k = ?`, [key]),
    ]);
  }
  async incr(key: string, exSeconds?: number) {
    const now = Date.now();
    const exp = exSeconds ? now + exSeconds * 1000 : null;
    return tx(async (run) => {
      // 已过期的键按新键处理：从 1 开始，重新计时
      await run(
        `INSERT INTO ${T.kv} (k, v, exp) VALUES (?, '1', ?) ON CONFLICT (k) DO UPDATE SET
           v = CASE WHEN ${T.kv}.exp IS NOT NULL AND ${T.kv}.exp < ? THEN '1' ELSE (${T.kv}.v::bigint + 1)::text END,
           exp = CASE WHEN ${T.kv}.exp IS NOT NULL AND ${T.kv}.exp < ? THEN EXCLUDED.exp ELSE ${T.kv}.exp END`,
        [key, exp, now, now],
      );
      const rows = await run<Row[]>(`SELECT v FROM ${T.kv} WHERE k = ?`, [key]);
      return Number(rows[0]?.v || 0);
    });
  }
  async lpush(key: string, value: unknown, maxLen: number) {
    await q(`INSERT INTO ${T.list} (k, v) VALUES (?, ?)`, [key, J(value)]);
    // 裁剪不必每次都做：大约每 16 次写入裁一次，列表最多比 maxLen 多十几条，读的时候本来就按条数截取。
    // 这样每次 /v1 请求少一条 DELETE。裁剪是一条语句（不放进事务，能看到别的请求刚写进去的行）
    if (Math.random() >= 1 / 16) return;
    await q(
      `DELETE FROM ${T.list} WHERE k = ? AND id < (SELECT id FROM (SELECT id FROM ${T.list} WHERE k = ? ORDER BY id DESC LIMIT 1 OFFSET ?) AS cut)`,
      [key, key, maxLen - 1],
    );
  }
  async lrange<T>(key: string, start: number, stop: number) {
    const limit = stop < 0 ? 1_000_000 : Math.max(0, stop - start + 1);
    const rows = await q<Row[]>(`SELECT v FROM ${T.list} WHERE k = ? ORDER BY id DESC LIMIT ? OFFSET ?`, [key, limit, start]);
    return rows.map((r) => parse<T>(r.v));
  }
  async hset(key: string, field: string, value: unknown) {
    await q(`INSERT INTO ${T.hash} (k, f, v) VALUES (?, ?, ?) ON CONFLICT (k, f) DO UPDATE SET v = EXCLUDED.v`, [key, field, J(value)]);
  }
  async hget<T>(key: string, field: string) {
    const rows = await q<Row[]>(`SELECT v FROM ${T.hash} WHERE k = ? AND f = ?`, [key, field]);
    return rows[0] ? parse<T>(rows[0].v) : null;
  }
  async hdel(key: string, field: string) {
    await q(`DELETE FROM ${T.hash} WHERE k = ? AND f = ?`, [key, field]);
  }
  async hgetall<T>(key: string) {
    const rows = await q<Row[]>(`SELECT f, v FROM ${T.hash} WHERE k = ?`, [key]);
    const out: Record<string, T> = {};
    for (const r of rows) out[r.f] = parse<T>(r.v);
    return out;
  }
  async dump(excludePrefixes: string[]): Promise<KvDump> {
    const skip = (k: string) => excludePrefixes.some((x) => k.startsWith(x));
    const [kvRows, hashRows, listRows] = await Promise.all([
      q<Row[]>(`SELECT k, v FROM ${T.kv} WHERE k LIKE ? AND exp IS NULL`, [P + "%"]),
      q<Row[]>(`SELECT k, f, v FROM ${T.hash} WHERE k LIKE ?`, [P + "%"]),
      q<Row[]>(`SELECT k, v FROM ${T.list} WHERE k LIKE ? ORDER BY k, id DESC`, [P + "%"]),
    ]);
    const out: KvDump = { kv: {}, hash: {}, list: {} };
    for (const r of kvRows) if (!skip(r.k)) out.kv[r.k] = parse(r.v);
    for (const r of hashRows) if (!skip(r.k)) (out.hash[r.k] ??= {})[r.f] = parse(r.v);
    for (const r of listRows) if (!skip(r.k)) (out.list[r.k] ??= []).push(parse(r.v));
    return out;
  }
  async replaceAll(data: KvDump, keepPrefixes: string[]) {
    const keep = keepPrefixes.map((x) => `k NOT LIKE ?`).join(" AND ");
    const keepParams = keepPrefixes.map((x) => x + "%");
    const where = keep ? `k LIKE ? AND ${keep}` : `k LIKE ?`;
    await tx(async (run) => {
      for (const t of [T.kv, T.hash, T.list]) await run(`DELETE FROM ${t} WHERE ${where}`, [P + "%", ...keepParams]);
      const batch = async (table: string, cols: string, rows: unknown[][]) => {
        for (let i = 0; i < rows.length; i += 200) {
          const part = rows.slice(i, i + 200);
          const ph = part.map(() => `(${cols.split(",").map(() => "?").join(", ")})`).join(", ");
          await run(`INSERT INTO ${table} (${cols}) VALUES ${ph}`, part.flat());
        }
      };
      await batch(T.kv, "k, v, exp", Object.entries(data.kv).map(([k, v]) => [k, J(v), null]));
      await batch(
        T.hash,
        "k, f, v",
        Object.entries(data.hash).flatMap(([k, h]) => Object.entries(h).map(([f, v]) => [k, f, J(v)])),
      );
      // list 在备份里是新→旧，插入时反过来（旧→新），自增 id 的顺序才和原来一致
      await batch(
        T.list,
        "k, v",
        Object.entries(data.list).flatMap(([k, arr]) => [...arr].reverse().map((v) => [k, J(v)])),
      );
    });
  }
}

type Entry = { v: unknown; exp?: number };

class LocalKV implements KV {
  file = path.join(process.cwd(), ".data", "kv.json");
  data: Record<string, Entry> = {};
  loaded = false;
  load() {
    if (this.loaded) return;
    this.loaded = true;
    try {
      this.data = JSON.parse(fs.readFileSync(this.file, "utf8"));
    } catch {
      this.data = {};
    }
  }
  save() {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file, JSON.stringify(this.data));
  }
  raw(key: string): unknown {
    this.load();
    const e = this.data[key];
    if (!e) return null;
    if (e.exp && e.exp < Date.now()) {
      delete this.data[key];
      return null;
    }
    return e.v;
  }
  put(key: string, v: unknown, exSeconds?: number) {
    this.load();
    this.data[key] = { v, exp: exSeconds ? Date.now() + exSeconds * 1000 : this.data[key]?.exp };
    this.save();
  }
  async get<T>(key: string) {
    const v = this.raw(key);
    return v == null ? null : (structuredClone(v) as T);
  }
  async mget(keys: string[]) {
    const out: Record<string, unknown> = {};
    for (const k of keys) out[k] = await this.get(k);
    return out;
  }
  async set(key: string, value: unknown, opts?: { ex?: number }) {
    this.load();
    this.data[key] = { v: structuredClone(value), exp: opts?.ex ? Date.now() + opts.ex * 1000 : undefined };
    this.save();
  }
  async del(key: string) {
    this.load();
    delete this.data[key];
    this.save();
  }
  async incr(key: string, exSeconds?: number) {
    const n = Number(this.raw(key) || 0) + 1;
    this.put(key, n, n === 1 ? exSeconds : undefined);
    return n;
  }
  async lpush(key: string, value: unknown, maxLen: number) {
    const arr = ((this.raw(key) as unknown[]) || []).slice();
    arr.unshift(structuredClone(value));
    this.put(key, arr.slice(0, maxLen));
  }
  async lrange<T>(key: string, start: number, stop: number) {
    const arr = (this.raw(key) as T[]) || [];
    return structuredClone(arr.slice(start, stop < 0 ? undefined : stop + 1));
  }
  async hset(key: string, field: string, value: unknown) {
    const h = { ...((this.raw(key) as Record<string, unknown>) || {}) };
    h[field] = structuredClone(value);
    this.put(key, h);
  }
  async hget<T>(key: string, field: string) {
    const h = (this.raw(key) as Record<string, unknown>) || {};
    return h[field] == null ? null : (structuredClone(h[field]) as T);
  }
  async hdel(key: string, field: string) {
    const h = { ...((this.raw(key) as Record<string, unknown>) || {}) };
    delete h[field];
    this.put(key, h);
  }
  async hgetall<T>(key: string) {
    return structuredClone((this.raw(key) as Record<string, T>) || {});
  }
  async dump(excludePrefixes: string[]): Promise<KvDump> {
    this.load();
    const out: KvDump = { kv: {}, hash: {}, list: {} };
    for (const [k, e] of Object.entries(this.data)) {
      if (!k.startsWith(P) || e.exp || excludePrefixes.some((x) => k.startsWith(x))) continue;
      const v = structuredClone(e.v);
      if (LOCAL_HASH_KEYS.has(k)) out.hash[k] = v as Record<string, unknown>;
      else if (LOCAL_LIST_KEYS.has(k)) out.list[k] = v as unknown[];
      else out.kv[k] = v;
    }
    return out;
  }
  async replaceAll(data: KvDump, keepPrefixes: string[]) {
    this.load();
    const next: Record<string, Entry> = {};
    for (const [k, e] of Object.entries(this.data)) if (keepPrefixes.some((x) => k.startsWith(x))) next[k] = e;
    for (const [k, v] of Object.entries(data.kv)) next[k] = { v: structuredClone(v) };
    for (const [k, v] of Object.entries(data.hash)) next[k] = { v: structuredClone(v) };
    for (const [k, v] of Object.entries(data.list)) next[k] = { v: structuredClone(v) };
    this.data = next;
    this.save();
  }
}

/** 本地文件模式下 hash / list 和普通键都存在同一个 JSON 里，靠这张表区分（与 PostgreSQL 三张表对应） */
const LOCAL_HASH_KEYS = new Set([P + "conv:meta", P + "usage", P + "logd"]);
const LOCAL_LIST_KEYS = new Set([P + "gallery", P + "logs"]);

/**
 * 很少变、但几乎每个请求都要读的配置（密码哈希、渠道、设置、引导进度、访问令牌、图库隐藏列表）
 * 在实例内存里缓存一小段时间：
 * - 任何一个缺了，就用一条 SQL 把这几个键一起读回来（冷启动时只多一次往返）
 * - 本实例写入时同步更新缓存，所以「改了就生效」
 * - 别的实例最多晚 PRISM_CACHE_TTL 秒看到变化；关键路径（登录态、令牌、找不到模型）发现对不上时会再直接读库确认
 */
export const HOT_KEYS = [P + "auth:pw", P + "channels", P + "settings", P + "onboarding", P + "token", P + "tokens", P + "pricing", P + "presets", P + "gallery:hidden", P + "dbsize"];
const HOT = new Set(HOT_KEYS);

class CachedKV implements KV {
  private mem = new Map<string, { v: unknown; at: number }>();
  private loading: Promise<void> | null = null;
  constructor(
    private inner: KV,
    private ttlMs: number,
  ) {}
  private fresh(k: string) {
    const e = this.mem.get(k);
    return !!e && Date.now() - e.at < this.ttlMs;
  }
  private prime(k: string, v: unknown) {
    if (HOT.has(k) && this.ttlMs > 0) this.mem.set(k, { v: v === undefined ? null : structuredClone(v), at: Date.now() });
  }
  private out<T>(k: string): T | null {
    const v = this.mem.get(k)?.v;
    return v == null ? null : (structuredClone(v) as T);
  }
  /** 把所有过期/缺失的热键一次读回来；并发请求共用同一次读取 */
  private async fill(force: string[] = []) {
    if (this.loading && !force.length) return this.loading;
    const need = HOT_KEYS.filter((k) => force.includes(k) || !this.fresh(k));
    if (!need.length) return;
    const p = this.inner.mget(need).then((vals) => {
      for (const k of need) this.prime(k, vals[k]);
    });
    if (!force.length) {
      this.loading = p.finally(() => {
        this.loading = null;
      });
      return this.loading;
    }
    return p;
  }
  async get<T>(key: string, opts?: { fresh?: boolean }) {
    if (!HOT.has(key) || this.ttlMs <= 0) return this.inner.get<T>(key);
    if (opts?.fresh) {
      const v = await this.inner.get<T>(key);
      this.prime(key, v);
      return v;
    }
    if (!this.fresh(key)) await this.fill();
    if (!this.fresh(key)) await this.fill([key]);
    return this.out<T>(key);
  }
  async mget(keys: string[], opts?: { fresh?: boolean }) {
    const out: Record<string, unknown> = {};
    const cold = keys.filter((k) => !HOT.has(k) || this.ttlMs <= 0 || opts?.fresh);
    const hot = keys.filter((k) => !cold.includes(k));
    // 读热键时顺带把其它热键一起读回来
    const [, coldVals] = await Promise.all([
      hot.some((k) => !this.fresh(k)) ? this.fill() : null,
      cold.length ? this.inner.mget(cold) : ({} as Record<string, unknown>),
    ]);
    for (const k of cold) {
      out[k] = coldVals[k] ?? null;
      this.prime(k, out[k]);
    }
    for (const k of hot) out[k] = this.out(k);
    return out;
  }
  async set(key: string, value: unknown, opts?: { ex?: number }) {
    await this.inner.set(key, value, opts);
    if (!opts?.ex) this.prime(key, value);
  }
  async del(key: string) {
    await this.inner.del(key);
    this.prime(key, null);
  }
  incr(key: string, exSeconds?: number) {
    return this.inner.incr(key, exSeconds);
  }
  lpush(key: string, value: unknown, maxLen: number) {
    return this.inner.lpush(key, value, maxLen);
  }
  lrange<T>(key: string, start: number, stop: number) {
    return this.inner.lrange<T>(key, start, stop);
  }
  hset(key: string, field: string, value: unknown) {
    return this.inner.hset(key, field, value);
  }
  hget<T>(key: string, field: string) {
    return this.inner.hget<T>(key, field);
  }
  hdel(key: string, field: string) {
    return this.inner.hdel(key, field);
  }
  hgetall<T>(key: string) {
    return this.inner.hgetall<T>(key);
  }
  dump(excludePrefixes: string[]) {
    return this.inner.dump(excludePrefixes);
  }
  async replaceAll(data: KvDump, keepPrefixes: string[]) {
    await this.inner.replaceAll(data, keepPrefixes);
    this.mem.clear();
    for (const k of HOT_KEYS) if (k in data.kv) this.prime(k, data.kv[k]);
  }
}

const g = globalThis as unknown as { __prismKV?: KV };

export function kv(): KV {
  if (!g.__prismKV) g.__prismKV = env.databaseUrl ? new CachedKV(new PostgresKV(), env.cacheTtlMs) : new LocalKV();
  return g.__prismKV;
}

export function storageKind(): "postgres" | "local" {
  return env.databaseUrl ? "postgres" : "local";
}
