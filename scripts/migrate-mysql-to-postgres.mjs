#!/usr/bin/env node
// 把 Prism 的数据从 MySQL 搬到 PostgreSQL（六张 prism_* 表原样复制，图片二进制也一起搬）。
//
// 用法（在自己电脑上跑，需要 Node.js 20+，先在项目目录 npm install）：
//   MYSQL_URL='mysql://avnadmin:密码@主机:端口/defaultdb?ssl-mode=REQUIRED' \
//   DATABASE_URL='postgres://用户:密码@主机:端口/库名?sslmode=require' \
//   node scripts/migrate-mysql-to-postgres.mjs
//
// 参数：
//   --dry-run     只统计源库行数，不写入
//   --overwrite   目标库里已经有 Prism 数据时，先清空再写入（不加就拒绝执行）
//
// CA 证书（可选）：源库 MYSQL_CA_FILE=ca.pem；目标库 DATABASE_CA_FILE=ca.pem，
// 或和网站一样用 DATABASE_CA_CERT（整段 PEM 或它的 base64）。
// 注意：PRISM_SECRET 必须和以前一样，否则加密保存的上游 Key 解不开。
// 搬完把 Vercel 里的 DATABASE_URL 换成 PostgreSQL 连接串再 Redeploy；确认无误前别删旧 MySQL。

import fs from "node:fs";
import mysql from "mysql2/promise";
import pg from "pg";

const args = process.argv.slice(2);
const DRY = args.includes("--dry-run");
const OVERWRITE = args.includes("--overwrite");
const SRC = (process.env.MYSQL_URL || "").trim();
const DST = (process.env.DATABASE_URL || process.env.POSTGRES_URL || "").trim();
if (!SRC || !DST) {
  console.error("需要同时设置 MYSQL_URL（源 MySQL）和 DATABASE_URL（目标 PostgreSQL）");
  process.exit(1);
}

