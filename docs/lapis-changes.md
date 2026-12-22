# Lapis 形象 + 短视频修缮

## 新增 Lapis 形象（保留棱音）

- 衣柜里新增第十个选项「Lapis · 青金石」，和棱音九套服装并列；选择照旧存在设置里
  （`rinneOutfit: "lapis"`），cookie / 服务端同步逻辑不变。
- 七个状态都有静态立绘（430/860 两档 WebP + AVIF）、头像、衣柜缩略图、六张功能页
  页首像和透明短视频，素材在 `public/img/rinne/lapis/` 和 `public/img/rinne/clips/lapis/`，
  元数据在 `lib/rinne-assets.json` 的 `outfits.lapis`。
- 状态映射：welcome ← 伸懒腰、guide ← 光球引路（镜像）、thinking ← 戴耳机用电脑、
  success ← 捧星庆祝、error ← 低头帧合成点头、imaging ← 光球作画、waiting ← 待机。
  每段视频裁到人物、统一 20fps、末尾交叉淡回首帧且最后一帧与首帧完全一致；
  静态图取视频首帧，视频与静态图切换无缝（和棱音同一套机制）。欢迎/成功/生图
  三段动作要播完整段才回到起始姿势，所以整段 1.5 倍速播放而不是中途截断。
- Lapis 是半身构图：`rinne-assets.json` 里用 `k=1` 标记整张入画（棱音是全身取上半身），
  舞台高度在 `rinne.css` 里按 `data-outfit="lapis"` 单独收小；她不参与棱音的舞台宽度计算，
  换回棱音时舞台不变宽。
- 选了 Lapis 后自动换装不再换角色（`autoPool("lapis")` 恒为 Lapis）；台词在
  `lib/rinne-lines.ts` 里有她自己的一套。
- 重新生成素材：`python3 scripts/rinne/make_lapis.py <透明视频所在目录>`
  （需要 ffmpeg、Pillow、numpy、pillow-heif）。

## 现有短视频修缮

- **Safari 现在也能播短视频了**：之前 Safari 因 VP9 透明支持不稳定被直接禁用、只显示
  静态立绘。现在每段 WebM 旁有一份动图 WebP 回退版（高 300、12fps、只播一遍，
  `scripts/rinne/make_safari_clips.py` 生成），Safari 自动改播它；播完/重播时机靠
  `lib/clip-durations.json` 里的时长。回退版只有 Safari 会下载。
- 逐段体检过原有 63 段（首尾接缝、跳帧、冻结、透明面积）：整体健康，首尾与静态图
  无缝、几乎无冻结帧，所以没有为了统一帧率去重编码它们（重编码只会损失画质）；
  帧率 16/20/24 混排是原素材的既有状态，播放端无感知差异。
- 视频元素加了 `disablePictureInPicture`，避免误触画中画把透明人物弹出去。

## 数据库改用 PostgreSQL

- 驱动从 `mysql2` 换成 `pg`，连接层改名 `lib/server/db.ts`；SQL 方言同步迁移：
  `ON DUPLICATE KEY UPDATE` → `ON CONFLICT DO UPDATE`、`JSON_EXTRACT` → `jsonb` 操作符、
  `LENGTH` → `octet_length`、容量统计改查 `pg_class`、清理后 `VACUUM ANALYZE`。
- `DATABASE_URL` 现在填 PostgreSQL 连接串（Aiven / Neon / Supabase 均可，优先连接池地址）；
  `DATABASE_CA_CERT` 逻辑不变。`mysql2` 依赖保留，只给迁移脚本用。
- 旧 MySQL 数据用 `scripts/migrate-mysql-to-postgres.mjs` 搬（支持 `--dry-run` / `--overwrite`），
  六张表原样复制含图片二进制，自增序列自动对齐。
