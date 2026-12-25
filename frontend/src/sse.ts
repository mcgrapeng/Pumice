import { useEffect, useRef } from "react";
import type { JobEvent, JobState } from "./api";

/**
 * 订阅任务状态流（SSE）。
 *
 * 用 fetch + ReadableStream 而不是 EventSource：EventSource 不支持自定义
 * header，而这里走的是会话 cookie（`credentials: "include"`）。
 *
 * 断线重连带 Last-Event-ID 续传——服务端的事件 id 是状态序号，所以续传
 * 既不漏也不重。
 *
 * **上一版这个模块是死代码**：`subscribeToJob` 导出了但全仓零 import，
 * 审阅页用 2 s 轮询。服务端 `/ui/api/jobs/{id}/events` 早就就绪。现在做成
 * hook，卸载时能真正取消——裸 async 函数没法取消，组件卸载后还在读流。
 */

const MAX_ATTEMPTS = 6;
/** 终态：进到这里就不再重连。静态字符串表用 Record，不用 Set。 */
const TERMINAL: Record<JobState, boolean> = {
  notStarted: false,
  running: false,
  succeeded: true,
  failed: true,
  canceled: true,
};

export interface SubscribeOptions {
  jobId: string;
  /** 收到任何事件（含进度快照）时调用。 */
  onEvent: (event: JobEvent) => void;
  /** 进终态时调用一次。 */
  onTerminal?: (event: JobEvent) => void;
  onError?: (message: string) => void;
}

/**
 * 订阅一个任务的进度流。返回 `cancel`——组件卸载或换任务时调它。
 *
 * 非 2xx（会话失效 / 任务不存在）不重试：重试也没用。
 */
export function subscribeToJob({ jobId, onEvent, onTerminal, onError }: SubscribeOptions): () => void {
  const controller = new AbortController();
  let cursor = 0;

  void (async () => {
    for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
      if (controller.signal.aborted) return;
      const headers: Record<string, string> = {};
      if (cursor) headers["Last-Event-ID"] = String(cursor);

      let res: Response | null = null;
      try {
        res = await fetch(`/ui/api/jobs/${encodeURIComponent(jobId)}/events`, {
          headers,
          credentials: "include",
          signal: controller.signal,
        });
      } catch {
        if (controller.signal.aborted) return;
        res = null;
      }

      if (!res || !res.ok || !res.body) {
        if (res && !res.ok) {
          onError?.(`进度订阅失败：${res.status}`);
          return;
        }
        await sleep(1000 * (attempt + 1), controller.signal);
        continue;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });

          // SSE 以空行分隔事件。
          let idx: number;
          while ((idx = buffer.indexOf("\n\n")) >= 0) {
            const raw = buffer.slice(0, idx);
            buffer = buffer.slice(idx + 2);
            const dataLine = raw.split("\n").find((l) => l.startsWith("data:"));
            if (!dataLine) continue;
            let event: JobEvent;
            try {
              event = JSON.parse(dataLine.slice(5).trim()) as JobEvent;
            } catch {
              continue;
            }
            if (typeof event.seq === "number") cursor = event.seq;
            onEvent(event);
            if (TERMINAL[event.status]) {
              onTerminal?.(event);
              return;
            }
          }
        }
      } catch {
        if (controller.signal.aborted) return;
        // 读流出错：走重连。
      }

      // 流自然结束但没收到终态：重连续传。
      await sleep(1000, controller.signal);
    }
    onError?.("进度订阅中断，可重新载入查看结果。");
  })();

  return () => controller.abort();
}

/**
 * 订阅并把事件喂给回调的 hook。
 *
 * `enabled=false` 时不连（任务已是终态就不必订阅）。
 */
export function useJobEvents(
  jobId: string,
  enabled: boolean,
  onEvent: (event: JobEvent) => void,
  onTerminal?: (event: JobEvent) => void,
  onError?: (message: string) => void,
): void {
  // 回调用 ref 存住：它们每次渲染都是新函数，进依赖会让流反复重连。
  const handlers = useRef({ onEvent, onTerminal, onError });
  handlers.current = { onEvent, onTerminal, onError };

  useEffect(() => {
    if (!jobId || !enabled) return;
    return subscribeToJob({
      jobId,
      onEvent: (e) => handlers.current.onEvent(e),
      onTerminal: (e) => handlers.current.onTerminal?.(e),
      onError: (m) => handlers.current.onError?.(m),
    });
  }, [jobId, enabled]);
}

/**
 * 可被 abort 打断的延时。
 *
 * 用 `new Promise` 而不是 `Promise.withResolvers`：后者是 ES2024，
 * chrome 119 / safari 17.4 才有，而本仓下限是 chrome 111 / safari 15
 * （见 package.json 的 browserslist）。构建目标 es2022 不做 polyfill，
 * 用了会在下限浏览器上直接抛 TypeError。
 */
function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}
