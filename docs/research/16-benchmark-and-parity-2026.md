# 16 · 开源基准与 file-parser-api 能力对标审计（2026-12-24）

用途：回答「如何**可证伪地**证明 Pumice 全面超越 file-parser-api」的两件事——
① 有哪些可用的开源基准、许可与样本可再分发性、指标实现源码路径与是否依赖 LLM judge；
② 把 `docs/baseline-file-parser-api.md` 第 2 / 4 节与关键能力项逐条对回 Pumice 现状，给出四类归类与证据。

**取证方式**：① 的元数据为**本次当日**（2026-12-24）用 `gh api` 直查 GitHub REST 的结果，
并对每个基准读了 README / LICENSE / 指标源码文件原文；② 的证据全部是本次逐文件读的源码、
测试与**实际运行输出**（`PYTHONPATH=src python3 -m pumice.bench.cli run`、`pytest`、直接调
`detect_format` 与 `route`）。**`huggingface.co` 与 `export.arxiv.org` 在本机不可达**
（curl exit 56），因此 HF 数据集卡条款只能用仓库内的第三方许可记录转引，凡此类均标注
「转引」；arXiv 编号沿用仓内既有记录（05-frontier.md）而未当日复核。
证据分级：`[已核验·源码]` / `[已核验·GitHub 2026-12-24]` / `[转引]` / `[推断]`。

---

## 一、开源基准总表

`stars` / `pushed_at` / `license` 三列均为 `[已核验·GitHub 2026-12-24]`。

| 基准 | 仓库 | stars | 最近 push / 版本 | 代码许可 | 数据/样本许可 | 样本可再分发 | 指标 | 能否进 Pumice 门禁 |
|---|---|---:|---|---|---|---|---|---|
| **OmniDocBench** | `opendatalab/OmniDocBench` | **2231** | 2026-12-17；**0 个 GitHub Release**，分支 `v1_0`/`v1_5`/`main`；README 记 v1.7（2026-04-30），正文 1651 页 | **Apache-2.0** | 数据集「research purposes only and **not for commercial use**」（README「Copyright Statement」原文） | **否** | 文本/表格/公式/阅读顺序归一化编辑距离 + **TEDS** + **CDM**；Overall = ((1−TextED)×100 + TableTEDS + FormulaCDM)/3 | **不进 CI**。只作离线对照；算法可自实现，源码**不可抄**（见 1.1） |
| **olmOCR-Bench** | `allenai/olmocr`（仓内 `olmocr/bench/`） | **19881** | 2026-03-25；最新 release v0.4.27（2026-03-12） | **Apache-2.0** | 基准数据 **ODC-BY 1.0**（`[转引]` omni_parse_bench `licenses/olmocr-bench-LICENSE.txt`）；上游注明「research and educational use per Ai2 Responsible Use Guidelines」 | **否**（署名+用途双重约束） | 分域 pass/fail 单元测试（8 域），**不用编辑距离**，总分 = 各 JSONL 文件通过比例的平均；含 bootstrap CI | 否；可作英文 born-digital 离线对照 |
| **OmniParseBench (OPB)** | `datalab-to/omni_parse_bench` | **235** | 2026-12-24；scorer 1.13.2，数据集 v1.1 | **Apache-2.0** | **测试 CC-BY-4.0**（Datalab 标注）＋逐来源页面许可（`licenses/README.md`，CC0/CC-BY/CC-BY-SA/OGL/public-domain/per-owner） | **部分**（逐来源，含非商用与 per-owner 页） | 57,697 条 pass/fail 单元测试 / 4,532 页 / 29 suites；headline = text/tables/layout 三族均值 | 否；**测试类型学最值得抄**（见 1.3） |
| **ParseBench / ParseBench 2** | `run-llama/ParseBench` | **671** | 2026-12-23 | **Apache-2.0** | v1 数据集在 HF `llamaindex/ParseBench`（许可未单独标注，按不可再分发处理 `[转引]` 见 omni_parse_bench `licenses/parsebench-LICENSE.txt` 记 Apache-2.0） | 未核 | v1: 2,078 页/1,211 文档，五维（表格 GTRM=GriTS+TableRecordMatch、图表、内容忠实、语义格式、视觉定位）；**ParseBench 2: 4,317 用例六维 + 严重度加权** | 否。**严重度加权口径可借**（④ 设计依据） |
| **PureDocBench** | `zhihengli-casia/PureDocBench` | **57** | 2026-12-17；GT 2026-11-28 | **MIT** | **CC-BY 4.0（`LICENSE_DATA`，可商用可再分发）** | **是**（须署名） | 1,475 页 / 10 域 / 66 子类；三条轨道 clean/digital/real；Overall 同 ODB 公式，阅读顺序单列 | 否（体量/授权虽可，但入仓成本高）；**是唯一明确可再分发的公开基准** |
| **opendataloader-bench** | `opendataloader-project/opendataloader-bench` | **110** | 2026-12-23 | **Apache-2.0** | 200 份 PDF + 200 份金标 markdown 在仓内（Git LFS）；来源仅记「DP-Bench, HuggingFace, MIT」（`THIRD_PARTY_NOTICES.md`） | 未核（逐文档溯源缺失） | **NID / NID-S**（阅读顺序）、**TEDS / TEDS-S**、**MHS / MHS-S**（Markdown 层级相似度）＋ table_detection F1；带 `thresholds.json` 与 `regression_tolerance: 0.02` | 否；**指标实现（源码级）与阈值回归形态可直接照搬** |
| **MORE** | `zimoqingfeng/MORE` | **8** | 2026-07-08 | **Apache-2.0** | HF `zimoqingfeng/MORE` | 未核 | 149 语言 / 1,288 图；文本 8,221、公式 82、表 94、代码 73、目录 104、阅读顺序 1,072 样本 | 观察；**多语种 CJK 指标口径参考** |
| **DocLayNet** | `DS4SD/DocLayNet` | **476** | 2023-02-01（停滞） | 仓库无 SPDX（**NOASSERTION**） | **CDLA-Permissive-1.0**（标注）；图像版权归各来源方 | 否（仅标注层可） | 版面检测 mAP（11 类，80,863 页） | 否（只测版面，不测端到端解析） |
| **PubLayNet** | `ibm-aur-nlp/PubLayNet` | **1066** | 2025-07-09 | **NOASSERTION** | 标注 **CDLA-Permissive-1.0**；图像受 PMC OA Subset Terms 约束 | 否 | 版面 mAP | 否。学术域，跨域掉 30+ 点（05 §3.1），只配冒烟 |
| **PubTabNet** | `ibm-aur-nlp/PubTabNet` | **487** | 2025-07-08 | **NOASSERTION** | 标注 CDLA-Permissive-1.0；图像 PMC 条款 | 否 | 表格 TEDS（**TEDS 原始出处**，arXiv:1911.10683） | 否；**TEDS 算法定义来源** |
| **TableBank** | `doc-analysis/TableBank` | **1085** | 2024-08-12 | **Apache-2.0** | 未核 | 未核 | 检测/识别准确率 | 否（弱监督、偏规整） |
| **PubTables-1M** | `microsoft/table-transformer` | **2948** | **已归档**（pushed 2024-06-24，`archived: true`） | **MIT** | 数据许可未核 | 未核 | **GriTS**（Top/Con/Loc）、Acc_Con、canonicalization 方法论 | 否；方法论可借（04 §5.2 已采纳） |
| **dm-Ling** / 其它 2026 新增 | `Topdu/DocPTBench`(19★,Apache-2.0)、`SoMarkAI/DocParsingBench`(19★,Apache-2.0)、`2077AI/DrDocBench`(10★,MIT)、`VirtualLUOUCAS/Wild_OmniDocBench`(9★)、`Travor278/DocFailBench`(5★)、`openbenchmarks-labs/OB-LegalQA-Document-Parsing`(4★,MIT) | 个位数到 19 | 2026-03~2026-12 | 多为宽松 | 未核 | 未核 | 各异 | 观察。**`reductoai/parsejudge`(10★, Apache-2.0) 明确用 blind LLM judge → 排除** |
| **MinerU 评测脚本/数据** | `opendatalab/MinerU` | **85640** | 2026-12-24；最新 release **4.4.6**（2026-12-13） | **NOASSERTION**（Apache-2.0 + 附加条款；权重 AGPL-3.0，见 licenses.md） | 不可再分发 | **否** | **仓内无精度评测**：只有 `scripts/benchmark_{async_analysis,formula_onnx,onnx_selection,pdf_memory}.py` 与 `docs/archive/performance/benchmarks/*.json`（吞吐/内存），ODB 分数是**提交到别家榜单** | 否 |
| **docling-eval** | `docling-project/docling-eval` | **82** | 2026-07-16；v1.4.2 | **MIT** | 依赖外部数据集（DP-Bench/OmniDocBench/DocLayNet/FinTabNet/PubTabNet/Pub1M） | 依各自上游 | 表格 TEDS(apted)、阅读顺序 **ARD**（`docling_ibm_models.reading_order`）、版面 mAP(torchmetrics)、文本 edit_distance/BLEU/METEOR(nltk) | 否（依赖 torch + IBM 模型）；**ARD 口径可借** |
| **marker benchmark** | `datalab-to/marker`（仓内 `benchmarks/`） | **41333** | 2026-12-23；v2.2.1（2026-12-07） | **Apache-2.0**（权重 OpenRAIL-M） | 无自带语料 | — | **自己不出指标**：harness 跑 OPB 与 olmOCR-bench 并汇总（`benchmarks/inference.py`、`summarize.py`） | 否。厂商自测，不采信为承诺值 |
| **FinTabNet** | 无官方独立仓库（`IBM/FinTabNet` 404；由 docling-eval 消费） | — | — | — | 未核 | 否 | 表格结构 TEDS | 否；口径参考 |
| **DocBench**（arXiv:2407.10701） | 无仓库 | — | — | — | 未核 | 否 | 端到端问答（229 文档/1,102 问） | 否（属问答层） |

