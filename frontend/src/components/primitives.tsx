import { motion, useReducedMotion, type HTMLMotionProps } from "motion/react";
import { useEffect, useRef, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * 玻璃面板 —— 全局容器质感。
 *
 * 视觉层次靠三层：半透明表面（背后内容隐约可见）、细边框（分隔）、
 * 内侧高光（顶部一道亮线，制造「有厚度」的错觉）。
 */
export function Panel({
  className,
  children,
  glow = false,
  ...rest
}: {
  className?: string;
  children: ReactNode;
  glow?: boolean;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "glass rounded-[var(--radius-panel)]",
        glow && "glow-border",
        className,
      )}
      {...rest}
    >
      {children}
    </div>
  );
}

/**
 * 整组入场。
 *
 * 刻意不做逐项 stagger —— 200 个块的文档逐个延迟会让人等十几秒。
 * 整组一次升起淡入即可；有层次感的需求交给「前 8 项微错峰」。
 */
export function GroupEntrance({
  children,
  className,
  delay = 0,
}: {
  children: ReactNode;
  className?: string;
  delay?: number;
}) {
  const reduce = useReducedMotion();
  return (
    <motion.div
      className={className}
      initial={reduce ? { opacity: 0 } : { opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: reduce ? 0.15 : 0.22,
        ease: [0.23, 1, 0.32, 1],
        delay,
      }}
    >
      {children}
    </motion.div>
  );
}

/**
 * 视图切换。
 *
 * 优先用原生 View Transition API（质量更高，浏览器直接接管合成），
 * 不支持时退回 Motion 的淡入。
 */
export function ViewSwap({ children, viewKey }: { children: ReactNode; viewKey: string }) {
  const reduce = useReducedMotion();
  const supported =
    typeof document !== "undefined" && "startViewTransition" in document;

  if (reduce || !supported) {
    return (
      <motion.div
        key={viewKey}
        initial={reduce ? { opacity: 0 } : { opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
        transition={{ duration: reduce ? 0.15 : 0.22, ease: [0.23, 1, 0.32, 1] }}
      >
        {children}
      </motion.div>
    );
  }

  // 原生 View Transition 需要在 DOM 变更时调用，不能用 React 的 key 重建。
  return <ViewTransitionBoundary viewKey={viewKey}>{children}</ViewTransitionBoundary>;
}

/**
 * 用原生 startViewTransition 包住视图替换。
 *
 * 通过在 <html> 上写 view-transition-name 让浏览器知道哪些元素在变。
 */
function ViewTransitionBoundary({
  children,
  viewKey,
}: {
  children: ReactNode;
  viewKey: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const previous = useRef(viewKey);

  useEffect(() => {
    if (previous.current === viewKey) return;
    previous.current = viewKey;
    const el = ref.current;
    if (!el) return;
    const doc = document as Document & {
      startViewTransition?: (cb: () => void) => { finished: Promise<void> };
    };
    if (!doc.startViewTransition) return;
    el.style.viewTransitionName = `view-${viewKey}`;
    doc.startViewTransition(() => {
      /* React 自己会重渲染，这里只需要一个同步点。 */
    });
    return () => {
      el.style.viewTransitionName = "";
    };
  }, [viewKey]);

  return <div ref={ref}>{children}</div>;
}

/** 按钮按压反馈：scale(0.97)，160ms。 */
export function Pressable({
  children,
  className,
  ...rest
}: { children: ReactNode; className?: string } & HTMLMotionProps<"button">) {
  return (
    <motion.button
      className={className}
      whileTap={{ scale: 0.97 }}
      transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
      {...rest}
    >
      {children}
    </motion.button>
  );
}
