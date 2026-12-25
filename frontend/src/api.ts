/**
 * 与 Pumice 服务端的接口契约。
 *
 * 字段口径见 ADR-003（输出 schema）与 UG-17（进度推送 / 原文取回）。
 * 前端只消费已冻结的契约面，不自行推导——服务端改了契约这里会先炸。
 *
 * **认证走会话 cookie，不走 API Key**（见 `ui_session.py` 与 ADR-015）：
 * API Key 是后端实现细节，操作员不该碰。页面在 `/ui/` 加载时由服务端签发
 * HttpOnly cookie，之后所有请求自动带上——前端代码里根本没有 Key 这个概念。
 *
 * **全部走 `/ui/api/*`**：`/v1/*` 是 ADR-011 冻结的客户契约面，操作台的
 * 管理动作（引擎清单 / 取消 / 批量 / 血缘 / 导出 / 统计）一律挂在 UI 自留地。
 */

export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export type BlockType = "text" | "table" | "image";

/** 块类型过滤（原文叠加层与块列表共用）。 */
export type BlockFilter = Record<BlockType, boolean>;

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

export type JobState = "notStarted" | "running" | "succeeded" | "failed" | "canceled";

export interface JobStatus {
  jobId: string;
  status: JobState;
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

/**
 * 逐页遥测（哪个引擎算的、用了多久）。
 *
 * `durationMs` 目前恒为 `None`（`router.py` 硬写）——不要当 0 用，
 * 界面要么不显示，要么显示「—」。
 */
export interface JobPage {
  page?: number;
  engine?: string;
  durationMs?: number | null;
  outcome?: string;
  reason?: string;
  tier?: number;
  counts?: { blocks?: number; chars?: number; tables?: number };
  [key: string]: unknown;
}

/**
 * 降级链的每一档尝试记录。
 *
 * **字段名是 `engine`，不是 `plugin`**——`router.py` 写的是 `engine`。
 * 上一版前端读 `tier.plugin`，结果降级链每档都显示成「档 N」，引擎名永不
 * 出现。这条注释是为了下次别再写反。
 */
export interface JobTier {
  tier?: number;
  engine?: string;
  outcome?: string;
  durationMs?: number;
  pagesRequested?: number;
  pagesFilled?: number;
  pagesEscalated?: number;
  blocksProduced?: number;
  blocksKept?: number;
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
  status: JobState;
  /** 同一事件体的可选字段：老客户端只读 seq/status 不受影响。 */
  progress?: JobProgress;
  result?: ParseResult;
  error?: { code?: string; message?: string };
}

/**
 * 文件库里的一行。
 *
 * 比正式面的 `JobSummary` 多几样操作台真正要用的：文件名、格式、体积、
 * 重解析血缘。列表里全是 32 位十六进制 ID 的话，操作员认不出哪个是自己的文件。
 */
export interface UiJobSummary {
  jobId: string;
  status: JobState;
  createdAt: string;
  finishedAt: string | null;
  fileName: string;
  format: string;
  inputBytes: number;
  /** 重解析血缘：从哪个任务派生而来。原始提交为 null。 */
  parentJobId: string | null;
  retainSource: boolean;
}

/** 页头统计（一次随列表返回，翻页不变）。 */
export interface FileStats {
  total: number;
  byStatus: Record<JobState, number>;
  byFormat: Record<string, number>;
  totalBytes: number;
  active: number;
}

export interface UiFileList {
  items: UiJobSummary[];
  nextCursor: string | null;
  stats: FileStats;
}

export interface UiJobList {
  items: UiJobSummary[];
  nextCursor: string | null;
}

/** 批量操作逐条成败的结果。 */
export interface UiBatchOutcome {
  jobIds: string[];
  rejected: { fileName?: string; jobId?: string; code: string; message: string }[];
}

/**
 * 批量提交的结果。
 *
 * 逐文件的账：成功的进 `jobIds`，失败的进 `rejected`（带自己的错误码）。
 * 一个加密文件不该让整批失败。
 */
export interface UiBatchResult {
  jobIds: string[];
  rejected: { fileName: string; code: string; message: string }[];
}

export interface BatchDeleteResult {
  deleted: string[];
  skipped: { jobId: string; code: string; message: string }[];
}

/** 引擎清单里的一档插件。 */
export interface EngineMember {
  name: string;
  available: boolean;
  supported: boolean;
  licenseId: string | null;
  requiresGpu: boolean;
  installHint: string;
  rejectedReason: string | null;
}

export interface EngineTier {
  index: number;
  converter: { name: string; available: boolean } | null;
  plugins: EngineMember[];
}

export interface EngineFormat {
  ready: boolean;
  engines: string[];
  defaultEngine: string | null;
  tiers: EngineTier[];
}

export interface EngineCatalog {
  formats: Record<string, EngineFormat>;
  rejectedPlugins: Record<string, string>;
}

export interface LineageNode {
  jobId: string;
  status: JobState;
  fileName: string;
  createdAt: string;
  depth: number;
}

export interface LineageTree {
  root: LineageNode;
  nodes: LineageNode[];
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

/** 发请求。`credentials: "include"` 让会话 cookie 随请求带上。 */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    credentials: "include",
  });
  if (!res.ok) {
    throw await toApiError(res);
  }
  return (await res.json()) as T;
}

