import { useEffect, useRef } from "react";

/**
 * 全局快捷键。
 *
 * 形如 `mod+k`（⌘/Ctrl+K）、`shift+?`、`g f`（双键序列）的写法。
 * 输入框内忽略：在搜索框里敲 `g` 不该触发导航。
 *
 * 双键序列（`g f`）实现：按第一键后记状态，1 秒内等第二键。超时清掉。
 */
export interface Hotkey {
  /** 形如 `mod+k` / `escape` / `g f` / `delete`。 */
  keys: string;
  description: string;
  handler: (event: KeyboardEvent) => void;
}

const SEQUENCE_TIMEOUT_MS = 1000;

export function useHotkeys(hotkeys: Hotkey[]): void {
  const ref = useRef(hotkeys);
  ref.current = hotkeys;

  useEffect(() => {
    let pending: string | null = null;
    let timer: number | null = null;

    const clearPending = () => {
      pending = null;
      if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
    };

    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      const typing =
        tag === "INPUT" ||
        tag === "TEXTAREA" ||
        tag === "SELECT" ||
        target?.isContentEditable === true;
      if (typing) return;

      const pressed = normalizeEvent(event);
      if (!pressed) return;

      if (pending !== null) {
        const combo = `${pending} ${pressed}`;
        clearPending();
        const hit = ref.current.find((h) => h.keys === combo);
        if (hit) {
          event.preventDefault();
          hit.handler(event);
        }
        return;
      }

      // 先试单键 / 修饰键组合
      const direct = ref.current.find((h) => h.keys === pressed);
      if (direct && !direct.keys.includes(" ")) {
        event.preventDefault();
        direct.handler(event);
        return;
      }

      // 再看是不是某个序列的首键
      const isSequenceStart = ref.current.some(
        (h) => h.keys.startsWith(`${pressed} `),
      );
      if (isSequenceStart) {
        pending = pressed;
        timer = window.setTimeout(clearPending, SEQUENCE_TIMEOUT_MS);
      }
    };

    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      clearPending();
    };
  }, []);
}

/** 把键盘事件归一化成 `mod+k` / `escape` / `?` 这样的串。 */
function normalizeEvent(event: KeyboardEvent): string | null {
  const key = event.key;
  if (!key) return null;
  const lower = key.length === 1 ? key.toLowerCase() : key.toLowerCase();
  const parts: string[] = [];
  if (event.metaKey || event.ctrlKey) parts.push("mod");
  if (event.altKey) parts.push("alt");
  if (event.shiftKey && key.length > 1) parts.push("shift");
  // shift 打出来的字符本身已是大写或符号（? 等），不再额外加 shift
  if (event.shiftKey && key.length === 1 && /[?]/.test(key)) {
    parts.push("shift");
  }
  const base = lower === " " ? "space" : lower;
  if (parts.length === 0) return base;
  if (parts.includes("shift") && key.length === 1) {
    // shift+? 这类：去掉重复的 shift 前缀，用 `shift+?`
    const rest = parts.filter((p) => p !== "shift");
    return [...rest, "shift", base].join("+");
  }
  return [...parts, base].join("+");
}