### 1.1 指标定义与实现源码路径（本次读到的原文）

| 指标 | 源码路径 | 实现事实 | 许可风险 |
|---|---|---|---|
| **TEDS** | `OmniDocBench:src/metrics/table_metric.py`（`TEDS.load_html_tree` / `evaluate`，用 `apted.APTED` + `lxml.html`）；`opendataloader-bench:src/evaluator_table.py`（同源，头注写明源自 PubTabNet/Apache-2.0）；`docling-eval:docling_eval/evaluators/table/teds.py`（`TEDScorer`） | 树编辑距离相似度；`structure_only` 变体忽略单元格文本 | **`OmniDocBench` 的 table_metric.py 头为 Apache-2.0（IBM 版权头），但该文件自身 `:12 import Levenshtein`（GPL-2.0-or-later）与 `:14 from apted import APTED`**——与 `cal_metric.py` 同属**不可抄** |
| **TextED** | `OmniDocBench:src/metrics/cal_metric.py:359 @METRIC_REGISTRY.register("Edit_dist")` | `Levenshtein.distance(pred, gt) / max(len(pred), len(gt))`，按页聚合 | 🔴 **`Levenshtein`/`python-Levenshtein` 是 GPL-2.0-or-later `[已核验·GitHub 2026-12-24: rapidfuzz/Levenshtein LICENSE]`** → **不可抄 ODB 的度量源码** |
| **BLEU / METEOR** | 同上 `call_BLEU` / `call_METEOR`，走 `evaluate.load(...)` | 依赖 HF `evaluate` + nltk | 工具许可宽松；数据仍不可商用 |
| **阅读顺序（ODB）** | `OmniDocBench:src/dataset/end2end_dataset.py:240 get_order_paired` | `Levenshtein.distance(gt, pred) / max(len)`，序列是**匹配到的 GT 块序号按预测顺序重排**；配置在 `configs/end2end.yaml` 的 `reading_order.metric: [Edit_dist]` | 同上 GPL 依赖 |
| **CDM（公式）** | `OmniDocBench:src/metrics/cdm_metric.py` + `src/metrics/cdm/modules/*`（katex/mediapipe/ransac） | 渲染后视觉比对，需 TeX/node 环境 | 重依赖，不适合进 CI |
| **NID / NID-S（阅读顺序）** | `opendataloader-bench:src/evaluator_reading_order.py`（单函数 `evaluate_reading_order(gt, pred)` 在 `:22-24`，返回 `(nid_score, nid_s_score)`） | 两个值同一函数里相邻两行算完：`:37 nid_score = fuzz.ratio(gt_normalized, pred_normalized) / 100.0`（全文）；`:38 nid_s_score = fuzz.ratio(gt_stripped_normalized, pred_stripped_normalized) / 100.0`（`-S`，去 `<table>` 靠 `:17-19 _strip_tables` + `:25-35` 预先算好 stripped 串）。`rapidfuzz.fuzz.ratio` 文档自述为 **normalized Indel similarity**，与 README §3.1 的 `1 − distance/(len(gt)+len(pred))` 实测逐值相等（本机 rapidfuzz 3.14.3 对 500 对随机串逐对对比 0 偏差）。 | 依赖 **rapidfuzz（MIT）** `[已核验·GitHub 2026-12-24；上述行号 2026-12-24 重取原文确认]` |
| **TEDS-S** | `opendataloader-bench:src/evaluator_table.py` | 结构专用变体 | 依赖 apted（MIT） |
| **MHS / MHS-S（Markdown Hierarchical Similarity）** | `opendataloader-bench:src/evaluator_heading_level.py`（`evaluate_heading_level`） | 把 Markdown 解析成 heading/content 树，APTED 求编辑距离，`1 − edit/max_nodes`；`-S` 忽略文本 | 依赖 **apted（MIT）** `[已核验·GitHub 2026-12-24]` |
| **opendataloader-bench 门槛** | 仓根 `thresholds.json` | `nid:0.90, teds:0.49, mhs:0.74, table_detection_f1:0.55, elapsed_per_doc:3.0, regression_tolerance:0.02` | **形态可直接照搬**（回归容差 2%） |
| **ARD（阅读顺序）** | `docling-eval:docling_eval/evaluators/readingorder_evaluator.py:247 _compute_ard` | Normalized / Weighted Average Relative Distance | 需 IBM 模型前向 |
| **GriTS Top/Con** | `ParseBench:src/parse_bench/evaluation/metrics/parse/grits_metric.py`（+ `_vendor_grits_reference.py`） | 2D Most-Similar Substructures + span IoU | Apache-2.0 |
| **OPB 规则型单元测试** | `omni_parse_bench/scorers/unit_tests/{compare,headings,repeat,layout,figure,format_marks,no_invented,...}.py`；规则文档 `docs/scoring/*.md` | 每条测试「一个可机器判定的断言」；`order.md` 给出 16 个正反例 | 规则文本 Apache-2.0 |

**从上述源码读出的三条硬事实**：
1. **OmniDocBench 的度量代码依赖 GPL 的 `Levenshtein`**，而它又自标注「数据集不可商用」。
   → Pumice 若做同类指标，只能按**定义自写**（`rapidfuzz` MIT 已允许、或纯 Python Levenshtein），
   不得复制其文件，也**无需**它的 NOTICE（未抄代码即不构成衍生）。
2. **MHS / NID / TEDS-S 的实现都在 `opendataloader-bench`（Apache-2.0，110★）**，
   运行时依赖已核：`apted>=1.0.3`、`rapidfuzz>=3.14.3`、`beautifulsoup4>=4.14.3`、`lxml>=6.1.0`
   均为 MIT/BSD 系（`pyproject.toml` 原文）；注意它还有 `easyocr` / `matplotlib` / `pdf2image` / `py-cpuinfo` 四个重依赖
   （仅跑 OCR/出图时才需要，许可仍宽松）——是本次找到的**最贴合 Pumice 现状的指标集**（它评的正是 Markdown 产物）。
   与 13 号否决 `opendataloader-pdf` 的理由（`python-certifi` MPL-2.0）**不相干**：那是另一个仓。
