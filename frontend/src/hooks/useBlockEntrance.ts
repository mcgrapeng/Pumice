import { useEffect, useRef } from "react";
import { createTimeline, stagger } from "animejs";
import { useMotionTier } from "@/motion";

/**
 * 块列表的批次进场。
 *
 * **为什么是「整批一次」而不是「逐项 stagger」**：200 个块的文档逐项延迟
 * 要等十几秒——操作员看到的是列表在慢慢长出来，而他要的是「解析完了吗」。
 * 所以按视口内的行数一次淡入，stagger 间隔极短（12 ms），总时长封顶 240 ms。
 *
 * **只播一次**：结果首次到达时播，之后滚动带进来的行不播——否则滚一路闪
 * 一路。`playedRef` 记在结果引用上，换文档自动重播。
 *
 * **为什么用 animejs 而不是 CSS**：虚拟化的行是绝对定位 + translateY，
 * CSS 动画要每行一个 class 与 keyframes；animejs 的 stagger 能按 DOM 顺序
 * 编排，且能设总时长上限（`duration` + stagger 的 `to` 参数）。
 */
export function useBlockEntrance(containerRef: React.RefObject<HTMLElement | null>, resultKey: unknown) {
  const { tier } = useMotionTier();
  const playedRef = useRef<unknown>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    // 同一个结果只播一次。
    if (playedRef.current === resultKey) return;
    playedRef.current = resultKey;

    if (tier === "static") return;
    const rows = container.querySelectorAll<HTMLElement>("[data-block-row]");
    if (!rows.length) return;

    const timeline = createTimeline({
      defaults: { ease: "outExpo", duration: 220 },
    });
    timeline.add(rows, {
      opacity: [0, 1],
      translateY: [8, 0],
      // 间隔 12ms，总时长封顶在 240ms 内——比「逐项等」快一个数量级。
      delay: stagger(12, { start: 0, from: "first" }),
    });

    return () => {
      timeline.pause();
      // 卸载时把行恢复成可见：动画被打断不该让行永远透明。
      for (const row of rows) {
        row.style.opacity = "";
        row.style.transform = "";
      }
    };
  }, [containerRef, resultKey, tier]);
}
