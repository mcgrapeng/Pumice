import { apiKey, type JobEvent } from "./api";

/**
 * 订阅任务状态流（SSE）。
 *
 * 用 fetch + ReadableStream 而不是 EventSource：EventSource 不支持自定义
 * header，而鉴权走 X-Pumice-Api-Key（放 query 会进 access log）。
 *
 * 断线重连带 Last-Event-ID 续传——服务端的事件 id 是状态序号
 * （Task.status_seq），所以续传既不漏也不重。
 */
export interface SubscribeOptions {
  jobId: string;
  onEvent: (event: JobEvent) => void;
  onTerminal: () => void;
  onError?: (message: string) => void;
}

const MAX_ATTEMPTS = 6;

export async function subscribeToJob({
  jobId,
  onEvent,
  onTerminal,
  onError,
}: SubscribeOptions): Promise<void> {
  let cursor = 0;

  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    const headers: Record<string, string> = {};
    const key = apiKey();
    if (key) headers["X-Pumice-Api-Key"] = key;
    if (cursor) headers["Last-Event-ID"] = String(cursor);

    let res: Response | null = null;
    try {
      res = await fetch(`/v1/jobs/${encodeURIComponent(jobId)}/events`, { headers });
    } catch {
      res = null;
    }

    if (!res || !res.ok || !res.body) {
      // 非 2xx 是鉴权或任务不存在，重试无意义。
      if (res && !res.ok) {
        onError?.(`进度订阅失败：${res.status}`);
        return;
      }
      await sleep(1000 * (attempt + 1));
      continue;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let sawTerminal = false;

    while (!sawTerminal) {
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
        if (
          event.status === "succeeded" ||
          event.status === "failed" ||
          event.status === "canceled"
        ) {
          sawTerminal = true;
          break;
        }
      }
    }

    if (sawTerminal) {
      onTerminal();
      return;
    }

    // 流自然结束但没收到终态：重连续传。
    await sleep(1000);
  }

  onError?.("进度订阅中断，可重新载入查看结果。");
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
