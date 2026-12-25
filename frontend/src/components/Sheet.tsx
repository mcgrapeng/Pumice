import { Dialog } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";

/**
 * 侧边抽屉。
 *
 * 用 Base UI 的 Dialog 做基座（不是手写 div）：焦点陷阱、Esc 关闭、
 * `aria-modal`、打开时锁滚动、关闭后把焦点还回触发元素——这些无障碍
 * 细节手写容易漏，漏了键盘用户就出不来。
 *
 * 遮罩不用 `backdrop-filter`：打开期间整屏模糊在软件合成下很贵。
 */
export function Sheet({
  open,
  onClose,
  title,
  children,
  width = 420,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  width?: number;
  footer?: ReactNode;
}) {
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-[var(--color-canvas-sunk)]/70 transition-opacity duration-[var(--dur-base)] data-[ending-style]:opacity-0 data-[starting-style]:opacity-0" />
        <Dialog.Popup
          className="fixed right-0 top-0 z-50 flex h-full flex-col border-l border-[var(--color-line-strong)] bg-[var(--color-surface)] shadow-[var(--shadow-lg)] outline-none transition-transform duration-[var(--dur-slow)] ease-[var(--ease-drawer)] data-[ending-style]:translate-x-6 data-[ending-style]:opacity-0 data-[starting-style]:translate-x-6 data-[starting-style]:opacity-0"
          style={{ width }}
        >
          <header className="flex shrink-0 items-center justify-between border-b border-[var(--color-line)] px-4 py-3">
            <Dialog.Title className="truncate text-[13.5px] font-medium">{title}</Dialog.Title>
            <Dialog.Close
              aria-label="关闭"
              className="rounded-[var(--radius-md)] p-1 text-[var(--color-ink-subtle)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
            >
              <X className="h-4 w-4" />
            </Dialog.Close>
          </header>
          <div className="min-h-0 flex-1 overflow-auto p-4">{children}</div>
          {footer && (
            <footer className="shrink-0 border-t border-[var(--color-line)] px-4 py-3">
              {footer}
            </footer>
          )}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
