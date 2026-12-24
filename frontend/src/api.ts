/**
 * 与 Pumice 服务端的接口契约。
 *
 * 字段口径见 ADR-003（输出 schema）与 UG-17（进度推送 / 原文取回）。
 * 前端只消费已冻结的契约面，不自行推导——服务端改了契约这里会先炸。
 *
 * **认证走会话 cookie，不走 API Key**（见 `ui_session.py` 与 ADR-015）：
 * API Key 是后端实现细节，操作员不该碰。页面在 `/ui/` 加载时由服务端签发
 * HttpOnly cookie，之后所有请求自动带上——前端代码里根本没有 Key 这个概念。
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
  /** 进度/耗时快照（ADR-012 元数据，不进结果体）。 */
  progress?: JobProgress;
}

/** 分阶段耗时（read / parse / persist）。 */
export interface JobStage {
  name: string;
  state?: string;
  durationMs?: number;
  pagesDone?: number | null;
  pagesTotal?: number | null;
}

/** 逐页遥测（哪个引擎算的、用了多久）。 */
export interface JobPage {
  page?: number;
  engine?: string;
  durationMs?: number;
  [key: string]: unknown;
}

/** 降级链的每一档尝试记录。 */
export interface JobTier {
  plugin?: string;
  outcome?: string;
  durationMs?: number;
  [key: string]: unknown;
}

/** 进度/耗时快照。全部字段可选：缺数据时看 `fallback`，不猜 0。 */
export interface JobProgress {
  stages?: JobStage[];
  pages?: JobPage[];
  tiers?: JobTier[];
  metrics?: Record<string, unknown>;
  fallback?: boolean;
}

export interface JobEvent {
  seq: number;
  status: JobStatus["status"];
  /** 同一事件体的可选字段：老客户端只读 seq/status 不受影响。 */
  progress?: JobProgress;
  result?: ParseResult;
  error?: { code?: string; message?: string };
}

export interface JobSummary {
  jobId: string;
  status: JobStatus["status"];
  createdAt: string;
  finishedAt: string | null;
}

export interface JobList {
  items: JobSummary[];
  nextCursor: string | null;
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

/**
 * UI 通道的基址。
 *
 * 与正式 API 分开是服务端的决定（ADR-015）：`/v1/*` 是给程序调用的、契约
 * 冻结的面；`/ui/api/*` 是操作台的自留地，用会话 cookie 认证。前端只碰
 * 后者——它要的就是「人操作」的那一套。
 */
const BASE = "/ui/api";

/**
 * 发请求。
 *
 * ``credentials: "include"`` 是必须的——会话 cookie 是跨路径共享的凭证，
 * 默认的 ``same-origin`` 也会带上同源 cookie，但显式写出来更清楚，也让
 * 将来若挂到别的源时行为是预期内的。
 */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    credentials: "include",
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
  return request<JobStatus>(`/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchResult(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/jobs/${encodeURIComponent(jobId)}/result`);
}

/** 任务列表。UI 的「历史」——操作员上传完就能回来找。 */
export function fetchJobs(limit = 20): Promise<JobList> {
  return request<JobList>(`/jobs?limit=${limit}`);
}

/**
 * 上传文件并解析。
 *
 * 走 ``multipart/form-data``，字段名 ``file``——服务端读的就是这个。
 * 界面要画「原文 ↔ 解析块」的对照，所以服务端默认会留存原文。
 */
export async function uploadDocument(file: File): Promise<JobStatus> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${BASE}/jobs`, {
    method: "POST",
    body: form,
    credentials: "include",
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
  return (await res.json()) as JobStatus;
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
  const res = await fetch(`${BASE}/jobs/${encodeURIComponent(jobId)}/${kind}`, {
    credentials: "include",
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