3. OPB 把「**每类错误一条测试**」而非「一个总分」作为一等公民——这直接对得上 Pumice
   现基准「只有一个 text_recall」的短板。

### 1.2 是否依赖 LLM judge（逐仓核对）

- **解析类子项全是确定性指标**：OmniDocBench（编辑距离/TEDS/CDM）、olmOCR-Bench
  （`olmocr/bench/tests.py`：`TextPresenceTest` / `TextOrderTest` / `TableTest` 用 `fuzzysearch.find_near_matches`
  + `rapidfuzz`；`MathTest` 用 `katex/render.py` 的 Playwright+KaTeX 渲染比对）、opendataloader-bench
  （APTED/rapidfuzz）、docling-eval（apted/nltk/torchmetrics）、OPB（`omni_parse_bench/scorers/`）——
  **打分阶段无 LLM**。`[已核验·源码]`
- **注释里明确写了「no model sits in the scorer」**（OPB README）。但 OPB 披露：
  **49% 文本测试的答案由模型生成或复核**（`model_panel`/`model_review`，Gemini/Claude），
  这影响的是**金标来源**不是判分。olmOCR-Bench 同样披露用例构造用过 GPT-4o/Gemini/Claude-Sonnet 后经人工复核。
  → 「确定性打分 + 模型辅助标注」是两个不同的可信度维度，引用基准分数时要分开说。
- **ParseBench 是唯一带 LLM-as-judge 的**：`llm_normalization/strategy_judge.py`（Claude Haiku，
  判标签/数值语义等价），但 `llm_normalization/config.py` 明确**默认 OFF**
  （`NormalizationMode.OFF`，仅当 `LLAMACLOUD_BENCH_LLM_NORMALIZATION=judge` 才开）。
  → 用 ParseBench 必须锁「关 judge」跑法才能进 CI 口径。
- **明确排除**：`reductoai/parsejudge`（README 自述 blind LLM judge）。

### 1.3 样本可再分发判定规则（决定「哪些能进 CI」）

1. **数据集条款非商用（OmniDocBench）** → 一律不入仓、不进 CI 镜像，只能外部离线跑。
2. **仅标注层宽松、图像受第三方条款约束（DocLayNet / PubLayNet / PubTabNet）** → 视为不可再分发。
3. **逐来源混合（OPB、ParseBench-2）** → 未逐页审许不许入仓。
4. **唯一明确「可商用可再分发」的是 PureDocBench（`LICENSE_DATA` = CC BY 4.0）**，
   但 1,475 页体量与入仓成本不适合 CI，只适合一次性离线分数。
5. **进 CI 的路径只有自造语料**（`src/pumice/bench/corpus.py` 现场生成）——当前
   `pumice-bench run --gate` 正是这条，且它天然满足「顺序/坐标 gold 无需人工标注」
   （生成器知道每个字符的 (x, y)）。
6. 若要引公开样本：前置动作是**逐份记录 SPDX + 来源 URL** 并进 `config/license-whitelist.json`（ADR-009）。

---

## 二、Pumice 当前基准的不足与升级方案

### 2.1 现状（本次实跑 + 源码）

| 事实 | 证据 |
|---|---|
| 语料 **11 份**（文档仍写「10 份」） | `src/pumice/bench/corpus.py:28 SAMPLES`；`build_all()` 实跑输出 11 个名字（含 `markdown_structure`）；`docs/plans/capability-upgrade-tasks.md` 记 10 份 |
| 门槛只有 `min_text_recall`，`per_format` 只列 pdf/docx/pptx/xlsx（**markdown 无门槛**） | `bench/thresholds.json` |
| 判定只读 `fmt.text_recall` 与 `fmt.failures`；**`table_recall` 只算不判** | `src/pumice/bench/runner.py:check` |
| gold 断言只有 5 类且都是**子串包含**：`text_contains` / `table_contains` / `extra_contains` / `warnings_contain` / `expect_tables` | `runner.py:evaluate_sample`；实跑打印出全部 11 份的 gold 键集合 |
| **多栏样本的阅读顺序实际是错的，但门禁放过**：实跑 `pdf_columns` 输出块文本为 `LEFT-0 RIGHT-0 LEFT-1 RIGHT-1 … LEFT-5 RIGHT-5`（逐行交错），gold 只断言 12 个锚点都出现 | 实跑 `route(build_all()[0])`；`corpus.py:_pdf_samples` |
| 跨页表样本 `expect_tables: 0` —— 名字叫「跨页表」，实际只测「40 行文本都在」 | `corpus.py:_pdf_samples`（`pdf_cross_page_table`） |
| 表格只断言出现 `colspan`/`rowspan` 字样，**不校验 span 集合/网格** | `corpus.py` 的 `docx_merged_table` / `pptx_group_and_table` / `xlsx_merged` gold |
| DOCX 样本**没有脚注、批注、图片**（虽然模块 docstring 声称有） | `corpus.py` 全文 `footnote`/`comment`/`add_picture` 命中数均为 0；`corpus.py:10` 的 docstring 仍写「脚注、批注、图片」 |
| 生成器只注入 5 类 gold 键，**无 `order` / `bbox` / `span` 字段** | 实跑 `sorted(s.gold.keys())` 全表 |
| 无 CJK 指标（有中文样本，但判定仍是子串） | `corpus.py` 中文样本 + `runner.py` 无 CJK 分项 |
| 无 bbox 误差、无逐页路由准确率（`pdf_blank_page` 用 `warnings_contain: ["page_unfilled:1"]` 代理） | `corpus.py`、`runner.py` |
| 代码默认值与阈值文件不一致（0.99 vs 1.0）——阈值文件缺失时静默放宽 | `runner.py:DEFAULT_MIN_TEXT_RECALL = 0.99` |
| 门禁**当前是通过的** | 实跑 `pumice-bench run --gate --thresholds bench/thresholds.json` → 5 格式全 1.0000，exit 0 |
| MinerU 路径基准独立、不进 CI | `src/pumice/bench/mineru_bench.py`；`capability-upgrade-tasks.md` UG-16 |

### 2.2 不足（可直接当整改条目编号）

1. **门槛维度单一**：只有文本召回；表格结构、阅读顺序、坐标、CJK、路由全部缺席。实跑证明
   「11/11 通过」几乎不携带信息量——多栏顺序错、跨页表没测，照样通过。
2. **断言不可证伪**：子串包含无法区分「结构对」与「字都在」。
3. **文档/代码三处漂移**：样本 10 vs 11；docstring 声称的脚注/批注/图片在语料里不存在；
   代码默认 0.99 vs 文件 1.0。
4. **没有对照基线**：基准从不跑 file-parser-api，通过只证明「没回归」，不证明「超越」。
5. **公开基准一次都没跑过**（连离线对照都没有）：任何「精度更高」的说法目前无据。

### 2.3 升级方案

**(a) 分格式指标（在现有 `runner.py` 上扩，不换框架）**

| 格式 | 指标（建议名） | 判定方式 |
|---|---|---|
| PDF | `text_recall`（保留）＋ `order_nid`（阅读顺序）＋ `table_teds_s`（结构）＋ `bbox_iou` ＋ `route_accuracy`（页→引擎映射） | 前 4 项逐样本阈值；路由用字典相等 |
| DOCX | `span_set`（`{(r,c,rowspan,colspan)}` 集合相等）、`heading_seq`（层级序列）、脚注/批注/超链接召回、嵌套表保留 | span 用**集合相等**，不用子串 |
| PPTX | slide 顺序、shape `bbox_iou`、span、notes/隐藏页/图表召回 | 顺序用列表相等 |
| XLSX | span、隐藏 sheet 检出、公式/批注召回、**超限拒绝行为**（NFR-LIM-4/5） | 拒绝必须抛 `too_large` |
| Markdown | 标题层级序列、列表、代码块、表格（补进 `per_format`） | 现有 1 份样本即可判 |

