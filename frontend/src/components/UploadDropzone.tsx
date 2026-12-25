import { useCallback, useRef, useState } from "react";
import { motion } from "motion/react";
import { FileUp, Upload, X } from "lucide-react";
import { cn, formatBytes } from "@/lib/utils";
import { useMotionTier } from "@/motion";
import { EnginePicker } from "./EnginePicker";

/**
 * 扩展名 → 引擎清单里的格式 id。
 *
 * 只需要覆盖上传面板能接收的常见格式；拿不准返回 `pdf`（引擎清单最全）。
 * 猜错不影响解析——后端的 `plugin` 表单字段会按真实格式校验。
 */
const EXT_TO_FORMAT: Record<string, string> = {
  pdf: "pdf",
  doc: "doc",
  docx: "docx",
  xls: "xls",
  xlsx: "xlsx",
  ppt: "ppt",
  pptx: "pptx",
  md: "markdown",
  markdown: "markdown",
  txt: "txt",
  html: "html",
  htm: "html",
  csv: "csv",
  epub: "epub",
  png: "png",
  jpg: "jpg",
  jpeg: "jpg",
  tiff: "tiff",
  bmp: "bmp",
  gif: "gif",
};

function formatOf(fileName: string): string {
  const ext = fileName.split(".").pop()?.toLowerCase() ?? "";
  return EXT_TO_FORMAT[ext] ?? "pdf";
}

/**
 * 上传面板 —— 解析闭环的第一步。
 *
 * 支持多选 + 引擎锁定（「这批文件都走这个引擎」）。引擎锁定的语义与后端的
 * `plugin` 表单字段一致。
 */
export function UploadDropzone({
  onFile,
  onFiles,
  busy,
  disabled,
  variant = "panel",
}: {
  /** 单文件回调（hero 形态用）。 */
  onFile?: (file: File) => void;
  /** 多文件回调（panel 形态用），带可选引擎锁定。 */
  onFiles?: (files: File[], plugin?: string) => void;
  busy?: boolean;
  disabled?: boolean;
  variant?: "panel" | "hero";
}) {
  const { tier } = useMotionTier();
  const [dragging, setDragging] = useState(false);
  const [pending, setPending] = useState<File[]>([]);
  const [plugin, setPlugin] = useState<string | undefined>(undefined);
  const inputRef = useRef<HTMLInputElement>(null);

  const pick = useCallback(
    (list: FileList | null) => {
      const files = list ? Array.from(list) : [];
      if (!files.length) return;
      if (variant === "hero" && onFile) {
        onFile(files[0]);
        return;
      }
      setPending((prev) => [...prev, ...files]);
    },
    [onFile, variant],
  );

  const submit = () => {
    if (!pending.length || busy || disabled) return;
    if (onFiles) onFiles(pending, plugin);
    else if (onFile) onFile(pending[0]);
    setPending([]);
  };

  const isHero = variant === "hero";

  return (
    <div className={cn("flex flex-col gap-3", isHero && "h-full")}>
      <div
        className={cn(
          "relative grid place-items-center rounded-[var(--radius-lg)] border-2 border-dashed transition-colors duration-[var(--dur-fast)]",
          isHero ? "min-h-[280px] flex-1" : "py-8",
          dragging
            ? "border-[var(--color-accent)] bg-[var(--color-accent-wash)]"
            : "border-[var(--color-line)] bg-[var(--color-canvas-sunk)]/50",
        )}
        onDragOver={(e) => {
          e.preventDefault();
          if (!busy && !disabled) setDragging(true);
        }}
        onDragLeave={(e) => {
          if (e.currentTarget.contains(e.relatedTarget as Node)) return;
          setDragging(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (busy || disabled) return;
          pick(e.dataTransfer.files);
        }}
      >
        <div className="flex flex-col items-center gap-2 px-4 text-center">
          <motion.div
            animate={tier === "static" ? undefined : { scale: dragging ? 1.08 : 1 }}
            transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
            className="grid h-10 w-10 place-items-center rounded-full bg-[var(--color-accent-wash)]"
          >
            <FileUp className="h-5 w-5 text-[var(--color-accent)]" aria-hidden />
          </motion.div>
          <p className="text-[13px]">{dragging ? "松手即可加入" : "把文件拖进来"}</p>
          <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
            PDF / Word / Excel / PPT / Markdown / TXT
          </p>
          <button
            onClick={() => inputRef.current?.click()}
            disabled={busy || disabled}
            className="mt-1 flex items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--color-line-control)] px-3 py-1.5 text-[12.5px] text-[var(--color-ink-muted)] transition-colors hover:border-[var(--color-line-strong)] hover:text-[var(--color-ink)] disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" aria-hidden />
            选择文件
          </button>
          <input
            ref={inputRef}
            type="file"
            multiple={!isHero}
            className="hidden"
            onChange={(e) => {
              pick(e.target.files);
              e.target.value = "";
            }}
          />
        </div>
      </div>

      {/* 引擎锁定：可选。不选走降级链。只有选中文件后才显示——引擎清单是按
          格式给的，没文件无从谈起。 */}
      {pending.length > 0 && (
        <div className="flex items-start gap-2">
          <span className="mt-1.5 shrink-0 whitespace-nowrap text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
            引擎
          </span>
          <EnginePicker
            value={plugin}
            onChange={setPlugin}
            format={formatOf(pending[0].name)}
            allowAuto
          />
        </div>
      )}

      {pending.length > 0 && (
        <ul className="space-y-1">
          {pending.map((file, index) => (
            <li
              key={`${file.name}-${index}`}
              className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--color-line)] px-2.5 py-1.5 text-[12.5px]"
            >
              <span className="min-w-0 flex-1 truncate">{file.name}</span>
              <span className="tnum shrink-0 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                {formatBytes(file.size)}
              </span>
              <button
                onClick={() => setPending((prev) => prev.filter((_, i) => i !== index))}
                aria-label={`移除 ${file.name}`}
                className="shrink-0 text-[var(--color-ink-subtle)] hover:text-[var(--color-danger)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}

      {pending.length > 0 && (
        <button
          onClick={submit}
          disabled={busy || disabled}
          className="flex items-center justify-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-2 text-[13px] font-medium text-[var(--color-accent-fg)] transition-colors hover:bg-[var(--color-accent-hover)] disabled:opacity-50"
        >
          解析 {pending.length} 个文件
        </button>
      )}
    </div>
  );
}