async function toApiError(res: Response): Promise<ApiError> {
  let code = String(res.status);
  let message = `${res.status} ${code}`;
  try {
    const body = await res.json();
    code = body?.error?.code ?? code;
    message = body?.error?.message ?? message;
  } catch {
    /* 响应体不是 JSON 时保留状态码 */
  }
  return new ApiError(res.status, code, message);
}

export function fetchJob(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/jobs/${encodeURIComponent(jobId)}`);
}

export function fetchResult(jobId: string): Promise<JobStatus> {
  return request<JobStatus>(`/jobs/${encodeURIComponent(jobId)}/result`);
}

export function fetchTimings(jobId: string): Promise<{ progress?: JobProgress }> {
  return request(`/jobs/${encodeURIComponent(jobId)}/timings`);
}

/** 任务列表（旧形状，保留给命令面板等窄用例）。 */
export function fetchJobs(limit = 20): Promise<UiJobList> {
  return request<UiJobList>(`/jobs?limit=${limit}`);
}

export interface FileQuery {
  cursor?: string | null;
  limit?: number;
  status?: string;
  format?: string;
  q?: string;
  order?: "asc" | "desc";
}

/** 文件库列表：带筛选、搜索、倒序，以及页头统计。 */
export function fetchFiles(query: FileQuery = {}): Promise<UiFileList> {
  const params = new URLSearchParams();
  if (query.cursor) params.set("cursor", query.cursor);
  params.set("limit", String(query.limit ?? 50));
  if (query.status) params.set("status", query.status);
  if (query.format) params.set("format", query.format);
  if (query.q) params.set("q", query.q);
  if (query.order) params.set("order", query.order);
  return request<UiFileList>(`/files?${params.toString()}`);
}

export function fetchStats(): Promise<FileStats> {
  return request<FileStats>("/stats");
}

/** 引擎清单：哪些格式、有哪些引擎、哪个会被用、被拒的为什么。 */
export function fetchEngines(): Promise<EngineCatalog> {
  return request<EngineCatalog>("/engines");
}

/**
 * 批量上传并解析。
 *
 * 字段名 `file` **可重复**——对应 `<input type="file" multiple>`。
 * 逐文件成败：能进队列的进 `jobIds`，不能的进 `rejected`。
 * `plugin` 给定时整批锁定到该引擎（不指定走降级链）。
 */
export async function uploadDocuments(
  files: File[],
  plugin?: string,
): Promise<UiBatchResult> {
  const form = new FormData();
  for (const file of files) form.append("file", file);
  if (plugin) form.append("plugin", plugin);
  const res = await fetch(`${BASE}/jobs/batch`, {
    method: "POST",
    body: form,
    credentials: "include",
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as UiBatchResult;
}

/**
 * 重解析：用同一个原文再解一遍。
 *
 * 产出的是**新任务**（带 `parentJobId` 指回原任务），原任务的结果不动。
 * 原文没保留时服务端返回 403 `source_not_retained`。
 */
export function reparseDocument(jobId: string, plugin?: string): Promise<JobStatus> {
  const suffix = plugin ? `?plugin=${encodeURIComponent(plugin)}` : "";
  return request<JobStatus>(
    `/jobs/${encodeURIComponent(jobId)}/reparse${suffix}`,
    { method: "POST" },
  );
}

/** 取消一个排队中或运行中的任务。 */
export function cancelJob(jobId: string): Promise<{ status: string }> {
  return request(`/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
}

/** 删除任务（任务行 + 原文 + 结果 + 渲染视图一起消失）。运行中返回 409。 */
export async function deleteDocument(jobId: string): Promise<void> {
  const res = await fetch(`${BASE}/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
    credentials: "include",
  });
  if (!res.ok) throw await toApiError(res);
}

/** 批量删除。逐条成败——运行中的跳过。 */
export function batchDelete(jobIds: string[]): Promise<BatchDeleteResult> {
  return request<BatchDeleteResult>("/jobs/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jobIds }),
  });
}

/** 批量重解析。`plugin` 给定时整批换引擎。 */
export function batchReparse(
  jobIds: string[],
  plugin?: string,
): Promise<UiBatchOutcome> {
  const suffix = plugin ? `?plugin=${encodeURIComponent(plugin)}` : "";
  return request<UiBatchOutcome>(`/jobs/batch-reparse${suffix}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jobIds }),
  });
}

/** 重解析血缘树（从根往下整棵）。 */
export function fetchLineage(jobId: string): Promise<LineageTree> {
  return request<LineageTree>(`/jobs/${encodeURIComponent(jobId)}/lineage`);
}

/** 导出结果的 URL（markdown / json / html）。给 <a href> 直接点用。 */
export function exportUrl(
  jobId: string,
  format: "md" | "json" | "html",
  download = true,
): string {
  const suffix = download ? "&download=1" : "";
  return `${BASE}/jobs/${encodeURIComponent(jobId)}/export?format=${format}${suffix}`;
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
 * 返回 MIME 是因为调用方要靠它决定用哪个：PDF 原文 pdf.js 能直接打开，
 * 不必去要渲染视图；Office 原文打不开，才需要服务端渲染出来的 PDF。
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
