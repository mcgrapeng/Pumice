import { createContext, useCallback, useContext, useEffect, useState } from "react";

/**
 * 主题。
 *
 * **默认浅色**，不是跟随系统：使用场景是内网办公室白天、经常投屏演示、
 * 截图要贴进验收报告——这三件事都要求浅色。客户内网常是受控桌面，系统主题
 * 本来就不可控，跟着它走等于把界面交给一个随机值。
 *
 * 用户可以显式切到深色（长时间盯屏）或「跟随系统」，选择存 localStorage。
 *
 * 实现方式：给 <html> 加 data-theme，CSS 里按属性选择器覆盖 token。
 * 不用 class，避免与 Tailwind 的 dark: 变体冲突。
 */
export type Theme = "dark" | "light" | "system";

const STORAGE_KEY = "pumice.theme";

interface ThemeContextValue {
  theme: Theme;
  resolved: "dark" | "light";
  setTheme: (theme: Theme) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  theme: "light",
  resolved: "light",
  setTheme: () => {},
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    // 没存过就是浅色——只有用户显式选过才尊重他的选择。
    return stored === "dark" || stored === "light" || stored === "system" ? stored : "light";
  });
  const [systemDark, setSystemDark] = useState(
    () => window.matchMedia("(prefers-color-scheme: dark)").matches,
  );

  // 跟随系统时，系统主题变化要实时反映。
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const resolved: "dark" | "light" =
    theme === "system" ? (systemDark ? "dark" : "light") : theme;

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = resolved;
    root.style.colorScheme = resolved;
  }, [resolved]);

  const setTheme = useCallback((next: Theme) => {
    localStorage.setItem(STORAGE_KEY, next);
    setThemeState(next);
  }, []);
  return (
    <ThemeContext.Provider value={{ theme, resolved, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  return useContext(ThemeContext);
}
