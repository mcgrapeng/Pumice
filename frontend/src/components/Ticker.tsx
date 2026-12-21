import { useEffect, useRef, useState } from "react";
import { motion, useReducedMotion } from "motion/react";

/**
 * 数值滚动。
 *
 * 只在**首次出现**时播放 600ms 滚动，之后更新直接跳变——
 * 数值频繁刷新时每次都滚动会让人读不出真实值。
 */
export function Ticker({
  value,
  className,
  format = (v: number) => v.toLocaleString(),
}: {
  value: number;
  className?: string;
  format?: (v: number) => string;
}) {
  const reduce = useReducedMotion();
  const [shown, setShown] = useState(value);
  const [animating, setAnimating] = useState(false);
  const played = useRef(false);
  const frame = useRef<number>(0);

  useEffect(() => {
    if (played.current) {
      // 后续更新直接跳变。
      setShown(value);
      return;
    }
    played.current = true;
    if (reduce) {
      setShown(value);
      return;
    }

    const start = performance.now();
    const from = 0;
    const duration = 600;
    setAnimating(true);

    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      // ease-out：起步快，收尾稳。
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(Math.round(from + (value - from) * eased));
      if (t < 1) {
        frame.current = requestAnimationFrame(tick);
      } else {
        setAnimating(false);
      }
    };
    frame.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame.current);
  }, [value, reduce]);

  return (
    <span className={className}>
      <motion.span
        className="inline-block tabular-nums"
        animate={
          animating
            ? { opacity: [0.4, 1], y: [4, 0] }
            : { opacity: 1, y: 0 }
        }
        transition={{ duration: 0.6, ease: [0.23, 1, 0.32, 1] }}
      >
        {format(shown)}
      </motion.span>
    </span>
  );
}
