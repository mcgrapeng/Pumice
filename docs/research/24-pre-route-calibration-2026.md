# 24 · 页级预路由基准标定（ADR-017 P4，2026-12-25）

用途：用自建基准语料（`pumice.bench.corpus`）回答 ADR-017 P4 的三件事——
① `pdf-inspector.classify` 探针与 `extract_pages_markdown` 抽取的信号一致率；
② 干净页/表格页/空页上本地文本层 vs MinerU 的耗时与质量；
③ 据此决定 `DEFAULT_RULES` 与 `PUMICE_PDF_ENGINES` 默认序是否调整。

**取证方式**：本机实跑（`PYTHONPATH=src python3`），不改代码路径以外任何配置。
- 探针一致率：对 `build_all()` 的 5 份 PDF 样本 + `build_perf_samples()` 的 2 份 PDF
  样本逐页调 `pdf_inspector.classify_pdf_bytes` 与 `extract_pages_markdown_bytes`
  （`pdf-inspector` 1.27.2）。
- 引擎对比：`route(data, "pdf", plugin_hint=...)` 分别锁定 `pdf-inspector` 与 `mineru`；
  MinerU 为本地中继 `http://127.0.0.1:17348/file_parse` 转发的 3.4.2 实例
  （`/health` 自报 `version: 3.4.2`、`protocol_version: 2`）。该中继只在调标定期间
  可用，随后退出；表中 MinerU 数字为可用窗口内实测。
- 本机未设 `PUMICE_MINERU_URL` 时 MinerU 被准入拒掉（`registry.plugin_rejected`），
  默认栈只走本地引擎。

证据分级：`[已核验·实跑]`、`[已核验·源码]`。

---

## 一、信号一致率：`classify` vs `extract`（按页型矩阵）

索引口径（源码 + 实测）：`classify_pdf_bytes().pages_needing_ocr` 是 **0 基**
（实测 `perf_scan_10p` 返回 `[0..9]`）；`extract_pages_markdown_bytes()` 的
`pages_needing_ocr` / `pages_with_tables` / `pages_with_columns` 是 **1 基**
（同两份样本返回 `[1..10]` / `[2]`）。下表 1 基值已减一后再比较。

| 样本 | 页数 | classify `ocr` 页 | extract `ocr` 页 | `tables` 页 | `columns` 页 | OCR 页一致 |
|---|---:|---|---|---|---|---:|
| `pdf_columns` | 1 | [] | [] | [] | [0] | 1/1 |
| `pdf_table` | 1 | [] | [] | [0] | [] | 1/1 |
| `pdf_cross_page_table` | 2 | [] | [] | [] | [] | 2/2 |
| `pdf_blank_page` | 2 | [] | [1] | [] | [] | **1/2** |
| `pdf_page_labels` | 6 | [] | [] | [] | [] | 6/6 |
| `perf_pdf_10p` | 10 | [] | [] | [] | [] | 10/10 |
| `perf_scan_10p` | 10 | [0..9] | [0..9] | [] | [] | 10/10 |
| **合计** | **32** | 10 页 | 11 页 | 1 页 | 1 页 | **31/32（96.9%）** |

结论：

- `classify` 对扫描件整份全页命中的判据与 `extract` 逐页结果一致（`perf_scan_10p` 10/10）。
- 唯一分歧是 `pdf_blank_page` 的第 2 页（0 基页 1）：`classify` 返回
  `pages_needing_ocr=[]`、`confidence=0.5`、`pdf_type=text_based`；`extract` 的逐页
  `needs_ocr=True`。这与 ADR-017「后果」一节记录的现象同源——空白页场景 classify
  给不出 OCR 信号。
- `classify` 不提供表格/分栏/空白页信息（`pdf_type` 只有 `text_based`/`scanned`）：
  `pdf_table`、`pdf_columns` 在 classify 侧都是 `text_based`、`pages_needing_ocr=[]`，
  而 extract 能给出 `tables=[0]` / `columns=[0]`。因此默认策略表里 `table` / `layout` /
  `blank` 三条规则在真实探针下 **当前不可达**（标签不会出现），只有 `text` 与 `ocr`
  规则生效。

### 探针耗时

热态中位数（每份样本 5 次，`pdf_inspector` 已加载）：

| 样本 | `classify` | `extract_pages_markdown` |
|---|---:|---:|
| `pdf_columns` | 0.38 ms | 0.96 ms |
| `pdf_table` | 0.15 ms | 0.25 ms |
| `pdf_cross_page_table` | 0.25 ms | 0.97 ms |
| `pdf_blank_page` | 0.37 ms | 0.40 ms |

另一次冷态/10 页实测：`perf_pdf_10p` classify 0.94 ms vs extract 6.18 ms；
`perf_scan_10p` classify 1.89 ms vs extract 1.87 ms。预路由探针开销全部 ≤ 5 ms/文档
（ADR-017 验收 NFR-PERF-1/6 的口径）。若把探针从 classify 换成 extract，10 页文本
PDF 会多付约 6 ms 且随后 `pdf-inspector` 主路径还会再抽一遍（无缓存），本轮不换。

---

## 二、同语料对齐：本地文本层 vs MinerU（3.4.2）

`route(..., plugin_hint=...)` 锁定引擎；耗时含整条 `route()`（不含进程冷启动）。
同一份样本两次运行耗时波动较大（MinerU 侧是网络 + 服务端模型），只记量级。

