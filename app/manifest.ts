import type { MetadataRoute } from "next";

/**
 * 安卓 Chrome「添加到主屏幕」用的应用清单。图标地址固定，内容跟着设置里选的站点图标走（见 /api/icon）。
 * 颜色和 globals.css 里浅色主题的底色一致。
 */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Prism · 棱音的 AI 工作台",
    short_name: "Prism",
    description: "个人用的大模型聚合网关：对话、生图、多渠道故障转移。",
    start_url: "/",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    lang: "zh-CN",
    background_color: "#f7f7f5",
    theme_color: "#f7f7f5",
    icons: [
      { src: "/api/icon/192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/api/icon/512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/api/icon/maskable-192.png", sizes: "192x192", type: "image/png", purpose: "maskable" },
      { src: "/api/icon/maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