**(b) 表格 HTML 结构指标（自研轻量版，不引新依赖）**

- 用标准库 `html.parser` 把 `TableBlock.html` 解析成 `(row, col, rowspan, colspan, text)` 网格，
  与 gold 网格比，产出两个数：
  - `span_f1`：span 三元组集合的精确率/召回率（合并表回归最敏感，04 §5.2 指出多数引擎错在合并表头）；
  - `teds_struct`：按 **opendataloader-bench `evaluator_table.py` 的定义**自实现
    （节点 = `table/tr/td` + colspan/rowspan 属性，结构编辑距离 / max_nodes）。
- 若要算带文本的 TEDS，也可自实现（`apted` 是 MIT `[已核验·GitHub 2026-12-24: DatabaseGroup/apted]`），
  但**不引入新依赖**更好：先把「单元格节点 + span 属性」的树算出来即可，文本对齐用 gold 子串兜底。
- **不得**复制 OmniDocBench 的 `table_metric.py`/`cal_metric.py`（**两者都引 GPL 的 `Levenshtein`**：`table_metric.py:12`、`cal_metric.py` 的 `Edit_dist`）。

**(c) 阅读顺序指标**

- `pdf_columns` 的 gold 从「12 个锚点都出现」改为**有序序列** `[LEFT-0..5, RIGHT-0..5]`；
  指标用 `order_nid`（`opendataloader-bench` 口径：去空白后 `1 − edit/(len_gt+len_pred)`）。
  按今日实跑输出，这条**当前必失败** —— 正说明它在测一件真事。
- 生成器知道坐标，**顺序 gold 无需人工标注**；这是自造语料相对公开基准的最大优势
  （公开基准的 reading order 是人工标注的，且有合并块歧义，见 ODB `get_order_paired` 的注释）。

**(d) CJK 指标**

- 中文样本改为**字符级 CER**（gold 与解析文本的 Levenshtein / gold 字符数）；
  同时报 `quality.garble_ratio`（`quality.py:107 garble_ratio`，口径 `(cid:` + U+FFFD）。
- 阈值建议 **CER ≤ 0.02**，与 `config.py:garble_ratio_ceiling = 0.02` 同口径；
  `quality.py:46` 的 `PageQuality.grade` 也是 >2% 直接 poor，三处一致。

**(e) gold corpus 构成与许可**

- **保持全部自造**（零再分发风险）。扩充建议（都能用现有依赖现场生成）：
  1. 跨页表 —— 让 `expect_tables` 与「续页」标记真的成立（当前是假的）；
  2. 多栏带标题/页眉页脚 —— 顺带测 `content_origin` 与 `heading_level`；
  3. CJK 段落 + 中英混排（`reportlab` 的 `UnicodeCIDFont('STSong-Light')` 本机可用）；
  4. 宽表 + 复杂合并表头（测 `span` 与 `teds_struct`）；
  5. 旋转页 PDF（bbox 应为 `None` + `pdf_inspector.py:468 bbox_skipped_rotated`）；
  6. DOCX 脚注/批注/图片（补齐 docstring 已经声称但语料缺失的三项）；
  7. PPTX 图片（补齐 baseline §4 事故 6）；
  8. 畸形 seed 复用为质量样本（`bench/malformed.py` 已有 `xlsx_ghost_dimension` 等 15 条）。
- 每份样本的 gold 增加**几何与顺序**字段（`order` / `bbox_gold` / `span_gold`），由生成器直接产出。
- **许可记录**：报告里逐样本打印 `generated_by`（生成器函数名）+ 依赖库版本，让外部审计可复核来源。

---

## 三、file-parser-api 能力对照与缺口审计

归类口径：**A 已继承并加强** / **B 未覆盖** / **C 只部分覆盖** / **D 有意不做（有 ADR 或显式决策）**。

### 3.1 baseline §2「必须继承的资产」