| 样本 | 页型 | 引擎 | 耗时量级 | 文本召回 | 表格数 | TEDS | 阅读顺序 NID | 空页/降级 |
|---|---|---|---:|---:|---:|---:|---:|---|
| `pdf_columns` | 多栏 | pdf-inspector | 0.11 s（热 29 ms） | 100% | 0 | — | 1.0（order gold 限定） | 无 |
| `pdf_columns` | 多栏 | mineru | 2.0–2.3 s | 100% | 0 | — | 1.0 | 无 |
| `pdf_table` | 表格 | pdf-inspector | 7 ms（热 3 ms） | 100% | 1 | 1.0 | — | 无 |
| `pdf_table` | 表格 | mineru | 1.1–1.6 s | 100% | 1 | 1.0 | — | 无 |
| `pdf_cross_page_table` | 跨页表 | pdf-inspector | 10 ms | 100% | 1 | — | — | 无 |
| `pdf_cross_page_table` | 跨页表 | mineru | 1.7–2.0 s | 100% | 3 | — | — | 无 |
| `pdf_blank_page` | 文本 + 空白页 | pdf-inspector（默认） | 0.34–0.42 s | 100% | 0 | — | — | 页 1 空白 → `page_escalated`（走 OCR 档） |
| `pdf_blank_page` | 文本 + 空白页 | mineru | 1.2–1.5 s | 100% | 0 | — | — | `mineru_page_empty` 警告，不标 degraded |

乱码率：两份引擎在所有样本上的 `U+FFFD`/`□` 计数均为 0（自造语料是 ASCII 印刷体，
对乱码率区分度有限，此项不算有效结论）。

读法：

- 干净文本页与表格页上，`pdf-inspector` 的召回/TEDS/阅读顺序与 MinerU 持平，耗时要低
  2–3 个数量级（毫秒 vs 秒级）。这支持预路由的 `signal:text` 规则把 fast 文本层排前。
- `pdf_cross_page_table` 上 MinerU 给出 3 张表（`pdf-inspector` 1 张），其中页 0 的两张
  内容重复；`MINERU_GOLD` 当前断言 `expect_tables: 0`、`text_contains: ["000 ROW-", "039 ROW-"]`——
  MinerU 把单元格放进表格 HTML 后 `"000 ROW-"` 不再是连续文本，**该 gold 与 3.4.2 输出
  已不符**（实测带 hint 时失败：缺 `000 ROW-` / `039 ROW-`、表数 3 ≠ 0）。本轮中继退出
  后未复测，gold 重钉留待下次有活实例时做（见 §四）。
- `pdf_blank_page` 上两个引擎都只填第 0 页，空白页 1 走原有升档/告警路径；`classify`
  对该页的漏报由这条兜底接住。

---

## 三、标定决定

1. **`DEFAULT_RULES` 不改，版本保持 `2026-12-25.1`。**
   - 真实探针只产 `text` / `ocr` 两类标签；`text` 规则在 MinerU 可用时把
     `pdf-inspector` 排到 `mineru` 之前（中继可用期间实测默认路由在 4 份样本上都写出
     计划、每页由 `pdf-inspector` 承接，`first_candidate_misses=0`），与 §二 的质量/耗时
     对齐一致。
   - `ocr` 规则在扫描件上把声明 `ocr` 的 `mineru` 排前（32 页里 10 页全命中 OCR 信号）。
   - `table` / `layout` / `blank` 规则需要更强探针（extract 级信号）；在探针升级前
     改了也不生效，反而会误导策略表版本归因。探针升级涉及「是否复用主路径抽取结果
     缓存」，超出 P4 范围。
2. **`PUMICE_PDF_ENGINES` 默认序不改（`mineru` 仍在首位）。**
   - MinerU 可用时，干净文本页已由预路由选 `pdf-inspector`，默认序不再决定文本页的
     实际引擎；保留 MinerU 在首位维持 ADR-005 的「同档首选」语义与 OCR 页偏好。
   - MinerU 未配置时准入直接拒掉它，可用候选顺序从 `pdf-inspector` 开始，
     预路由无重排余地、不写计划（实测决策汇总 `planned_pages=0`），行为与 P3 前一致。
   - `tests/test_plugin_pluggability.py::test_pdf_default_tier_puts_mineru_first` 与
     README/ADR-005 的默认序描述不变。
3. **基准报告新增 `engine__decision` 汇总（`bench/runner.py`、`bench/mineru_bench.py`）。**
   - `SampleMetrics` 增 `decision`（策略版本/来源/逐页标签与候选）与 `engine_pages`
     （逐页实际引擎），`BenchReport.to_json()` / `MinerUBenchReport.to_json()` 增
     `decision_summary`：`planned_pages`、`first_candidate_misses`、
     `by_label_engine`（键 `"<labels>-><engine>"`，排序后输出）。
   - 无计划或 `plugin_hint` 旁路时 `decision` 为空，不伪造。
   - `mineru_bench._evaluate` 用 `plugin_hint="mineru"` 锁定引擎：该套 gold 衡量
     MinerU 自身输出；默认路由选谁由 `runner.py` 的 `decision_summary` 衡量。

---

## 四、未决与后续

- **MinerU 路径 gold 重钉**：`pdf_cross_page_table` 在 3.4.2 下输出 3 张表，与
  `MINERU_GOLD` 的 `expect_tables: 0` / 连续文本断言不符；需要活实例重跑并更新 gold。
- **探针升级（table/layout/blank 规则启用前提）**：要么 `pdf_inspector` 暴露轻量
  结构分类入口，要么在 `router` 内复用主路径抽取结果做缓存（ADR-017「需要后续处理」），
  本轮无数据支持直接改默认探针。
- **客户实例真实版本**：本轮实测的是本机中继后的 3.4.2；`mineru.py` 4.x 分支仍未经
  真实 4.x 实例跑过（见 `docs/research/23-mineru-4x-contract-verified.md`）。
