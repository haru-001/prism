# 图标设置 + 界面美化 改动说明

## 一、图标设置（设置 →「图标」）

- **站点图标**：7 个内置预设（棱镜深/浅、字母 P、棱音职业装/礼服/新中式/冬日头像）+ 上传自己的（PNG / SVG / WebP / JPG，≤2MB）。
  - 上传后服务端用 sharp 缩放出 32、180、192、512、maskable-192、maskable-512 六个 PNG，存在 KV 的 `prism:icon:custom`（几十 KB）。SVG 在服务端栅格化，原文件不会再发给浏览器。
  - 浏览器统一从 `/api/icon/<文件>.png` 取（公开，登录页和主屏幕也能用）：带 `?v=版本` 缓存 7 天，不带版本缓存 5 分钟 + ETag（304）。数据库连不上时退回默认图标。
  - 新增 `app/manifest.ts`（`/manifest.webmanifest`）：安卓 Chrome「添加到主屏幕」用，含 any + maskable 图标，theme/background 色和浅色底色一致。
  - 换图标后当前页面的标签页图标立即更新（`SiteIconSync` 给 `<link rel=icon>` 加版本号）。
  - 备份：「设置」一项里带上自定义图标；恢复时先写图标再写设置，备份里是 custom 却没带图就退回默认。预览里会提示「备份里带着一张自定义图标」。
- **界面图标线条**：细 / 标准 / 粗，全站 lucide 图标统一 `stroke-width`（CSS 变量 `--icon-stroke`），存在浏览器 localStorage，和主题一样在首帧前生效。
- 图标尺寸收成 12 / 14 / 16 / 18 / 20 几档（原来散落的 11、13、15、17 统一到相邻档），侧边栏导航 16px，选中项图标变深色。
- 内置预设由 `scripts/make-icons.mjs` 生成到 `public/icons/<预设>/`（共约 700KB，只在请求时按需加载单张）。改预设后重跑：`node scripts/make-icons.mjs`。

## 二、界面美化

- **设计令牌集中在 `app/globals.css`**：中性暖灰底 + 单一靛蓝强调色；主按钮改为墨色实底（深色模式为浅色实底），去掉紫蓝青渐变按钮/气泡/图标块；新增 `--rule-strong`、`--primary`、`--bubble`、阴影两档；圆角整体收一档（卡片 12px、按钮 8px）。
- 文字对比度：浅色 muted/底 ≈ 5.1:1，深色 ≈ 6.6:1（均过 AA）。
- 统一 hover / 键盘焦点（`:focus-visible` 强调色描边）、输入框焦点环、开关、chip 选中态、Modal（手机底部弹出，`dvh`）、PageHeader（手机端更紧凑）、空状态文字宽度。
- 聊天：用户气泡改中性灰底；发送按钮实底；建议卡片去掉上浮动画；代码块去掉头部和代码之间的色带。
- 侧边栏：选中项改为浅底不加阴影描边；手机端宽度 `min(272px, 86vw)`；触屏上删除按钮半透明常显（原来只有鼠标悬停才出现，手机点不到）。
- 棱音周围：只改了 `rinne.css` 的背景样式——侧边栏卡片改为中性卡片底、头像底色去紫、半身像光晕改成 `closest-side`（在容器四边内完全淡出，不再露出方框）。没动立绘/视频片段的任何逻辑和文件。
- 主题色：`theme-color` 改成新底色，手动切换深/浅色时同步更新安卓地址栏颜色。
- 没有新增依赖，没有下载网络字体（字体栈改为 `system-ui` 优先，Windows 为 Segoe UI + 微软雅黑，安卓为 Roboto + Noto Sans CJK）。

## 改动的文件

新增：`lib/icons.ts`、`lib/server/icon.ts`、`app/api/icon/route.ts`、`app/api/icon/[file]/route.ts`、`app/manifest.ts`、`components/IconSettings.tsx`、`components/SiteIcon.tsx`、`scripts/make-icons.mjs`、`public/icons/**`、本文档。
删除：`app/icon.svg`（改由 `/api/icon` 输出）。
修改：`app/globals.css`、`app/layout.tsx`、`app/(app)/layout.tsx`、`app/(app)/settings/page.tsx`、`app/api/settings/route.ts`、`lib/types.ts`、`lib/server/backup.ts`、`next.config.ts`（把 `public/icons` 打进 `/api/icon/[file]` 函数包）、`components/AppContext.tsx`、`components/BackupPanel.tsx`、`components/ui.tsx`、`components/Sidebar.tsx`、`components/Logo.tsx`、`components/Markdown.tsx`、`components/chat/{ChatView,Composer,MessageItem,VideoMessage}.tsx`、`components/draw/DrawStudio.tsx`、`components/prompts/{MinePanel,PromptDrawer,PromptLibrary,R18Browser,SxBrowser,SyncPanel}.tsx`、`components/{LogDetailView,PricingEditor,TokenManager,VideoPanel}.tsx`、`components/channels/ChannelEditor.tsx`、`app/(app)/gallery/page.tsx`（后面这些多数只是图标尺寸统一）、`components/rinne/rinne.css`（仅背景样式）。

## 验证过的

- `npx tsc --noEmit` 通过；`npx next build` 通过。
- 本地生产服务器 + Playwright（Chromium）：桌面 1440 和手机 390，浅色/深色，聊天空白页、对话页、设置、渠道、图库、画图、提示词、用量、令牌、日志、手机侧边栏，共 44 张截图，脚本检查无横向溢出、无页面报错；人工看过主要页面。
- 图标接口：未登录上传 401；PNG / 含 `<script>` 的 SVG 上传后六个尺寸都正确（输出一律 PNG）；坏文件、超 2MB 拒绝；切预设后输出字节与预设文件一致；非法预设名被忽略；未上传时选 custom 报错；ETag 304；删除自定义后回退预设；备份导出 → 删除 → 恢复后自定义图标和 `icon=custom` 都恢复。
- 页面 `<head>` 里有 manifest、32/192 icon、180 apple-touch-icon；点预设后标签页图标地址带上新版本号；线条粗细切换后刷新仍生效。
- 衣柜保存（`rinneOutfit` + `rinneAt`）仍正常；提示词页 R18 年龄确认弹窗、底部数据来源声明仍可见。
- 棱音立绘透明，侧边栏卡片/半身像周围不再有方框。

## 没验证的

- 真机安卓 Chrome「添加到主屏幕」的实际图标效果和已安装图标的更新时机（只在 Chromium 里验证了 manifest 和图标文件）。
- Windows 上 Segoe UI / 微软雅黑的实际渲染（沙箱里是 DejaVu + 文泉驿）。
- Vercel 部署后 `public/icons` 是否被正确打进函数包（按 `outputFileTracingIncludes` 配置，和提示词库同样做法，但没有实际部署）。
- MySQL 存储下的图标读写（本地测的是 `.data/kv.json`，走的是同一套 KV 接口）。
- 有大量会话/图库数据时的界面（测试数据只有一个对话、两个渠道，图库为空）。
- Next 在客户端会把 metadata 里的 `<link rel=icon>` 再渲染一份（DOM 里 6 个，服务端 HTML 里 3 个），这是框架行为，不影响使用。
