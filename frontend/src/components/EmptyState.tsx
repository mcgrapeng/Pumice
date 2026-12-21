import { motion, useReducedMotion } from "motion/react";
import { FileSearch } from "lucide-react";

/**
 * 空态。
 *
 * 空态不是「没有东西可看」，是界面的第一印象——所以给它一个会呼吸的
 * 视觉主体，而不是一句灰字。
 *
 * 呼吸用缓慢的 scale + opacity（3s 循环），只在空态出现，不干扰数据阅读。
 * reduced-motion 下停掉运动，保留形状与渐变。
 */
export function EmptyState({
  title = "载入任务后，这里显示原文与解析块的对照",
  hint = "从 API 提交任务拿到任务 ID，再回这里载入。",
}: {
  title?: string;
  hint?: string;
}) {
  const reduce = useReducedMotion();

  return (
    <div className="grid h-full place-items-center px-6">
      <div className="flex max-w-sm flex-col items-center text-center">
        {/* 呼吸主体：三层同心环 + 渐变核心 */}
        <div className="relative mb-7 h-28 w-28">
          {[0, 1, 2].map((i) => (
            <motion.div
              key={i}
              className="absolute inset-0 rounded-full border"
              style={{
                borderColor: `color-mix(in oklch, var(--color-primary) ${40 - i * 10}%, transparent)`,
              }}
              animate={
                reduce
                  ? { scale: 1, opacity: 0.5 }
                  : { scale: [1, 1.12, 1], opacity: [0.5 - i * 0.12, 0.22, 0.5 - i * 0.12] }
              }
              transition={
                reduce
                  ? { duration: 0 }
                  : { duration: 3, repeat: Infinity, ease: "easeInOut", delay: i * 0.35 }
              }
            />
          ))}
          <motion.div
            className="absolute inset-[34%] rounded-full"
            style={{
              background:
                "linear-gradient(135deg, var(--color-primary), var(--color-accent))",
              boxShadow: "0 0 24px color-mix(in oklch, var(--color-primary) 55%, transparent)",
            }}
            animate={reduce ? { opacity: 0.9 } : { opacity: [0.75, 1, 0.75] }}
            transition={
              reduce ? { duration: 0 } : { duration: 3, repeat: Infinity, ease: "easeInOut" }
            }
          />
          <FileSearch
            className="absolute inset-0 m-auto h-6 w-6 text-[var(--color-bg)]"
            aria-hidden
          />
        </div>

        <p className="text-[13px] font-medium text-[var(--color-fg)]">{title}</p>
        <p className="mt-1.5 text-[12px] leading-relaxed text-[var(--color-fg-subtle)]">
          {hint}
        </p>
      </div>
    </div>
  );
}