| # | 基线资产 | 归类 | 证据（文件:符号 / 实跑） |
|---|---|---|---|
| 2.1-1 | `ParserContext.warn(msg)` | **A** | `schema.py:137 Diagnostics.warnings`；`plugins/base.py:46 PageResult.warnings`；`router.py:36 route` 汇总 `result.warnings` |
| 2.1-2 | `mark_truncated(reason)` | **C** | 字段在 `schema.py:147-148 Diagnostics.truncated/truncate_reasons`，`worker.py:164` 补 `["unknown"]` 兜底、`worker.py:263` 打点；**全仓无生产者**：`grep truncated=True src/pumice` 只命中 `office_xlsx.py:91`（局部变量），`router.py:202` 构造 `Diagnostics` 时未传 `truncated`；XLSX 截断只发 `warnings.append("xlsx_table_truncated_shape")`（`office_xlsx.py:100`）；`quality.py:185` 的 `violations.append("truncated")` 因此是死路径 |
| 2.1-3 | `time_stage(name)` | **B** | 全仓 grep `time_stage` / `timings` / `stage` 在 `src/pumice` 零命中；`worker.py` 只有整份 `duration`（`observability.py:28 parse_duration_seconds`）；12 §4.3 已建议抄 Docling 的 `ProfilingItem{scope,count,times[]}` |
| 2.1-4 | `to_engine_warnings_dict()` | **A** | 以 `extra` 受控前缀表达：`router.py:250 _merge_extra` 只收 `pumice__`/`engine__`；`router.py:213 extra["engine__pages"]`；`pdf_inspector.py` 的 `engine__pdf_inspector` / `engine__pdf_ocr_reasons`；`office_xlsx.py:247` 的 `engine__xlsx` |
| 2.2-1 | `ensure_file_accessible`（TOCTOU 双层） | **D（设计替代）** | `service/uploads.py:_build` + `service/app.py:_submit`：存储路径由服务端 `settings.work_dir/{tenant}/{task}/` 生成，用户文件名只经 `app.py:694 _safe_name` 展示；**但没有显式 stat+open 二次校验**，由路径生成而非校验保证 NFR-SEC-7 |
| 2.2-2 | `defensive_size_check_only` / `defensive_open_and_size_check` | **A（含残留风险）** | `service/uploads.py:65-67`（`upload.size`）、`:81-83`（`content-length*2` 预判）、`:94-95`（`len(data)`）；`config.py` `max_upload_bytes = 500 MiB`。**残留**：multipart 分支在 `await request.form()` **之后**才判 413，Starlette 已把请求体解析落盘 → NFR-LIM-1 的「流式阶段即拒」未严格实现（`tests/` 中无 413 断言，`grep 413 tests/*.py` 无命中） |
| 2.2-3 | `check_opc_zip_bomb` / `member_bomb_ratio` | **A** | `plugins/common.py:106 open_zip_safely`（成员数 10k / 总字节 500MB / 整体比 100 / **单成员比 400 且解压 ≥10MB**）；`common.py:200 read_zip_member` 按**真实**解压字节卡；注释 `common.py:30` 明写「抄 file-parser-api 的 `member_bomb_ratio`」；测试 `tests/test_zip_budget.py`（6 条：`test_member_with_extreme_ratio_is_rejected` 等） |
| 2.2-4 | `sanitize_url`（URL scheme 白名单） | **D** | `service/uploads.py` 模块 docstring：「URL 引用输入未实现——那会引入 SSRF 面」；`api_models.py:JsonParseRequest` 同；`admission.py` 的 `egress` 闸。**无 URL 输入面即不需要白名单**，但一旦开 URL 输入必须补 |
| 2.2-5 | `_safe_parse_xml` / `_try_lxml` / `_try_etree` | **A** | `common.py:156 parse_xml_bytes`（拒 `<!ENTITY`/`<!DOCTYPE`，`resolve_entities=False, no_network=True, huge_tree=False, recover=False`）+ `:178 _check_depth`（深度 100）+ `:223 precheck_xml_parts` + `:271 _scan_for_entities`；测试 `test_failure_modes.py::test_xxe_entity_is_not_expanded` / `test_billion_laughs_is_rejected` / `test_deeply_nested_xml_is_rejected` |
| 2.2-6 | `resolve_original_file_name` | **A** | `service/app.py:694 _safe_name`（`UNSAFE_NAME` 正则）+ `get_source` 的 `Content-Disposition`；测试 `test_source_endpoint.py::test_source_response_has_safe_headers` |
| 2.3-1 | `register_engine` / `unregister_engine` | **A** | `plugins/registry.py:61 register` + `:100 load_modules` + `CANDIDATES/PLUGINS/REJECTED`；泛化到 **19 个 `FormatSpec`**（实跑 `len(FORMATS)==19`）；加许可/外呼准入（`admission.py:121 admit_plugin`，测试 `test_admission.py` 14 条） |
| 2.3-2 | `select_engine`（启用→熔断→能力→优先级） | **A** | `router.py:36 route` 的档位×插件循环（`PLUGINS`/`available`/`plugin_name in skip`/`current_format not in plugin.formats`）+ `circuit.py:43 skip_list`；**只有一条选择路径**（修掉 baseline §3.3 双路径） |
| 2.3-3 | `parse_with_fallback`（降级链） | **A** | `router.py:36`（档位循环 + `escalate`/`fallback_blocks` + `exc.code == "encrypted"` 立刻终止 `router.py:136`）；从「按文件」升级为**按页**（ADR-005）；测试 `test_router.py::test_pages_escalate_independently` / `test_escalated_page_blocks_same_tier_and_falls_back` |
| 2.3-4 | `_filter_circuit_breaker` | **A** | `circuit.py:29 CircuitBreaker`（3 连败 / 30s 半开）、`worker.py:172 _feed_breaker`（维度 = 引擎×格式）；测试 `test_circuit.py` 7 条，含 `test_circuit_is_per_engine_and_format`、`test_unavailable_outcome_never_opens_circuit` |
| 2.4-1 | `content_origin`（基线 30 值） | **C（有硬缺口）** | `schema.py:41 ContentOrigin` = **8 值**；**只有 3 个插件写它**（`pdf_blocks.py:91`、`markdown.py`、`pdf_inspector.py:265`）。**实跑验证**：DOCX 的 `Heading 1` 段落产出 `TextBlock(content_origin="body", heading_level=None)`，标题信息只在 `extra.pumice__blocks.meta` 里（`office_docx.py:347-352` 写 meta，`:309 add_text` 未传 `content_origin`/`heading_level`）→ **消费方按 `content_origin` 或 `heading_level` 过滤会漏掉 DOCX 全部标题**；脚注/批注/页眉页脚同理标 `body`（`office_docx.py:364-395` 只写 meta）；PPTX notes/comments 标 `body`（`office_pptx.py:309 add_text` 未传） |
| 2.4-2 | `source_quality` | **C/D** | 无该字段。替代物是 `quality.py:37 PageQuality`（`grade` 四档）+ `worker.py:380 _attach_page_quality` → `extra.pumice__page_quality`。**语义不同**：结构健康度 ≠ 来源质量分级（high/medium/low/synthetic/unknown）；12 §5.2 的用词纪律要求不得混称 |
| 2.4-3 | 归一化坐标 | **C** | `schema.py:53 BBox`（0..1 左上）+ `common.py:46 clamp_bbox`；生产者仅 3 处：`pdf_inspector.py:94 _item_bbox`、`office_pptx.py:321/392`、`mineru.py:408/422`；**DOCX/XLSX 仅 `renderLocate=true` 时才有**（`common.py:293 apply_render_locations` 默认关闭，测试 `test_render_locate.py::test_render_locate_is_off_by_default`）；`pdf.py`/`ocr.py`(tesseract)/`rapidocr.py`/`txt.py`/`markdown.py`/`mhtml.py` 的 `TextBlock` 均无 bbox（grep `bbox` 无命中） |
| 2.4-4 | 跨段锚点 / 句级定位偏移 | **C（schema）+ D（端点）** | `schema.py:69-78 TextBlock.char_start/char_end/char_basis("utf16")`；生产于 `pdf_blocks.py:86-91`、`office_docx.py:316-318`、`markdown.py:149/173/191/210`、`txt.py:34`、`ocr.py:102`、`rapidocr.py:202`、`mhtml.py:95`、`pdf.py:31`（按 UTF-16，`common.py:37 utf16_len`）。**缺 `char_basis_length` / `char_basis_sha256`**：`ADR-003:92` 与 `ADR-011:131` 都称它们已列入 schema，但 `schema.py` 只有前三个 → **文档与实现矛盾**。端点不做有 `ADR-011 §五` 裁决 |
| 2.4-5 | 阅读顺序字段 | **D（以列表序表达）** | `schema.py:ParsedFile.content` 是有序块列表；**无 `reading_order` 字段**（grep 无命中）。基准若要做顺序指标，必须从列表序或 `(page_number, bbox)` 反推——本轮实测 `pdf_columns` 的列表序是错的，正需要这一项来暴露 |
| 2.5-1 | MIME + 扩展名分派 | **A** | `formats.py:267 detect_format`（扩展名为线索、内容为准）；测试 `test_formats.py::test_content_wins_over_extension` / `test_unknown_extension_falls_back_to_content` / `test_zip_container_of_another_kind_is_not_that_format` |
| 2.5-2 | macroEnabled OOXML（.docm/.xlsm/.pptm/.ppsm） | **C** | **实跑**：`detect_format('a.docm', …)` → `docx`、`a.xlsm` → `xlsx`、`a.pptm` → `pptx`；`format_for_extension('.docm')` → **`None`**（`FORMATS` 未声明宏启用扩展名/MIME）。能解（靠 `formats.py:69 _container_kind` 认容器），但**未声明、无独立 id、不识别 VBA 部件** |
| 2.5-3 | `.docx` ZIP magic 兜底 | **A** | `formats.py:287 _detect_by_content` + `:69 _container_kind`（OOXML/ODF/EPUB 统一）；测试 `test_unknown_extension_falls_back_to_content` |
| 2.5-4 | OLE2 头识别（.doc/.xls/.ppt） | **C（有误判）** | **实跑**：OLE2 头 + `.xls` → **`doc`**、`.ppt` → **`doc`**、`.doc` → `doc`。`FORMATS` 无 `xls`/`ppt` 格式 id（`len(FORMATS)==19`，实跑列出全表）；`tests/test_formats.py:CELLS` 也无 xls/ppt 单元。分类错误但通常能经 soffice 转出内容 |
| 2.5-5 | 加密文档入口拒收 | **C** | PDF 强：`pdf_inspector.py:376 _detect_encrypted`（尾部 4KB 找 `/Encrypt`）→ `:393` 抛 `encrypted`；`pdf.py:43 reader.is_encrypted`。**OOXML/OLE2 无探测**：**实跑**加密 OOXML（含 `EncryptionInfo`/`EncryptedPackage`）→ `detect_format` 返回 **`None`** → `uploads.py:_build` 抛 **415 `unsupported`**，不是 `encrypted`；加密 OLE2 会走到 soffice 再落 `corrupt`。与 NFR-AVL-8 `encrypted` 分类不符 |

### 3.2 baseline §4「生产事故清单」逐条回归

