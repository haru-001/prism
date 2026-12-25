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

## 人物大小、动作与棱音视频变形修复

- Lapis 与棱音统一舞台高度（lg/md/sm、衣柜预览、页首像同高），不再单独收小；
  手机上按可用宽度等比收高，避免宽画布挤没界面块。
- 人物默认动起来：`RinneFigure` 没指定 clip 时按状态自动配视频（衣柜预览、侧边卡、
  toast、空状态等都动），重播间隔从 9 秒缩到约 1.4 秒。
- 棱音原有 idle-blink / login-wave / image-done 是 AI 生成视频，脸、手、头发逐帧变形；
  现七个状态全部改用 `scripts/rinne/make_motion_clip.py` 从静态立绘形变生成
  （前倾、歪头、点头、呼吸、抬手），首尾与立绘完全一致、无变形，Safari 动图回退同步重生成。

## 九套服装换成 Lapis（v2_5）

- 九套服装 × 七个状态共 63 张立绘全部重做：人物换成 Lapis 的脸，着装按用户逐套定稿的大胆尺度（职业装高开衩包臀裙、礼服深V露背高开衩、夏季短吊带热裤、居家缎面吊带蕾丝短裤、风衣敞开露腰短裤、旗袍挂脖露肩腰部镂空短款、婚纱抹胸束身前短后长、运动细肩带百褶网球裙、冬日露肩针织裙过膝靴）。
- 素材由 scripts/rinne/rebuild_wardrobe.py 从 redesign/final/ 的白底图重建：rembg（u2net_human_seg）抠像、alpha 内缩 1px 去白边、无边框、裁到人物；430/860 WebP+AVIF、头像、缩略图、页首像（状态图半身裁）与 rinne-assets.json 同步更新，lapis 条目不动。九套 welcome 人物高度统一为 860 档 alpha 高 855–859px，头顶/脚底基线一致。
- 视频动作幅度 +30%（make_motion_clip.py），时长不变（2.45–3.25s），63 段重生成，Safari 动图回退同步重生成。

## v2_6 修复（用户实测反馈）
- 衣柜缩略图按人物高度缩放，十套视觉大小一致；婚纱裁拖尾放大人物，Lapis 半身图按头大小缩放。
- 职业装、冬日针织整套以 Lapis 原图重生成；礼服七状态统一深蓝黑；婚纱 welcome/thinking/success/waiting 重做（高跟、人物占满）；运动 guide/success、风衣 success/imaging、夏季/居家 imaging 重做去画架。
- 去白边加强：alpha 内缩 2px + 边缘去色溢出（白纱不反解免变灰）。
- 视频文件名无哈希且 immutable 缓存，新增 CLIP_VERSION 版本号参数，换视频必须改版本号，避免老用户播旧视频（预览敬礼灰裙即旧缓存）。

## v2_7 头大小统一 + 强力去白边（用户实测反馈）

- 根因：九套全身图按人物高度归一化，但生成图头身比不同（脸高 86–95px/860），
  Lapis 半身图脸高 145–322px，整张拉满舞台时头巨大、缩略图里又被缩得很小。
- 每张立绘离线用 YuNet 量脸高，`hs = 86 / 实测脸高` 写进 rinne-assets.json，
  显示层（舞台/衣柜预览/半身档/视频）整图按 hs 脚底对齐缩放，十套头一样大；
  Lapis 缩到头一致、人物占舞台下半部。缩略图/页首像/头像按脸高目标重出
  （32/320、68/360、46/128），Lapis 缩略图改用全身图避免大留白。
- 白边：旧 u2net_human_seg 抠像在头发两侧留整块白底。改 isnet-general-use 重新抠像
  + 低饱和灰白半透明像素压 alpha + 内缩 + 边缘颜色去污染
  （scripts/rinne/rebuild_headsize.py）；Lapis 立绘与七段视频逐帧同样处理
  （scripts/rinne/clean_lapis_clips.py），九套视频从新立绘重生成，CLIP_VERSION=v27。

## Lapis 与其他九套统一（v2_9）

