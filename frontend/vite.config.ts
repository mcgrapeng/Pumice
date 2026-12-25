import { defineConfig, type Plugin, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";
import type { ClientRequest } from "node:http";

// dev 下后端在哪：本地 `python -m pumice.service` 默认听 8001。
// （8000 是本机 chroma，代理过去只会拿到一串 404。）
const API_TARGET = "http://127.0.0.1:8001";

/**
 * `/ui/api/*` 的代理。
 *
 * 与 `/v1`、`/ui/vendor` 不同，这一支必须改写 `Origin`：服务端对非安全
 * 方法做同源校验（`ui_api._check_origin` 比 `Origin` 与 `base_url`），
 * dev 下页面在 5173、后端在 8001，浏览器原样带过来的 `Origin` 会被判成
 * 跨源 → 403 `cross_origin_denied`。`changeOrigin` 只改 `Host`，不改
 * `Origin`，所以这里显式把它改成后端自己的源（等同真实同源部署）。
 */
// `ProxyServer` 不是 `vite` 的公开导出（只在内部 http-proxy-3 的声明里），
// 从 `ProxyOptions["configure"]` 反推参数类型，别去深挖内部类型。
type ProxyServerOf = Parameters<NonNullable<ProxyOptions["configure"]>>[0];

const uiApiProxy: ProxyOptions = {
  target: API_TARGET,
  changeOrigin: true,
  configure: (proxy: ProxyServerOf) => {
    proxy.on("proxyReq", (proxyReq: ClientRequest) => {
      proxyReq.setHeader("origin", new URL(API_TARGET).origin);
    });
  },
};

/**
 * dev 下补 UI 会话 cookie。
 *
 * 会话由服务端的 `GET /ui/`（及 SPA 回退）签发，HttpOnly、`Path=/`。但
 * dev 下 `/ui/*` 的 HTML 由 Vite 自己给，浏览器永远碰不到后端那个签发点
 * → 没有 cookie → `/ui/api/*` 一律 401。页面里的 JS 读不到 HttpOnly
 * cookie，也没法自己去要一个。
 *
 * 所以在 Vite 侧代取一次：HTML 导航请求缺 cookie 时，服务端向
 * `${API_TARGET}/ui/` 要一个 `Set-Cookie` 转发给浏览器。只在 dev 的
 * `configureServer` 里挂，不进构建产物，也不改 `src/`。
 */
function uiDevSession(): Plugin {
  return {
    name: "pumice-dev-ui-session",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const isHtml = req.method === "GET" && req.headers.accept?.includes("text/html");
        const hasCookie = req.headers.cookie?.includes("pumice_ui=") ?? false;
        if (!isHtml || hasCookie) return next();
        try {
          // 2 s 上限：后端卡住时不能把 dev server 的每个页面请求一起挂住。
          const upstream = await fetch(`${API_TARGET}/ui/`, {
            redirect: "manual",
            signal: AbortSignal.timeout(2000),
          });
          const cookies = upstream.headers.getSetCookie();
          if (cookies.length > 0) res.setHeader("Set-Cookie", cookies);
          await upstream.arrayBuffer(); // 读空响应体，别把连接挂着
        } catch {
          // 后端没起：照常放行，让页面自己把 401 报出来。
        }
        next();
      });
    },
  };
}

// 构建产物直接落到 Python 包内，随 wheel 分发（ADR-014）。
//
// base 用 `/ui/`（绝对路径）：操作台是多页应用，深链接（`/ui/jobs/<id>`）
// 刷新时浏览器会用当前 URL 解析相对引用——`./assets/...` 会变成
// `/ui/jobs/assets/...`，全部 404。绝对路径让深链接与首页一致。
//
// root 显式指向 frontend/ —— Vite 的 root 默认是 cwd，从仓库根执行构建时
// 会找不到 frontend/index.html。写死 root 让「在哪执行」不影响产物。
// outDir 相对 root 解析，落到 <repo>/src/pumice/ui/dist。
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  base: "/ui/",
  plugins: [react(), tailwindcss(), uiDevSession()],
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
            { name: "motion", test: /node_modules[\\/](motion|motion-dom|motion-utils|framer-motion)[\\/]/ },
            { name: "pdfjs", test: /node_modules[\\/]pdfjs-dist[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    // 开发时把 API 代理到本地 Pumice 服务。
    //
    // `/ui/api` 必须单列一条：它不是 Vite 认识的资源路径，缺了这条会被
    // SPA 回退当成页面，返回 index.html（前端拿到 HTML 再 `res.json()`
    // 就炸）。代理中间件排在 htmlFallback 之前，注册上就不会被吃掉。
    proxy: {
      "/ui/api": uiApiProxy,
      "/v1": { target: API_TARGET, changeOrigin: true },
      "/ui/vendor": { target: API_TARGET, changeOrigin: true },
    },
  },
});
