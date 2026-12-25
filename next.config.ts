import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // 图片压缩库按原样从 node_modules 加载，不经过打包（线上数据库用 pg；mysql2 只给 scripts/ 里的迁移脚本用，已挪到 devDependencies）
  serverExternalPackages: ["sharp"],
  poweredByHeader: false,
  // R18 提示词库不放 public（要登录才能读），由 /api/prompt-lib 从这里读出；部署到 Vercel 时要把它打进函数包
  outputFileTracingIncludes: {
    "/api/prompt-lib/[...path]": ["./data/prompt-lib/**/*"],
    // 内置站点图标由 /api/icon 读文件输出（换图标时地址不变），所以也要打进函数包
    "/api/icon/[file]": ["./public/icons/**/*"],
  },
  // 棱音立绘文件名带内容哈希，内容变了文件名就变，可以让浏览器缓存一年、不再回源确认
  async headers() {
    return [
      {
        source: "/img/rinne/:path*",
        headers: [{ key: "Cache-Control", value: "public, max-age=31536000, immutable" }],
      },
      // 内置提示词库：目录名就是数据版本号，内容不会变
      {
        source: "/prompt-lib/:path*",
        headers: [{ key: "Cache-Control", value: "public, max-age=31536000, immutable" }],
      },
    ];
  },
};

export default nextConfig;