- Lapis 七个状态重生成全身图（白蕾丝吊带 + 米色长裤），走和其他九套完全相同的管线：抠像去白边、430/860、头像、缩略图、页首像、hs 脸高归一化（86px）。
- 视频改用 make_motion_clip.py 从立绘生成，不再用半身 avatar 视频；CLIP_VERSION=v29。
- 删除全部 Lapis 特殊处理：displayScale/moodMeta/bustMeta/stageFit/pageSrc 特殊分支、rinne.css lapis 规则、autoPool 特殊（自动换装十套同一逻辑）。
- 脸核对：九套×七状态与原图做 SFace 相似度 + 接触表目检，gown/guide、gown/thinking、sport/imaging、qipao/error、suit/thinking 五张差异较大，已重生成并重建素材/视频。
- 视频使用点核对：登录与数据库睡着页的 clip 与状态错位（thinking/error 时不播）已改为按状态自动配；其余使用点默认按状态配视频。功能页页首是专属半身像，只有浮动动画。

## v2_12 婚纱抠像重做 + 十套身高/脸高对齐

- 婚纱过曝根因：纯白化把白色婚纱低饱和亮像素整片压成死白，褶皱/蕾丝细节全丢。
  重做抠像（scripts/rinne/fix_bridal_height.py）：原图 RGB + isnet alpha
  （rembg 输出 RGB 在半透明区被压暗，不能用），蕾丝按纹理给不透明 alpha、
  头纱 0.8 半透明，保留褶皱明暗；拖尾裁 ar≈0.58 边缘渐隐，去地面反光与絮边。
- 身高：十套头身比本身不一致（显示身高 396–423、脸高 41.7–44.4），
  只调统一缩放无法同时对齐。头部缩放与颈下竖向缩放各分担一半修正
  （最大约 ±4%），迭代实测（多尺度中位脸）到身高/脸高比统一，
  欢迎状态十套显示身高 406、脸高约 43（舞台 430 档），头顶脚底齐平。
- 全面核对修复：trench/welcome 透明残影、home/success 短裤色差、lapis/imaging 脸部光晕；
  70 段视频 + Safari 回退全部重生成，CLIP_VERSION=v212。

## v2_13–v2_15 / v3_0（2026-12-23）
- v2_13：婚纱去掉头纱（深色底灰块/絮边，scripts/rinne/fix_veil.py，几何不变）；
  着装统一：suit/thinking 裙长、gown waiting/error 亮片款+细带凉鞋（success/imaging 鞋同步）、
  trench/error 白色露腰内搭、winter/success 一字肩、lapis guide/thinking/waiting 锥形裤；
  suit 黑领经核查源图不存在，未重生成。重建状态脚本 scripts/rinne/rebuild_states.py，
  脸高/脚底/画布对齐旧状态，hs 保持 v2_12。CLIP_VERSION=v213，相关六套视频+Safari 回退重生成。
- v2_14：使用者角度优化——引导死步骤/Enter 提交/未选模型禁用完成、登录反馈、聊天页签 bug、
  弹层溢出、加载骨架与防覆盖发送、回到底部、附件反馈、模型选择器移动端、成功小场景自动退场、
  探头提示不重复、侧栏人物状态、作图按钮状态与队列确认、衣柜「穿着中」角标、备份按钮提前禁用与
  加载失败明示、iOS 输入框 16px 防放大、toast 可关。
- v2_15：全面核对——560 素材引用缺失 0、70 WebM + 70 Safari 回退、时长表 70；
  本地服务逐页截图（登录/引导/聊天/衣柜/设置/图库/画图/渠道/移动端）无横向溢出、无控制台错误、视频在播。
- v3_0：三版迭代合并大版本。

## v3_1–v3_3（2026-12-24）
- v3_1：设置分组导航、备份入口合并、衣柜手机吸顶预览；修复礼服/风衣头被画布裁掉等。
- v3_2：白边与细节核对（alpha 洞填色、婚纱提亮保褶皱）；发送队列 + 编辑重发旧分支。
- v3_3：动作差异化——make_motion_clip.py 增加十套性格档案（PROFILES：幅度/节奏/通道权重/
  庆祝跳跃次数）与 outfit+mood 固定种子微差（幅度、相位、不对称），状态签名保留；
  70 段视频 + Safari 回退重生成，时长不变，CLIP_VERSION=v33。
