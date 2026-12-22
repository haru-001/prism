import type { Metadata, Viewport } from "next";
import "highlight.js/styles/github-dark.css";
import "./globals.css";
import "@/components/rinne/rinne.css";
import { cookies } from "next/headers";
import { RINNE_COOKIE, parsePrefs } from "@/lib/rinne";
import { RinneCookieRoot } from "@/components/rinne/RinneRoot";
import { DbDownWatcher } from "@/components/DbLazy";

export const metadata: Metadata = {
  title: "Prism · 棱音的 AI 工作台",
  description: "个人用的大模型聚合网关：对话、生图、多渠道故障转移，兼容 OpenAI / Claude / Gemini 接口。",
  robots: { index: false, follow: false },
  // 站点图标在设置 →「图标」里换；地址固定，内容由 /api/icon 按设置输出（manifest 见 app/manifest.ts）
  icons: {
    icon: [{ url: "/api/icon/32.png", sizes: "32x32", type: "image/png" }, { url: "/api/icon/192.png", sizes: "192x192", type: "image/png" }],
    apple: [{ url: "/api/icon/180.png", sizes: "180x180", type: "image/png" }],
  },
  appleWebApp: { title: "Prism", capable: true, statusBarStyle: "default" },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f7f7f5" },
    { media: "(prefers-color-scheme: dark)", color: "#111113" },
  ],
};

// 在首帧前应用主题和图标线条粗细，避免闪烁
const themeScript = `(function(){try{var e=document.documentElement,t=localStorage.getItem('prism-theme')||'system';var d=t==='dark'||(t==='system'&&matchMedia('(prefers-color-scheme: dark)').matches);if(d)e.classList.add('dark');var s=localStorage.getItem('prism-icon-stroke');if(s)e.setAttribute('data-icons',s)}catch(x){}})()`;

export default async function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  // 棱音的服装等形象设置：登录前只有 cookie，首屏直接出对的服装
  const rinne = parsePrefs((await cookies()).get(RINNE_COOKIE)?.value);
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <RinneCookieRoot cookie={rinne}>
          {children}
          <DbDownWatcher />
        </RinneCookieRoot>
      </body>
    </html>
  );
}