| # | 事故 | 归类 | 证据 / 现状 |
|---|---|---|---|
| 1 | XLSX 幽灵宽 Cell 洪泛 | **A** | `office_xlsx.py:78`（`projected > MAX_ACTUAL_CELLS` → `too_large`）、`:84` `row_budget = MAX_HTML_CELLS // max_cols` 边读边限行、`:95` 读中再卡；`office_xlsx_xml.py:115`（`rows*cols > MAX_DECLARED_CELLS=10M`）；**不用 openpyxl 全量 load**（`calamine` 快路径）；测试 `test_failure_modes.py::test_ghost_wide_xlsx_is_rejected`、`test_structured_parse.py::test_xlsx_declared_dimension_limit_rejects_ghost_range` |
| 2 | iterparse events 类型错误 | **D（不存在）** | `grep iterparse src/pumice` 无命中；OOXML 走 lxml `fromstring` + 显式遍历（`common.py:156 parse_xml_bytes`） |
| 3 | 采集器漏传 max_col | **A（等价替代）** | 无 `max_col` 参数面；列宽由 `sheet.start/end` 推导（`office_xlsx.py:64 _sheet_rows` 的 `end_col`） |
| 4 | dimension ref 按范围解析 | **A** | `office_xlsx_xml.py:_RANGE` / `_range_size` 同时支持单值 `A1` 与范围 `A1:XFD1048576`（测试见事故 1 的两条） |
| 5 | `.so` 遮蔽 `.py` | **B** | `.github/workflows/ci.yml` 的 `lint-test` 只有 ruff / pytest / `pumice-contract check` / `pumice-bench run --gate`，**无 import 来源校验**；`06-failure-modes.md:322` 已列为建议项（镜像内跑 import 指纹） |
| 6 | PPTX image_index wiring | **C** | `office_pptx.py:387` 产 `ImageBlock(image_id=_image_id(blob))`、`:43 _image_id` 用 `sha256`；**但语料/基准无 PPTX 图片样本**（`corpus.py` `add_picture` 命中 0），测试只有 DOCX 图片（`test_structured_parse.py:131-133` 断言 `len(images)==1`）→ 缺「PPTX 端到端断言图片数」 |
| 7 | `strip_local_paths` 未生效 | **A** | `common.py:41 image_id` 只给 `sha256:`+16 位十六进制，**结构性无本地路径**（docstring 写明 NFR-SEC-8）；`test_structured_parse.py:134` 断言 `str(tmp_path) not in result.model_dump_json()` |
| 8 | PPTX `shape_type` 判断错误 | **C** | `office_pptx.py:124`（`_flatten_shapes`）用 `int(shape_type) == 6` 判 GROUP；`:336` 取 `type_value`、`:382` 用 `type_value == 13` 判 PICTURE、`:421` 记录 `shape_type`；**未知类型无 warning**（基线的「枚举白名单 + 未知告警」只做了一半） |
| 9 | Excel MinerU 只读 cwd | **A** | `kernel/runner.py:140-142` 显式设 `TMPDIR/TMP/TEMP` 指向任务目录、`:171` `cwd` 落任务目录；`plugins/soffice.py` 显式 `-env:UserInstallation` + `--outdir`；测试 `test_isolation.py::test_task_workdir_is_created_and_removed` |
| 10 | 测试断言与行为漂移 | **A** | `pumice-contract check` 进 CI（`ci.yml:63`）；`tests/test_schema.py::test_schema_version_is_pinned_to_the_declared_history`；`test_bench.py::test_every_sample_passes_its_gold_expectations`；`test_formats.py` 逐格矩阵。**本轮实跑** `pytest tests/test_bench.py tests/test_formats.py tests/test_schema.py` → 62 passed |

### 3.3 关键能力项对照（基线实测源码路径已核）

基线侧事实来自 `/Users/zhangpeng/workspace/zhiman/file-parser-api`（`app/api/*.py`、`app/parser/parser_factory.py`、`app/models/parsed_file.py`）。

| 能力项 | 基线（源码事实） | Pumice（源码事实） | 归类 | 证据 |
|---|---|---|---|---|
| 格式覆盖 | 8 个 parser 类：Pdf/Docx/Pptx/Ppt(x→pptx)/Doc/Excel/Csv/Txt/Mhtml（`parser_factory.py:474-671` 的 MIME 分派；`baseline` 文档说 9 类，含通用文本） | 19 个 `FormatSpec`：pdf/docx/pptx/xlsx/doc/rtf/odt/ods/odp/epub/mhtml/txt(+csv)/markdown/png/jpg/gif/bmp/tiff/webp | **C（有缺）** | `formats.py:108 FORMATS`。**缺 `.xls`/`.ppt` 独立 id（实跑误判成 `doc`）**、**缺 `.html`（实跑 `None`）**；基线 TxtParser 明收 `text/html`/`application/json`/`x-ndjson`/`text/yaml` |
| 宏启用 OOXML | 显式 `_EXTENSION_TO_MIME` 含 `.docm/.xlsm/.pptm/.ppsm`（`parser_factory.py:141-146`）并据此做加密嗅探与 trace 的 `macro_enabled` 标记 | 未声明（实跑 `.docm`→`docx` 等），`format_for_extension('.docm')` → `None` | **C** | 同上 2.5-2 |
| OLE2 头 | 三格式分别识别（`_EXTENSION_TO_MIME` 含 `.doc/.xls/.ppt`） | 只有 `doc` 认 OLE2；实跑 `.xls`/`.ppt` → `doc` | **C** | 同上 2.5-4 |
| 加密文档入口拒收 | 四轮嗅探（MIME / path / 7 类 broad / 终极内容），`UnsupportedEncryptedError`（`parser_factory.py:374-450`） | PDF 探测强；OOXML 实跑 → `unsupported`(415)；OLE2 → `corrupt` | **C** | 同上 2.5-5 |
| `/locate-sentence` | 四失败语义（`sentence_not_found` 404 / `sentence_ambiguous` 409 / `no_text_layer` 422 / `scan_truncated` 422，`api/locate_sentence.py:81-84`）+ UTF-16 半开 + `char_offset_unit` 声明 + `pages_scanned` | 端点不做；schema 只留 `char_start/char_end/char_basis` | **D（端点）+ C（凭据字段）** | `ADR-011 §五`（`:123`）；`schema.py:69-78`。**注意**：ADR-011 验收 11 要求「断言 `/v1/locate-sentence` 返回 404」，本轮 `grep locate tests/` **未找到该断言** → 该验收条未落地 |
| `/preview-pdf` | **源码事实**：返回 `application/pdf`（`api/preview_pdf.py:259-262`），MHTML 走 weasyprint、Office 走 soffice；**README 第 122 行写「pdftoppm → base64 PNG」，与源码不一致**（README 漂移） | `GET /v1/jobs/{id}/render` 返回整份 PDF（`service/app.py:275 get_render_view` + `worker.py:333 _retain_render_view`），**需先前带 `retainSource=true`**，且只对 9 个可渲染格式 | **C** | 两者都是「文档→PDF 字节」；Pumice 缺「单次 POST 即出」的形态、且 PDF 格式本身无 render 视图（`worker.py:54 _RENDERABLE_FORMATS` 不含 pdf）。**页面图（PNG）双方都没有** → 12 §10「页面图产出：无」不需作为缺口追 |
| 批量 | 无（一请求一文件、同步返回；`baseline §3.5`） | 队列五态 + `GET /v1/jobs` 游标分页 + 取消 + SSE（`/v1/jobs/{id}/events`）+ CLI `batch`（**客户端逐个循环**，`cli.py:144 _cmd_batch`）；**无批量提交端点**（`openapi-baseline.json` 的 paths 里无 batch） | **A（队列）+ C（批量 API）** | `queue.py`、`service/app.py`、`cli.py:144`、NFR-API-5 |
| schema 字段语义 | 210+ 平铺字段、`extra="allow"`、无版本号；`ContentOrigin` **30 值**、`SourceQuality` **5 值**（`models/parsed_file.py:11-29`）；实测 `ParsedFileMetadata` 里 `Optional[` 出现 199 次 | `schema_version` 1.1.0 + `SCHEMA_HISTORY` + 三段结构（content/diagnostics/extra）+ `extra` 前缀白名单 | **A（结构）+ C（语义槽）** | `schema.py`；`09-existing-contract.md`。Pumice 的**契约形态**明显更优，但 2.4-1/2.4-2 的**语义槽**确实没接上 |
| 观测 | Prometheus + OTel + 结构化日志 | 同 + 质量一等指标（`parse_empty_ratio`、`text_cjk_garble_ratio`、`page_continuity_break_total`、`parse_degraded_ratio`、`truncated_total`、`engine_circuit_state`） | **A** | `observability.py:28-76`；`worker.py:_record_metrics` |
| 鉴权 | 无 | API Key + Bearer/JWKS 双模式、租户隔离、两个 429 分开 | **A** | `auth.py`；`test_service.py::test_missing_credentials_returns_401` 等；`test_auth.py` 11 条 |
| 图片字节出口 | 有：`include_image=true` → base64 Data URI + 三重限额（`api/text_extraction.py:94 _apply_image_base64_limits`） | `ImageBlock` 只有 `image_id`（`sha256` 前 16 位）+`caption`，**无字节/无 base64 出口** | **C（能力差）** | `schema.py:126-129`；`grep include_image src/pumice` 无命中。这是格式无关的**真实能力差**，且与 NFR-SEC-8（不泄本地路径）可兼容（用 `image_id` 二次取回） |

