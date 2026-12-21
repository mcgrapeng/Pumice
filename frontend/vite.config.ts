import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";

// 构建产物直接落到 Python 包内，随 wheel 分发（ADR-014）。
// base 用相对路径：页面从 /ui/ 提供，资源引用必须是 ./assets/... 而非 /assets/...
//
// root 显式指向 frontend/ —— Vite 的 root 默认是 cwd，从仓库根执行构建时
// 会找不到 frontend/index.html。写死 root 让「在哪执行」不影响产物。
// outDir 相对 root 解析，落到 <repo>/src/pumice/ui/dist。
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  base: "./",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    outDir: "../src/pumice/ui/dist",
    emptyOutDir: true,
    target: "es2022",
    sourcemap: false,
    // 内联小资源，减少请求数；pdf.js worker 走 vendor 目录不在此列。
    assetsInlineLimit: 4096,
    rollupOptions: {
      output: {
        // 拆包：vendor 体积大且不变，单独成块利于缓存与离线核对。
        // Vite 8 用 rolldown，manualChunks 对象形式已不支持，走 codeSplitting.groups。
        codeSplitting: {
          groups: [
            { name: "react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
            { name: "motion", test: /node_modules[\\/](motion|motion-dom|motion-utils)[\\/]/ },
            { name: "echarts", test: /node_modules[\\/](echarts|zrender)[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    // 开发时把 API 代理到本地 Pumice 服务。
    proxy: {
      "/v1": { target: "http://127.0.0.1:8000", changeOrigin: true },
      "/ui/vendor": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
});
