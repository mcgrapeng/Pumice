import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

/**
 * 动效分级。
 *
 * 三级：`full` / `lite` / `static`。
 *
 * 三个来源取或：
 *   1. `prefers-reduced-motion: reduce`（系统偏好）
 *   2. 界面内开关（客户内网常是受控桌面，系统偏好本身是随机值）
 *   3. 运行时探针（低性能机器自动降级）
 *
 * **为什么用运行时探针而不是硬件 API**：`navigator.deviceMemory` 与
 * `hardwareConcurrency` 的浏览器支持面窄且语义含糊（核数不等于合成能力），
 * `prefers-reduced-transparency` 也不是普遍可用。唯一可靠的是实测——首屏后
 * 采样 rAF 帧间隔，P95 > 33 ms 判定为低性能。
 *
 * 探针只在首屏跑一次，结果写 localStorage（同一台机器不必重测）。用户显式
 * 选过档位时不再自动改——自动降级把用户的界面改掉是冒犯，探针只在用户
 * 没选过时生效。
 */

export type MotionTier = "full" | "lite" | "static";
export type MotionChoice = MotionTier | "auto";

const STORAGE_CHOICE = "pumice.motion";
const STORAGE_PROBE = "pumice.motion.probe";

/** 帧间隔 P95 超过这个值就判低性能（33 ms ≈ 30 fps）。 */
const SLOW_FRAME_MS = 33;
const PROBE_DURATION_MS = 2000;
const PROBE_MIN_SAMPLES = 30;

interface MotionContextValue {
  /** 实际生效的档位。 */
  tier: MotionTier;
  /** 用户的选择（`auto` = 交给探针与系统偏好）。 */
  choice: MotionChoice;
  setChoice: (choice: MotionChoice) => void;
  /** 探针是否判为低性能。 */
  slow: boolean;
}

const MotionContext = createContext<MotionContextValue>({
  tier: "full",
  choice: "auto",
  setChoice: () => {},
  slow: false,
});

function readChoice(): MotionChoice {
  try {
    const raw = localStorage.getItem(STORAGE_CHOICE);
    if (raw === "full" || raw === "lite" || raw === "static") return raw;
  } catch {
    /* 隐私模式下 localStorage 可能抛错 */
  }
  return "auto";
}

function readProbe(): boolean {
  try {
    return localStorage.getItem(STORAGE_PROBE) === "slow";
  } catch {
    return false;
  }
}

/**
 * 首屏帧间隔探针。
 *
 * 只在 `auto` 且没测过时跑。采样窗口 2 s，帧数不足（标签页在后台）就放弃
 * ——不判低性能，因为后台标签页的 rAF 本来就慢。
 */
function useProbe(enabled: boolean): boolean {
  const [slow, setSlow] = useState(readProbe);

  useEffect(() => {
    if (!enabled || slow) return;
    if (typeof requestAnimationFrame === "undefined") return;

    let cancelled = false;
    const samples: number[] = [];
    let last = performance.now();
    const start = last;

    const tick = (now: number) => {
      if (cancelled) return;
      samples.push(now - last);
      last = now;
      if (now - start < PROBE_DURATION_MS) {
        requestAnimationFrame(tick);
        return;
      }
      if (samples.length < PROBE_MIN_SAMPLES) return; // 后台标签页，不判
      const sorted = [...samples].sort((a, b) => a - b);
      const p95 = sorted[Math.floor(sorted.length * 0.95)];
      const isSlow = p95 > SLOW_FRAME_MS;
      setSlow(isSlow);
      try {
        localStorage.setItem(STORAGE_PROBE, isSlow ? "slow" : "ok");
      } catch {
        /* 存不了就下次重测 */
      }
    };

    const handle = requestAnimationFrame(tick);
    return () => {
      cancelled = true;
      cancelAnimationFrame(handle);
    };
  }, [enabled, slow]);

  return slow;
}

export function MotionProvider({ children }: { children: React.ReactNode }) {
  const [choice, setChoiceState] = useState<MotionChoice>(readChoice);
  const [systemReduce, setSystemReduce] = useState(() =>
    typeof window !== "undefined" && window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );
  const slow = useProbe(choice === "auto");

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setSystemReduce(e.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const tier: MotionTier = useMemo(() => {
    if (choice !== "auto") return choice;
    if (systemReduce) return "static";
    return slow ? "lite" : "full";
  }, [choice, systemReduce, slow]);

  // 写进 <html>，CSS 侧按属性选择器降级。
  useEffect(() => {
    document.documentElement.dataset.motion = tier;
  }, [tier]);

  const setChoice = useCallback((next: MotionChoice) => {
    try {
      localStorage.setItem(STORAGE_CHOICE, next);
    } catch {
      /* 忽略 */
    }
    setChoiceState(next);
  }, []);

  const value = useMemo(
    () => ({ tier, choice, setChoice, slow }),
    [tier, choice, setChoice, slow],
  );

  return <MotionContext.Provider value={value}>{children}</MotionContext.Provider>;
}

export function useMotionTier() {
  return useContext(MotionContext);
}

/**
 * 按档位决定是否播放某段动画。
 *
 * `min` 写这段动画在哪个档位下还该播：`"lite"` 表示 lite 与 full 都播，
 * `"full"` 表示只有 full 播。
 */
export function usePlays(min: MotionTier = "full"): boolean {
  const { tier } = useMotionTier();
  if (min === "full") return tier === "full";
  if (min === "lite") return tier !== "static";
  return true;
}

/**
 * 滚动到元素。按档位与距离决定 smooth / instant。
 *
 * 软件合成下长距离平滑滚动明显掉帧（2000 页文档翻到第 1500 页），所以
 * 距离超过两屏直接跳。
 */
export function useScrollBehavior() {
  const { tier } = useMotionTier();
  const tierRef = useRef(tier);
  tierRef.current = tier;
  return useCallback(
    (el: Element | null, opts: { block?: ScrollLogicalPosition; distance?: number } = {}) => {
      if (!el) return;
      const instant =
        tierRef.current === "static" ||
        (opts.distance !== undefined && opts.distance > window.innerHeight * 2);
      el.scrollIntoView({ behavior: instant ? "instant" : "smooth", block: opts.block ?? "start" });
    },
    [],
  );
}
