/**
 * 与 Pumice 服务端的接口契约。
 *
 * 字段口径见 ADR-003（输出 schema）与 UG-17（进度推送 / 原文取回）。
 * 前端只消费已冻结的契约面，不自行推导——服务端改了契约这里会先炸。
 */

export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export type BlockType = "text" | "table" | "image";

export interface ContentBlock {
  type: BlockType;
  text?: string;
  html?: string;
  page_number: number;
  bbox?: BBox;
  content_origin?: string;
  heading_level?: number | null;
}

export interface PageQuality {
  page: number;
  grade: "excellent" | "good" | "fair" | "poor" | "unspecified";
  garbleRatio: number;
  breaks?: string[];
}

export interface Diagnostics {
  degraded?: boolean;
  degraded_from?: string;
  degraded_to?: string;
  degraded_reason?: string;
  truncated?: boolean;
  truncate_reasons?: string[];
  warnings?: string[];
  empty?: boolean;
}

export interface ParseResult {
  content: ContentBlock[];
  extra?: {
    engine__primary?: string;
    engine__pages?: Record<string, string>;
    pumice__page_quality?: { pages?: PageQuality[] };
    [key: string]: unknown;
  };
  diagnostics?: Diagnostics;
}

export interface JobStatus {
  jobId: string;
  status: "notStarted" | "running" | "succeeded" | "failed" | "canceled";
  result?: ParseResult;
  error?: { code?: string; message?: string };
}

export interface JobEvent {
  seq: number;
  status: JobStatus["status"];
}

/** API Key 走 header，不放 query——query 会进 access log。 */
function apiKey(): string {
  return localStorage.getItem("pumice.apiKey") || "";
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const key = apiKey();
  const res = await fetch(path, {
    ...init,
    headers: {
      ...(key ? { "X-Pumice-Api-Key": key } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let code = String(res.status);
    let message = `${res.status} ${code}`;
    try {
      const body = await res.json();
      code = body?.error?.code ?? code;
      message = body?.error?.message ?? message;
    } catch {
      /* 响应体不是 JSON 时保留状态码 */
    }
    throw new ApiError(res.status, code, message);
  }
  return (await res.json()) as T;
}

export function fetchJob(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/v1/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchResult(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/v1/jobs/${encodeURIComponent(jobId)}/result`);
}

/** 原文 / 渲染视图。返回二进制，失败抛 ApiError。 */
export interface SourceBlob {
  blob: Blob;
  /** 服务端给的 MIME。按格式查表，查不到退到 application/octet-stream。 */
  contentType: string;
}

/**
 * 取原文或渲染视图。
 *
 * 返回 MIME 是因为调用方要靠它决定用哪个：
 * PDF 原文 pdf.js 能直接打开，不必去要渲染视图；Office 原文打不开，
 * 才需要服务端渲染出来的 PDF。
 */
export async function fetchSourceBlob(
  jobId: string,
  kind: "source" | "render",
): Promise<SourceBlob> {
  const key = apiKey();
  const res = await fetch(`/v1/jobs/${encodeURIComponent(jobId)}/${kind}`, {
    headers: key ? { "X-Pumice-Api-Key": key } : {},
  });
  if (!res.ok) {
    let code = String(res.status);
    try {
      const body = await res.json();
      code = body?.error?.code ?? code;
    } catch {
      /* 忽略 */
    }
    throw new ApiError(res.status, code, `${kind} 不可用：${code}`);
  }
  return {
    blob: await res.blob(),
    contentType: res.headers.get("content-type") ?? "application/octet-stream",
  };
}

export { apiKey };
