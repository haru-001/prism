在你的 v3_9 基础上，补上我在 v3.7 版做的 7 处界面修正（你的 v3.8/3.9 包里没有这几个文件，不冲突）：
- ChatView.tsx：空状态气泡跟随称呼和形象（不再写死「您的专属秘书」）
- ProviderCards.tsx：手机上「OpenAI 兼容」只在空格处换行
- Onboarding.tsx：「接入第一条线路」标题下加间距
- settings/page.tsx + globals.css：手机横向标签条右侧渐隐（.scroll-fade-x）
- SxBrowser.tsx / MinePanel.tsx：提示词封面取图失败时隐藏破图标
用法：覆盖 prism/ 下文件，或 git apply changes.patch
另：可删除 60 个旧哈希立绘（约 1MB），完整包里已删。
