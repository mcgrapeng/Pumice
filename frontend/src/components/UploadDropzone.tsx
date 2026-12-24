import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { FileUp, Loader2, Upload, X } from "lucide-react";
import { fetchJobs } from "@/api";
import { EASE_OUT } from "@/lib/utils";

/**
 * 上传入口 —— 解析闭环的第一步。
 *
 * **为什么要有它**：操作员不该为了看一次解析结果先去 curl 一个接口、
 * 再把任务 ID 手抄进界面。界面自己有会话（服务端签发的 HttpOnly
 * cookie），所以「丢个文件进去」就该是全部动作。
 *
 * **形态**：整个视口都是投放区，不是角落里一个小按钮。拖动文件经过时
 * 边框亮起、辉光扩散——这是「这里可以放东西」的视觉邀请。
 */
export function UploadDropzone({
  onFile,
  busy,
  disabled,
}: {
  onFile: (file: File) => void;
  busy?: boolean;
  disabled?: boolean;
}) {
  const reduce = useReducedMotion();
  const [dragging, setDragging] = useState(false);
  const [pendingName, setPendingName] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const pick = useCallback(
    (files: FileList | null) => {
      const file = files?.[0];
      if (!file || busy || disabled) return;
      setPendingName(file.name);
      onFile(file);
    },
    [busy, disabled, onFile],
  );

  return (
    <div
      className={
        "relative grid h-full place-items-center overflow-hidden px-6 py-10 " +
        "transition-colors duration-200 " +
        (dragging
          ? "bg-[var(--color-primary)]/8"
          : "bg-transparent")
      }
      onDragOver={(e) => {
        e.preventDefault();
        if (!busy && !disabled) setDragging(true);
      }}
      onDragLeave={(e) => {
        // 只有真正离开投放区才取消高亮——子元素触发的 leave 会误判。
        if (e.currentTarget.contains(e.relatedTarget as Node)) return;
        setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        pick(e.dataTransfer.files);
      }}
    >
      {/* 底层氛围：随拖放状态增强的辉光。 */}
      <motion.div
        className="pointer-events-none absolute inset-0"
        animate={
          reduce
            ? { opacity: 0.35 }
            : { opacity: dragging ? 0.9 : 0.35 }
        }
        transition={{ duration: 0.25, ease: EASE_OUT }}
        style={{
          background:
            "radial-gradient(ellipse 60% 45% at 50% 42%, color-mix(in oklch, var(--color-primary) 30%, transparent), transparent 70%)",
        }}
      />

      <motion.div
        className="relative flex max-w-lg flex-col items-center text-center"
        animate={dragging && !reduce ? { scale: 1.03 } : { scale: 1 }}
        transition={{ duration: 0.22, ease: EASE_OUT }}
      >
        {/* 主体：呼吸的环 + 渐变核心。拖放时扩张并亮起。 */}
        <div className="relative mb-8 h-32 w-32">
          {[0, 1, 2].map((i) => (
            <motion.div
              key={i}
              className="absolute inset-0 rounded-full border"
              style={{
                borderColor: `color-mix(in oklch, var(--color-primary) ${46 - i * 11}%, transparent)`,
              }}
              animate={
                reduce
                  ? { scale: 1, opacity: 0.5 }
                  : dragging
                    ? { scale: [1, 1.16, 1], opacity: [0.8 - i * 0.15, 0.3, 0.8 - i * 0.15] }
                    : { scale: [1, 1.1, 1], opacity: [0.5 - i * 0.11, 0.2, 0.5 - i * 0.11] }
              }
              transition={
                reduce
                  ? { duration: 0 }
                  : {
                      duration: dragging ? 1.4 : 3,
                      repeat: Infinity,
                      ease: "easeInOut",
                      delay: i * 0.35,
                    }
              }
            />
          ))}
          <motion.div
            className="absolute inset-[30%] grid place-items-center rounded-full"
            style={{
              background:
                "linear-gradient(135deg, var(--color-primary), var(--color-accent))",
              boxShadow:
                "0 0 34px color-mix(in oklch, var(--color-primary) 62%, transparent)",
            }}
            animate={reduce ? { opacity: 0.9 } : { opacity: [0.8, 1, 0.8] }}
            transition={
              reduce
                ? { duration: 0 }
                : { duration: 3, repeat: Infinity, ease: "easeInOut" }
            }
          >
            {busy ? (
              <Loader2 className="h-6 w-6 animate-spin text-[var(--color-bg)]" />
            ) : (
              <FileUp className="h-6 w-6 text-[var(--color-bg)]" aria-hidden />
            )}
          </motion.div>
        </div>

        <AnimatePresence mode="wait">
          {busy ? (
            <motion.div
              key="busy"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: EASE_OUT }}
            >
              <p className="text-[14px] font-medium text-[var(--color-fg)]">
                正在解析
                {pendingName ? (
                  <span className="ml-1.5 font-mono text-[12px] text-[var(--color-fg-muted)]">
                    {pendingName}
                  </span>
                ) : null}
              </p>
              <p className="mt-2 text-[12px] text-[var(--color-fg-subtle)]">
                引擎链正在跑，结果出来自动铺开对照视图
              </p>
            </motion.div>
          ) : (
            <motion.div
              key="idle"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: EASE_OUT }}
            >
              <p className="text-[15px] font-medium text-[var(--color-fg)]">
                拖进来，或点下面选文件
              </p>
              <p className="mt-2 text-[12px] leading-relaxed text-[var(--color-fg-subtle)]">
                PDF、Word、Excel、PPT、图片……
                <br />
                解析完直接在这里看原文与块的对照
              </p>
            </motion.div>
          )}
        </AnimatePresence>

        <input
          ref={inputRef}
          type="file"
          className="sr-only"
          onChange={(e) => {
            pick(e.target.files);
            // 重置 value——否则同一个文件再选一次不会触发 change。
            e.target.value = "";
          }}
        />

        <button
          type="button"
          disabled={busy || disabled}
          onClick={() => inputRef.current?.click()}
          className={
            "glow-border mt-6 flex items-center gap-2 rounded-xl px-5 py-2.5 " +
            "text-[13px] font-medium text-white transition-all " +
            "disabled:opacity-40 " +
            (busy || disabled
              ? "bg-[var(--color-fg-subtle)]"
              : "bg-[var(--color-primary)] hover:brightness-110 active:scale-[0.98]")
          }
        >
          <Upload className="h-4 w-4" />
          {busy ? "解析中…" : "选择文件"}
        </button>

        {/* 历史任务：不用手抄任务 ID。 */}
        <HistoryStrip />
      </motion.div>
    </div>
  );
}