### 3.4 归类汇总（本次审计口径）

- **A 已继承并加强**：warn、to_engine_warnings_dict、zip 炸弹/XML 实体/深度/单部件预算、注册表（19 格式）、单路径选择、按页降级链、引擎×格式熔断、内容嗅探、ZIP magic 兜底、事故 1/3/4/7/9/10、队列与观测、鉴权、schema 契约形态。
- **B 未覆盖**：`time_stage` 阶段耗时；`.so` 遮蔽校验；ADR-011 验收 11 的 locate-sentence 404 守卫。
- **C 只部分覆盖**：`mark_truncated` 生产者（完全没有）；`content_origin` 在 Office 侧（DOCX 标题/脚注/批注、PPTX notes/comments 全部标 `body`）；`source_quality`；bbox 全覆盖；`char_basis_length/sha256`；macroEnabled 声明；`.xls`/`.ppt` 分类；加密 OOXML/OLE2 分类；PPTX 图片断言；未知 shape 告警；`/preview-pdf` 单次形态；批量提交 API；图片字节出口；`.html` 格式。
- **D 有意不做**：`sanitize_url`（无 URL 输入面）；`reading_order` 字段（列表序表达）；`/locate-sentence` 端点（ADR-011 §五）；页面图 PNG 产出（12 §10 已记，双方皆无）。

---

## 四、「全面超越」的可证伪验收清单（可进 CI 门禁）

> 原则：每条都必须能**失败**。门禁载体三类：`pumice-bench run --gate`、`pytest`、`pumice-contract check`。

**A. 质量门禁（`bench/thresholds.json` 扩字段 + `runner.check` 扩判定）**

1. `per_format` 覆盖 **pdf/docx/pptx/xlsx/markdown** 五档，缺一即报错（防漏配）。
2. `min_text_recall = 1.0` 保留，并**删掉 `runner.py` 的 `DEFAULT_MIN_TEXT_RECALL = 0.99`**（阈值文件缺失即 fail-closed）。
3. **阅读顺序**：每个带 `order` gold 的样本 `order_nid ≥ 1.0`（自造语料坐标确定，应完全一致）。
   —— 今日实跑 `pdf_columns` 是 `LEFT-0 RIGHT-0 …` 交错，**这条当前必失败**。
4. **表格结构**：`span_f1 ≥ 1.0` 且 `teds_struct ≥ 0.95`（每张表）。
5. **几何**：带 `bbox_gold` 的样本 `IoU ≥ 0.9`；旋转页样本必须 `bbox is None` 且带 `bbox_skipped_rotated` warning。
6. **CJK**：中文样本 `cer ≤ 0.02`；`quality.garble_ratio ≤ 0.02`。
7. **逐页路由**：`extra.engine__pages` 与 gold 映射相等；`pdf_blank_page` 必须 `degraded=True` 且 `degraded_reason == "page_escalated"`。
8. `table_recall` 与 `text_recall` **同时**参与判定（消除「只算不判」）。
9. **gold 漂移守卫**：`corpus.py` docstring 声称的样本能力（脚注/批注/图片/图表）必须有对应样本，否则测试失败。

**B. 不变量门禁（`pytest`，补 3.1/3.2 的 C 类缺口）**

10. **truncated 生产者不变量**：任何 `warnings` 含 `*_truncated*`/`*_limit*` 的结果，必须
    `diagnostics.truncated is True` 且 `truncate_reasons` 非空。（当前必失败）
11. **content_origin 覆盖**：DOCX 标题块必须 `content_origin == "title"` 且 `heading_level == 1`；
    DOCX 脚注/批注、页眉页脚块必须 `content_origin ∈ {footnote, header, footer}`；PPTX notes 与 comments
    不得为 `body`。（当前必失败）
12. **格式分类**：`.docm/.xlsm/.pptm/.ppsm` 的 `detect_format` 符合声明表；`.xls`/`.ppt` **不得**返回 `doc`；
    `.html` 不得返回 `None`。参数化测试，一格一条。（当前必失败）
13. **加密分类**：加密 OOXML、加密 OLE2 必须 `encrypted`（不是 `unsupported`/`corrupt`）。（当前必失败）
14. **上限**：> `max_upload_bytes` 在流式阶段即拒（对 multipart 与 JSON 各一条）；当前无 413 断言，需补。
15. **PPTX 图片**：语料加图片样本并断言 `ImageBlock` 数量（补齐事故 6）。
16. **未知 shape**：`office_pptx` 遇未知 shape 类型必须产出 warning（不得静默跳过）。
17. **locate-sentence 守卫**：`POST /v1/locate-sentence` → 404（ADR-011 验收 11，当前缺）。

**C. 对照门禁（证明「超越」，而非「没回归」）**

18. **固定对照协议**：在客户 MinerU 环境跑 `pumice-bench mineru` 与 file-parser-api 的 `/text-extraction`，
    **同一份自造语料、同一版本、同机**，结果落 `bench/ab-report.json`。
    file-parser-api **不能离线独立运行**（PDF 零降级只走 MinerU），因此「超越」只在带 MinerU 的
    对照环境里成立；气隙场景应表述为「对手无可用路径」——是能力差，不是精度差。
19. **对照指标至少覆盖**：文本召回、表格结构、阅读顺序、CJK CER、bbox IoU、错误码分类正确率、
    图片字节出口有无。未跑对照的维度，**禁止在对外材料里写「超越」**（沿用 12 §5.2 用词纪律）。
20. **公开基准仅离线**：OmniDocBench / olmOCR-Bench / OPB / PureDocBench 的结果写进
    `docs/research/16a-bench-external.md`，标注数据集条款与版本号（ODB 须注明「非商用、未入仓」），
    **不进 CI**。OPB 与 ParseBench 引用时须注明金标含模型辅助标注、ParseBench 须注明 LLM judge 已关。

---

## 五、落地动作（按投入产出排序）

1. **让 `mark_truncated` 有生产者 + 加不变量测试**（半天）。
   在 `router.py` 汇总处按 `warnings` 里的 `*_truncated*`/`*_limit*` 置 `Diagnostics.truncated` 与
   `truncate_reasons`（或让插件在 `PageResult` 上显式声明），加清单条目 10。
   收益：拿回基线最有价值的设计之一，同时消掉 `quality.py:185` 的死路径与 XLSX 10 万行「只输出 25% 却算达标」的模糊性。
2. **把 gold 从「子串」升级到「结构 + 顺序 + 几何」**（1–2 天，零新依赖）。
   生成器直接产出 `order` / `span_gold` / `bbox_gold`；`runner.check` 加 3 个数值门槛（清单 3/4/5）。
   收益：**立刻能证伪**——今日实跑已证明 `pdf_columns` 的阅读顺序是错的而门禁放行。