// 和 lib/server/db.ts 里的 SCHEMA 保持一致
const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS prism_kv (k TEXT NOT NULL, v TEXT NOT NULL, exp BIGINT NULL, PRIMARY KEY (k))`,
  `CREATE INDEX IF NOT EXISTS idx_prism_kv_exp ON prism_kv (exp)`,
  `CREATE TABLE IF NOT EXISTS prism_hash (k TEXT NOT NULL, f TEXT NOT NULL, v TEXT NOT NULL, PRIMARY KEY (k, f))`,
  `CREATE TABLE IF NOT EXISTS prism_list (id BIGSERIAL PRIMARY KEY, k TEXT NOT NULL, v TEXT NOT NULL)`,
  `CREATE INDEX IF NOT EXISTS idx_prism_list_k_id ON prism_list (k, id)`,
  `CREATE TABLE IF NOT EXISTS prism_files (id VARCHAR(64) NOT NULL, mime VARCHAR(64) NOT NULL, size INT NOT NULL, data BYTEA NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY (id))`,
  `CREATE INDEX IF NOT EXISTS idx_prism_files_created ON prism_files (created_at)`,
  `CREATE TABLE IF NOT EXISTS prism_usage (day CHAR(10) NOT NULL, model VARCHAR(160) NOT NULL, channel VARCHAR(120) NOT NULL, token VARCHAR(64) NOT NULL, requests INT NOT NULL DEFAULT 0, fails INT NOT NULL DEFAULT 0, in_tok BIGINT NOT NULL DEFAULT 0, out_tok BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (day, model, channel, token))`,
  `CREATE INDEX IF NOT EXISTS idx_prism_usage_token ON prism_usage (token)`,
  `CREATE TABLE IF NOT EXISTS prism_logd (seq BIGSERIAL PRIMARY KEY, id VARCHAR(40) NOT NULL UNIQUE, v TEXT NOT NULL)`,
];

const TABLES = [
  { name: "prism_kv", cols: ["k", "v", "exp"], conflict: "(k)", pk: ["k"] },
  { name: "prism_hash", cols: ["k", "f", "v"], conflict: "(k, f)", pk: ["k", "f"] },
  { name: "prism_list", cols: ["id", "k", "v"], conflict: "(id)", pk: ["id"], seq: "prism_list_id_seq", seqCol: "id" },
  { name: "prism_files", cols: ["id", "mime", "size", "data", "created_at"], conflict: "(id)", pk: ["id"] },
  { name: "prism_usage", cols: ["day", "model", "channel", "token", "requests", "fails", "in_tok", "out_tok"], conflict: "(day, model, channel, token)", pk: ["day", "model", "channel", "token"] },
  { name: "prism_logd", cols: ["seq", "id", "v"], conflict: "(seq)", pk: ["seq"], seq: "prism_logd_seq_seq", seqCol: "seq" },
];

// 和 lib/server/db.ts 的 sslMode()/readCa() 对齐：
// sslmode=disable 不走 SSL；本地没写 sslmode、也没给 CA 时不走 SSL；
// verify-ca / verify-full 或给了 CA 时完整校验（没给 CA 就用系统 CA）；其余只加密不校验。
function normalizeCa(v) {
  if (!v) return undefined;
  if (!v.includes("-----BEGIN")) {
    const d = Buffer.from(v, "base64").toString("utf8");
    if (d.includes("-----BEGIN")) v = d;
  }
  v = v.replace(/\\n/g, "\n");
  const blocks = [...v.matchAll(/-----BEGIN CERTIFICATE-----([\s\S]*?)-----END CERTIFICATE-----/g)];
  if (!blocks.length) return v;
  return blocks
    .map((m) => `-----BEGIN CERTIFICATE-----\n${m[1].replace(/\s+/g, "").match(/.{1,64}/g)?.join("\n")}\n-----END CERTIFICATE-----\n`)
    .join("");
}
function sslFor(url, ca) {
  const u = new URL(url);
  const mode = (u.searchParams.get("sslmode") || u.searchParams.get("ssl-mode") || "").toLowerCase();
  const local = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(u.hostname);
  if (mode === "disable" || mode === "disabled" || (local && !mode && !ca)) return undefined;
  if (mode.startsWith("verify") || ca) return { ca, rejectUnauthorized: true };
  if (mode || !local) return { rejectUnauthorized: false };
  return undefined;
}
const srcCa = process.env.MYSQL_CA_FILE ? normalizeCa(fs.readFileSync(process.env.MYSQL_CA_FILE, "utf8")) : undefined;
const dstCa = normalizeCa(
  (process.env.DATABASE_CA_CERT || "").trim() ||
    (process.env.DATABASE_CA_FILE ? fs.readFileSync(process.env.DATABASE_CA_FILE, "utf8") : ""),
);

const srcUrl = new URL(SRC);
const src = await mysql.createConnection({
  host: srcUrl.hostname,
  port: Number(srcUrl.port || 3306),
  user: decodeURIComponent(srcUrl.username),
  password: decodeURIComponent(srcUrl.password),
  database: decodeURIComponent(srcUrl.pathname.replace(/^\//, "")) || "defaultdb",
  ssl: sslFor(SRC, srcCa),
  charset: "utf8mb4",
  supportBigNumbers: true,
  bigNumberStrings: false,
});
const dst = new pg.Client({ connectionString: DST, ssl: sslFor(DST, dstCa) });
await dst.connect();

try {
  // dry-run 只统计源库，目标库连表都不建（也不查目标库，免得表不存在时报错）
  if (!DRY) for (const sql of SCHEMA) await dst.query(sql);

  // 目标已有数据时默认拒绝，避免把新旧两份混在一起
  let existing = 0;
  if (!DRY)
    for (const t of TABLES) {
      const r = await dst.query(`SELECT COUNT(*)::bigint AS c FROM ${t.name}`);
      existing += Number(r.rows[0].c);
    }
  if (existing > 0 && !OVERWRITE && !DRY) {
    console.error(`目标 PostgreSQL 里已有 ${existing} 行 Prism 数据。确认要覆盖请加 --overwrite（会先清空六张表）。`);
    process.exit(1);
  }
  if (existing > 0 && OVERWRITE && !DRY) {
    console.log(`清空目标库已有的 ${existing} 行…`);
    await dst.query(`TRUNCATE ${TABLES.map((t) => t.name).join(", ")} RESTART IDENTITY`);
  }

  for (const t of TABLES) {
    const [[{ c }]] = await src.query(`SELECT COUNT(*) AS c FROM ${t.name}`);
    console.log(`${t.name}: 源库 ${c} 行${DRY ? "（dry-run，不写入）" : ""}`);
    if (DRY || Number(c) === 0) continue;
    const BATCH = t.name === "prism_files" ? 20 : 200;
    let offset = 0;
    let done = 0;
    for (;;) {
      // 分页必须 ORDER BY 主键，否则 MySQL 每批返回的顺序不保证，LIMIT/OFFSET 会漏行或重复
      const [rows] = await src.query(`SELECT ${t.cols.join(", ")} FROM ${t.name} ORDER BY ${t.pk.join(", ")} LIMIT ? OFFSET ?`, [BATCH, offset]);
      if (!rows.length) break;
      const values = [];
      const tuples = rows.map((row) => `(${t.cols.map((col) => `$${values.push(row[col])}`).join(", ")})`);
      await dst.query(
        `INSERT INTO ${t.name} (${t.cols.join(", ")}) VALUES ${tuples.join(", ")} ON CONFLICT ${t.conflict} DO NOTHING`,
        values,
      );
      done += rows.length;
      offset += rows.length;
      process.stdout.write(`\r  已搬 ${done}/${c}`);
    }
    process.stdout.write("\n");
    if (t.seq) {
      // 自增序列对齐到已搬数据的最大值，后续写入不会撞主键
      await dst.query(`SELECT setval($1, COALESCE((SELECT MAX(${t.seqCol}) FROM ${t.name}), 1))`, [t.seq]);
    }
    const r = await dst.query(`SELECT COUNT(*)::bigint AS c FROM ${t.name}`);
    console.log(`  目标库现有 ${r.rows[0].c} 行`);
  }
  console.log(DRY ? "dry-run 完成，没有写入。" : "搬迁完成。把 Vercel 的 DATABASE_URL 换成 PostgreSQL 连接串后 Redeploy 即可。");
} finally {
  await src.end().catch(() => {});
  await dst.end().catch(() => {});
}
