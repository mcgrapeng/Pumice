import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  Files,
  Moon,
  Monitor,
  Search,
  Settings,
  Sun,
  Gauge,
} from "lucide-react";
import { fetchStats } from "@/api";
import { useTheme, type Theme } from "@/theme";
import { useMotionTier, type MotionChoice } from "@/motion";
import { cn } from "@/lib/utils";
import { CommandPalette } from "@/components/CommandPalette";
import { useHotkeys } from "@/hooks/useHotkeys";

/**
 * 流水线台外壳：落地页（文件库）与任务台共用。
 *
 * 审阅页（溯源台）**不走这个外壳**——它要占满视口，自己有一套紧密度与
 * 顶栏。两套表面共用同一份色板（`styles/tokens.css`），只换密度变量，
 * 所以看起来是一家人。
 */

const NAV = [
  { to: "/files", label: "文件库", icon: Files, hint: "g f" },
  { to: "/tasks", label: "任务台", icon: Activity, hint: "g t" },
  { to: "/settings", label: "设置", icon: Settings, hint: "g s" },
] as const;

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const [paletteOpen, setPaletteOpen] = useState(false);

  const statsQuery = useQuery({
    queryKey: ["stats"],
    queryFn: fetchStats,
    refetchInterval: 10_000,
  });

  const running = statsQuery.data?.active ?? 0;
  const failed = statsQuery.data?.byStatus?.failed ?? 0;

  useHotkeys([
    { keys: "mod+k", description: "命令面板", handler: () => setPaletteOpen((v) => !v) },
    { keys: "g f", description: "文件库", handler: () => navigate("/files") },
    { keys: "g t", description: "任务台", handler: () => navigate("/tasks") },
    { keys: "g s", description: "设置", handler: () => navigate("/settings") },
  ]);

  return (
    <div
      className="flex h-full flex-col"
      data-surface="pipeline"
      onDragOver={(e) => {
        // 整页接拖拽：落在哪里都算「拖进窗口」，不用瞄准投放区。
        if (e.dataTransfer.types.includes("Files")) e.preventDefault();
      }}
    >
      <header className="flex h-12 shrink-0 items-center gap-1 border-b border-[var(--color-line)] bg-[var(--color-surface)] px-4">
        <span className="mr-3 flex items-center gap-2">
          <Logo />
          <span className="text-[14px] font-semibold tracking-tight">Pumice</span>
        </span>

        <nav className="flex items-center gap-0.5" aria-label="主导航">
          {NAV.map(({ to, label, icon: Icon, hint }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-1.5 rounded-[var(--radius-md)] px-2.5 py-1.5 text-[13px] transition-colors duration-[var(--dur-fast)]",
                  isActive
                    ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                    : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
                )
              }
            >
              <Icon className="h-3.5 w-3.5" aria-hidden />
              {label}
              {to === "/tasks" && running > 0 && (
                // 文字用 ink-muted 而不是 info 本身：语义色压自己的 /15 底只有
                // 3.79–4.83（浅 info 压 accent-wash 最低），10.5px 需 4.5。色相由
                // 底色承担（距父底 RGB 32–47，肉眼可辨）；两个徽章条件互斥，不靠
                // 文字色区分。
                <span className="tnum rounded-full bg-[var(--color-info)]/15 px-1.5 text-[10.5px] text-[var(--color-ink-muted)]">
                  {running}
                </span>
              )}
              {to === "/tasks" && running === 0 && failed > 0 && (
                <span className="tnum rounded-full bg-[var(--color-danger)]/15 px-1.5 text-[10.5px] text-[var(--color-ink-muted)]">
                  {failed}
                </span>
              )}
              <kbd className="ml-0.5 hidden text-[10px] text-[var(--color-ink-subtle)] xl:inline">
                {hint}
              </kbd>
            </NavLink>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-1">
          <button
            onClick={() => setPaletteOpen(true)}
            className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--color-line-control)] px-2.5 py-1 text-[12px] text-[var(--color-ink-subtle)] transition-colors hover:border-[var(--color-line-strong)] hover:text-[var(--color-ink-muted)]"
          >
            <Search className="h-3 w-3" aria-hidden />
            搜索
            <kbd className="font-mono text-[10px]">⌘K</kbd>
          </button>
          <MotionPicker />
          <ThemePicker />
        </div>
      </header>

      <main className="relative min-h-0 flex-1 overflow-hidden">
        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={location.pathname}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.12 }}
            className="h-full"
          >
            <Outlet />
          </motion.div>
        </AnimatePresence>
      </main>

      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  );
}

/** 动效档位选择。客户内网是受控桌面，系统偏好本身是随机值——所以开关是必需品。 */
function MotionPicker() {
  const { tier, choice, setChoice } = useMotionTier();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [open]);

  const OPTIONS: { value: MotionChoice; label: string; hint: string }[] = [
    { value: "auto", label: "自动", hint: "按系统偏好与实测帧率决定" },
    { value: "full", label: "完整", hint: "全部动效" },
    { value: "lite", label: "轻量", hint: "关掉模糊与滤镜，虚拟化常开" },
    { value: "static", label: "静止", hint: "只留状态变化，不做动画" },
  ];

  return (
    <div className="relative" onClick={(e) => e.stopPropagation()}>
      <button
        onClick={() => setOpen((v) => !v)}
        aria-label={`动效：${tier}`}
        title={`动效：${tier}（点击切换）`}
        className="flex items-center gap-1 rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
      >
        <Gauge className="h-3.5 w-3.5" aria-hidden />
        <span className="text-[11px]">{tier === "full" ? "完整" : tier === "lite" ? "轻量" : "静止"}</span>
      </button>
      {open && (
        <div className="absolute right-0 top-full z-50 mt-1 w-56 rounded-[var(--radius-lg)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] p-1 shadow-[var(--shadow-lg)]">
          {OPTIONS.map((o) => (
            <button
              key={o.value}
              onClick={() => {
                setChoice(o.value);
                setOpen(false);
              }}
              className={cn(
                "flex w-full flex-col items-start rounded-[var(--radius-md)] px-2 py-1.5 text-left transition-colors",
                choice === o.value
                  ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                  : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)]",
              )}
            >
              <span className="text-[12.5px] font-medium">{o.label}</span>
              <span className="text-[10.5px] text-[var(--color-ink-subtle)]">{o.hint}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function ThemePicker() {
  const { theme, setTheme } = useTheme();
  const ORDER: Theme[] = ["light", "dark", "system"];
  const ICON: Record<Theme, typeof Sun> = { light: Sun, dark: Moon, system: Monitor };
  const LABEL: Record<Theme, string> = { light: "浅色", dark: "深色", system: "跟随系统" };
  const Icon = ICON[theme];

  return (
    <button
      onClick={() => setTheme(ORDER[(ORDER.indexOf(theme) + 1) % ORDER.length])}
      aria-label={`主题：${LABEL[theme]}`}
      title={`主题：${LABEL[theme]}（点击切换）`}
      className="rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
    >
      <Icon className="h-3.5 w-3.5" aria-hidden />
    </button>
  );
}

/** 产品标记：圆角方块里的 A 形。沿用现有 logo 的形，换成 token 色。 */
function Logo() {
  return (
    <svg viewBox="0 0 32 32" className="h-5 w-5" aria-hidden>
      <rect width="32" height="32" rx="7" fill="var(--color-accent)" />
      <path
        d="M9 22 L14 10 L18 22 M11.5 18 H16.5 M21 10 V22"
        stroke="var(--color-accent-fg)"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
        fill="none"
      />
    </svg>
  );
}