3. **补齐格式分派与错误分类的对等缺口**（1–2 天）。
   `.docm/.xlsm/.pptm/.ppsm` 声明（可用同一组 `FormatSpec` + 共享 handler，避免复制）、`.xls`/`.ppt`
   独立 id、加密 OOXML/OLE2 归 `encrypted`、加 `html` 格式。收益：明码消除对 file-parser-api 的
   **规则级落后**，且能立刻写成参数化门禁（清单 12/13）。
4. **content_origin / heading_level 打通到 Core Schema**（1–2 天）。
   改 `office_docx.py:309 add_text` 与 `office_pptx.py:309 add_text` 传 `content_origin`/`heading_level`；
   补 `char_basis_length` / `char_basis_sha256`（schema 版本 minor 升 1.2.0，写 `SCHEMA_HISTORY`）。
   收益：消费方（synapse chunker）按语义过滤才有意义；顺带消掉 ADR-003/ADR-011 与 `schema.py` 的矛盾。
5. **一次性外部对照（离线、不入仓）**：在客户 MinerU 环境跑 OmniDocBench 子集 + 与 file-parser-api 的 A/B
   （清单 18/19）。收益：把「超越」从推断变成有数字的声明；成本是一次性人工与外部实例，
   且须遵守 OmniDocBench 非商用条款与 olmOCR-Bench 的 Ai2 用途约束。

---

## 六、更正、矛盾与残留风险

**本次对既有文档的更正**

1. **`/preview-pdf` 不是「页码→base64 图」**：源码返回整份 `application/pdf`（`preview_pdf.py:259-262`）；
   「pdftoppm → base64 PNG」只出现在其 README（第 122 行）。老版 16 号文档据此把它归为「基线有、Pumice 无」，
   应改为「双方都是 PDF 字节，Pumice 缺单次 POST 形态」。**页面图双方都没有**。
2. **olmOCR-Bench 数据集许可已核到**：ODC-BY 1.0（转引自 `omni_parse_bench/licenses/olmocr-bench-LICENSE.txt`），
   但上游附加「research and educational use / Ai2 Responsible Use Guidelines」；结论仍是不可再分发入 CI。
3. **OmniDocBench 无 GitHub Release**（`releases` 长度 0），版本靠 README 与分支名（`v1_0`/`v1_5`）区分；
   引用 ODB 分数必须写明版本（README 正文仍写 1651 页，v1.6 更新记 +296 页，口径有滞后）。
4. **`microsoft/table-transformer` 已归档**（`archived: true`, pushed 2024-06-24）——不宜作为活跃依赖/来源。

**仓内矛盾（建议显式裁决）**

5. `ADR-003:92` 与 `ADR-011:131` 称 `char_basis_length`/`char_basis_sha256` 已在 schema，`schema.py` 没有。
6. `corpus.py` docstring 声称 DOCX 有「脚注、批注、图片」、PPTX 有「图表」，语料里**一个都没有**（grep 命中 0）。
7. `docs/plans/capability-upgrade-tasks.md` UG-12 写「10 份样本」，`corpus.py:SAMPLES` 是 11 份。
8. `runner.py:DEFAULT_MIN_TEXT_RECALL = 0.99` 与 `bench/thresholds.json` 的 `1.0` 不一致。
9. `ADR-011` 验收 11（locate-sentence 404 守卫）在 `tests/` 中没有对应断言。

**残留风险**

10. 大文件上传的 413 是 **parse 之后**判定（multipart 路径），内存/磁盘峰值可能先于拒绝发生。
11. bbox 覆盖不全（DOCX/XLSX 默认无坐标、tesseract/RapidOCR/txt/markdown/mhtml 无坐标）会让「引用定位」类
    需求在外部对照里吃亏。
12. `content_origin` 在 Office 侧整体失效，直接影响下游 chunk 分桶——**这是本轮发现的最实的功能性缺口**。
13. 「超越」若在气隙场景宣称，只能以「对手无可用路径」立论，不应当写成精度数字。
14. 本机 `huggingface.co` / `arxiv.org` 不可达，故 **HF 数据集卡条款与 arXiv 编号未当日复核**；
    `stars`/`pushed_at`/`license` 为当日 GitHub 直查。

---

## Sources

**可复算命令**：`gh api repos/<owner>/<repo> --jq '.stargazers_count,.pushed_at,.license.spdx_id'`、
`gh api repos/<owner>/<repo>/releases/latest --jq '.tag_name,.published_at'`，
指标源码用 `gh api repos/<owner>/<repo>/contents/<path> --jq '.content' | base64 -d`。
查询日期 2026-12-24（UTC）。opendataloader-bench 的 `pyproject.toml`、`thresholds.json`、
`src/evaluator_reading_order.py` 当日已直读原文。

**本次 GitHub API 直查（2026-12-24）**：`opendatalab/OmniDocBench`、`allenai/olmocr`、`datalab-to/omni_parse_bench`、
`run-llama/ParseBench`、`zhihengli-casia/PureDocBench`、`opendataloader-project/opendataloader-bench`、
`zimoqingfeng/MORE`、`DS4SD/DocLayNet`、`ibm-aur-nlp/PubLayNet`、`ibm-aur-nlp/PubTabNet`、`doc-analysis/TableBank`、
`microsoft/table-transformer`、`opendatalab/MinerU`、`docling-project/docling`、`docling-project/docling-eval`、
`datalab-to/marker`、`rapidfuzz/RapidFuzz`、`rapidfuzz/Levenshtein`、`rapidfuzz/python-Levenshtein`、`DatabaseGroup/apted`
（含 README、LICENSE、`git/trees`、`releases` 与指标源码文件原文）。

**保留的仓内记录**：`docs/research/{05-frontier,04-tables-layout,11-capability-upgrade-recheck,12-visualization-and-architecture-benchmark,licenses,06-failure-modes}.md`、
`docs/adr/ADR-{003,005,006,011,012}.md`、`docs/baseline-file-parser-api.md`、`docs/non-functional-requirements.md`。

**本次读的源码**：`src/pumice/{schema,router,circuit,quality,worker,cli,contract,admission,observability,config}.py`、
`src/pumice/plugins/{base,common,formats,registry,pdf,pptx→office_pptx,office_docx,office_xlsx,office_xlsx_xml,pdf_inspector,pdf_blocks,markdown,mhtml,ocr,rapidocr,txt,mineru,soffice,render_locate}.py`、
`src/pumice/kernel/{runner,limits,fsguard,protocol}.py`、`src/pumice/service/{app,uploads}.py`、
`src/pumice/bench/{corpus,runner,cli,malformed,mineru_bench,report,perf}.py`、`bench/{thresholds,perf-thresholds}.json`、
`.github/workflows/ci.yml`、`config/openapi-baseline.json`。

**本次实跑**：`PYTHONPATH=src python3 -m pumice.bench.cli run`（11 样本）、`... run --gate --thresholds bench/thresholds.json`（exit 0）、
`PUMICE_DATA_DIR=/tmp/pumice-test-data pytest tests/test_bench.py tests/test_formats.py tests/test_schema.py -q`（62 passed）、
直接调用 `detect_format`（.xls/.ppt/.docm/.xlsm/.pptm/加密 OOXML/.html）、`route`（pdf_columns / docx 标题 / docx 脚注元数据）。

**对标仓库（基线侧，只读）**：`/Users/zhangpeng/workspace/zhiman/file-parser-api` 的
`app/parser/parser_factory.py`、`app/api/{text_extraction,locate_sentence,preview_pdf,office_pdf}.py`、
`app/models/parsed_file.py`、`README.md`。

**Rejected/deprioritized**：`reductoai/parsejudge`（LLM judge）；厂商 README 自报总分（marker OPB、MinerU ODB）；
二手对比文章；`xberg`/`MarkItDown`/`opendataloader-pdf` 作基准来源。
