"use client";

import { useEffect } from "react";
import { useApp } from "./AppContext";

/**
 * 换了站点图标后，当前页面的标签页图标马上跟着换：给 <link rel="icon"> 的地址加上版本号。
 * 之后刷新页面时，没带版本号的地址也会在几分钟内经 ETag 回源拿到新图。
 */
export function SiteIconSync() {
  const { settings } = useApp();
  const v = settings.iconV || settings.icon || "";
  useEffect(() => {
    if (!v) return;
    document.querySelectorAll<HTMLLinkElement>('link[rel="icon"], link[rel="apple-touch-icon"]').forEach((l) => {
      const u = new URL(l.href, location.href);
      if (!u.pathname.startsWith("/api/icon/") || u.searchParams.get("v") === v) return;
      u.searchParams.set("v", v);
      l.href = u.pathname + u.search;
    });
  }, [v]);
  return null;
}