/**
 * 最近任务。
 *
 * 这是「不用手填任务 ID」的另一半——不只是能在空态上传，之前传过的也能
 * 一键回来。做成一行紧凑的胶囊，不喧宾夺主。
 *
 * **什么时候加载**：空态（没结果）时才有意义——有结果时下方就是解析
 * 视图，挤一个历史条进去反而乱。所以只在空态挂载，由 mount 触发拉取。
 */
function HistoryStrip() {
  const [jobs, setJobs] = useState<
    { jobId: string; status: string; createdAt: string }[]
  >([]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const list = await fetchJobs(8);
        if (!cancelled) setJobs(list.items);
      } catch {
        // 历史拿不到不是致命错误——空态照样能用。
        if (!cancelled) setJobs([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (!jobs.length) return null;

  return (
    <div className="mt-8 w-full">
      <p className="mb-2 text-[11px] tracking-wide text-[var(--color-fg-subtle)]">
        最近的解析
      </p>
      <div className="flex flex-wrap justify-center gap-1.5">
        {jobs.map((job) => (
          <button
            key={job.jobId}
            onClick={() => {
              window.dispatchEvent(
                new CustomEvent("pumice:load-job", { detail: job.jobId }),
              );
            }}
            title={job.jobId}
            className="rounded-lg border border-[var(--color-border)] px-2 py-1 font-mono text-[10px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
          >
            {job.jobId.slice(0, 8)}
            <span
              className={
                "ml-1.5 " +
                (job.status === "succeeded"
                  ? "text-[var(--color-accent)]"
                  : job.status === "failed"
                    ? "text-[var(--color-poor)]"
                    : "text-[var(--color-warm)]")
              }
            >
              {job.status === "succeeded"
                ? "完成"
                : job.status === "failed"
                  ? "失败"
                  : "进行中"}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

export { X };
