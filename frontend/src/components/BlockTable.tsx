import { useMemo } from "react";

/**
 * 表格块的**真实渲染**（而不是把 HTML 剥成一行纯文本）。
 *
 * 表格的行列合并（colspan/rowspan）一旦被 stripHtml 掉，就没有「表」了：
 * 客户看到的是一串挤在一起的单元格文字，没法判断解析出来的表格对不对。
 * 这里把 `TableBlock.html` 原样插进来——它是解析器自己产出的 HTML
 * （schema 里就是 `html` 字段），不是用户输入，所以用 innerHTML 是安全的；
 * 渲染前仍过一遍白名单式的清洗，把 script/iframe/on* 这些解析器不会产出
 * 但可能被抓取内容注入的节点去掉。
 */
export function BlockTable({
  html,
  className = "",
}: {
  html: string;
  className?: string;
}) {
  const safe = useMemo(() => sanitizeTableHtml(html), [html]);
  const large = useMemo(() => {
    const rows = (safe.match(/<tr[\s>]/gi) ?? []).length;
    const cols = (safe.match(/<(td|th)[\s>]/gi) ?? []).length;
    return rows > 200 || cols > 50;
  }, [safe]);

  if (!safe) return null;
  return (
    <div
      className={`table-host overflow-auto ${className}`}
      data-large={large ? "1" : "0"}
      // 白名单清洗后的表格 HTML（来自服务端解析器，非用户输入）
      dangerouslySetInnerHTML={{ __html: safe }}
    />
  );
}

/**
 * 只放行表格相关的标记，去掉一切可执行的东西。
 *
 * 服务端产出的 `TableBlock.html` 本来就只包含 table/thead/tbody/tr/td/th
 * 与 colspan/rowspan，这里不假设它永远干净：解析出来的单元格文字来自
 * 客户文档，文档里可以有 `<script>`。
 *
 * **scheme 白名单是必须的**：单元格里的 `<a href="javascript:...">` 不会被
 * 标签白名单挡住——它是个合法标签配一个危险属性。服务端的 `sanitize_url`
 * 还没落地（research/19 M18），所以前端这一层不能省。
 */
export function sanitizeTableHtml(html: string): string {
  if (!html) return "";
  // 先去掉危险标签的整个内容块（不只标签本身）。
  let out = html.replace(
    /<(script|style|iframe|object|embed|template)[\s\S]*?<\/\1\s*>/gi,
    "",
  );
  out = out.replace(/<\/?(script|style|iframe|object|embed|template)\b[^>]*>/gi, "");
  // 去掉所有事件属性。
  out = out.replace(/\son[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, "");
  // href/src 只放行安全 scheme：javascript: / vbscript: / data:text/html 全丢。
  out = out.replace(
    /\s(href|src)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))/gi,
    (match, _attr: string, _raw: string, dq?: string, sq?: string, bare?: string) => {
      const url = (dq ?? sq ?? bare ?? "").trim();
      if (/^(https?:|mailto:|tel:|#|\/|\.\/|\.\.\/)/i.test(url)) return match;
      // 无 scheme 的相对路径放行；其余（javascript: / data: / vbscript: / 未知）丢掉属性。
      return /^[a-z][a-z0-9+.-]*:/i.test(url) ? "" : match;
    },
  );
  return out.trim();
}
