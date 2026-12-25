import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router";
import { MotionConfig } from "motion/react";
import { Toaster } from "sonner";
import { App } from "./App";
import { ThemeProvider, useTheme } from "./theme";
import { MotionProvider } from "./motion";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // 内网环境不用窗口聚焦重取——文档解析结果不会自己变。
      refetchOnWindowFocus: false,
      retry: 1,
      staleTime: 30_000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter basename="/ui">
      <ThemeProvider>
        <MotionProvider>
          <QueryClientProvider client={queryClient}>
            {/*
              reducedMotion="user" 是全局兜底：motion 的组件动画（motion.div 的
              animate / layout）**不自动**尊重 prefers-reduced-motion——
              MotionConfigContext 的默认值是 "never"，只有 useAnimate 消费
              reducedMotion。少了这一行，8 个用 motion 的组件在系统偏好下照动。
            */}
            <MotionConfig reducedMotion="user">
              <App />
              <ThemedToaster />
            </MotionConfig>
          </QueryClientProvider>
        </MotionProvider>
      </ThemeProvider>
    </BrowserRouter>
  </StrictMode>,
);

/**
 * Toast 的明暗要跟应用主题走。
 *
 * sonner 的 `theme="system"` 读的是 `prefers-color-scheme`，而我们的主题是
 * `data-theme` 属性（用户可以手动覆盖系统设置）。两者会打架：系统深色、
 * 用户切到浅色时，toast 还是深色块。所以显式传 resolved。
 */
function ThemedToaster() {
  const { resolved } = useTheme();
  return (
    <Toaster
      position="bottom-right"
      theme={resolved}
      richColors
      closeButton
      toastOptions={{
        style: {
          background: "var(--color-surface)",
          color: "var(--color-ink)",
          border: "1px solid var(--color-line-strong)",
        },
      }}
    />
  );
}
