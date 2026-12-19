# 05 · 2024–2026 文档解析技术前沿与论文脉络

调研日期：2026-12-05。方法：arXiv 原文摘要、官方模型卡（HuggingFace API）、官方仓库 README/LICENSE、OmniDocBench 官方 leaderboard。二手解读只当线索，不作为结论依据。许可证细节与 [licenses.md](licenses.md) 一致处只引用不重复；引擎选型见 [01-engines.md](01-engines.md)。

## 结论要点

1. **胜负手不是「谁取代谁」，而是分层路由。** 2026 年的生产事实是：born-digital 干净页走文本层/小模型快路径，扫描页与复杂版面才进 OCR/VLM。Marker `balanced`、MinerU 4.x 的 flash→layout 伪置信回退（约 7% 页）、Docling standard→VLM，三家都收敛到同一范式。纯 pipeline 与纯端到端的「路线战争」在生产里已经结束，赢家是混合。
2. **端到端专用小模型（0.9B–3B）在综合基准上已经压过通用大 VLM。** OmniDocBench v1.6 全量榜：Ki-OCR 1.3B 得 97.27，而 GPT-5.2 只有 86.59、Qwen3-VL-235B 89.78。专用文档 VLM 不是论文玩具，是 2025–2026 的 SOTA 主力。
3. **但表格 TEDS 仍是所有路线的共同短板。** 同一张榜上 Marker 的 TableTEDS 只有 65.77（overall 78.44），MinerU-Pipeline 81.88，而 Youtu-Parsing-Omni 5B 能到 97.13。企业文档里表格错误对 RAG 的杀伤最大，选型必须单独看表格分项，不能只看 overall。
4. **0.9B 级模型已可在单卡（甚至部分 CPU 路径）跑出可用质量，直接改写私有化成本模型。** PaddleOCR-VL 0.9B（ERNIE-4.5-0.3B 底座）OmniDocBench v1.6 达 97.44%；MinerU basic 档 ONNX 约 0.8GB、2GB 内存即可 CPU 跑；marker `fast` 模式 CPU 23.6 页/秒、OmniParseBench 78.6。私有化默认栈不必绑 7B GPU。
5. **评测基准必须分三类看，别只盯 OmniDocBench。** 综合解析质量用 OmniDocBench（文本编辑距离 / 表格 TEDS / 公式 CDM / 阅读顺序编辑距离）；布局鲁棒性用 DocLayNet（80,863 页、11 类、比 PubLayNet 更接近真实文档）；文档问答端到端用 DocBench（229 真实文档、1102 问）。PubLayNet/TableBank 只适合学术域回归，跨域迁移会掉 30+ 点。
6. **对 RAG 真正有影响的不是「多认几个字」，而是结构与证据。** 公开研究表明：结构感知分块把检索精度提升 8–15%（MultiDocFusion）；标题层级 TEDS 提升 ≥20% 同时改善 RAG 精度（MinerU-Popo）；OCR 错误会沿 RAG 管线传播并损害事实准确性，而 LLM 后修正经常不升反降（arXiv:2608.24976）。阅读顺序与标题层级比单字识别率更值得优化。
7. **agentic parsing / 可验证解析 / 自愈重试在 2026 年已成论文密集区，但生产落地仍属早期。** FinixDoc（金融 agentic 解析，2026-08）、ParseFixer（verify-and-rollback 修复，2026-06）、DocTrace（证据图，2026-08）是代表。适合留扩展点，不适合 v1 默认路径。
8. **许可证分水岭：代码可商用 ≠ 权重可商用。** 干净可默认分发的是 MIT/Apache/CDLA 系（Docling、PaddleOCR、Granite-Docling、DeepSeek-OCR 权重 MIT、GOT-OCR 权重 Apache）；雷区是 Marker/Surya 权重（OpenRAIL-M，$5M 门槛 + Output 传染）与 MinerU 2.5 权重（AGPL-3.0）。详见 licenses.md。
9. **DeepSeek-OCR 的「上下文光学压缩」是效率侧的范式信号。** 压缩比 <10× 时解码精度 97%，20× 时掉到约 60%；用 <800 视觉 token 打平 MinerU2.0 的 6000+ token/page。这决定了未来「多页文档 → LLM 上下文」的成本曲线，值得在架构里预留 token 预算概念。
10. **尚未成熟但值得下注的三点：** 跨页结构连续性（VLM 输出会打断跨页，MinerU-Popo 已在补）、逐块置信度与证据回链（DocTrace/AtomCote 方向）、解析失败的主动路由与回退（MinerU 4.x 伪置信回退是第一个生产级例子）。

---

## 一、两条技术路线的胜负手

### 1.1 路线定义

| 路线 | 典型结构 | 代表 | 优势 | 短板 |
|---|---|---|---|---|
| **传统 pipeline** | 版面检测 → OCR → 表格识别 → 阅读顺序，各阶段独立模型 | PP-StructureV3 / PP-OCRv5 + PP-DocLayout、Docling（layout + TableFormer）、Tesseract 链 | 可解释、可分阶段替换、CPU 可跑、确定性高、每阶段可单独标定 | 跨阶段误差累积；阅读顺序与跨页结构弱；难页（手写/印章/扭曲）天花板低 |
| **端到端生成式** | 整页图 → VLM → Markdown/HTML/JSON | olmOCR、PaddleOCR-VL、dots.ocr、MinerU 2.x VL 档、GOT-OCR、DeepSeek-OCR | 一次前向出结构；表格/公式/阅读顺序联合建模；上限高 | 幻觉风险；难页不可解释；7B 级需 GPU；token 成本随页数线性涨 |
| **混合（生产收敛点）** | 干净页走文本层/小模型，难页升级到 OCR/VLM，按页伪置信路由 | Marker `balanced`、MinerU 4.x flash→layout 回退、Docling→VLM 可选 | 吞吐与精度 Pareto 最优；成本可控 | 路由阈值需标定；工程复杂度高于单一路线 |

### 1.2 各自占优的条件（2026 生产事实）

- **纯 pipeline 占优**：born-digital PDF（有文本层）、表格结构规整、CPU-only 部署、需要逐字可审计。PP-OCRv5（5M 参数、两阶段）官方明确主打「比 VLM 更好的定位与更少幻觉」（arXiv:2603.24373，2026-03）。
- **端到端 VLM 占优**：扫描件、复杂嵌套表格、多栏手写混排、需要统一 JSON 结构。OmniDocBench v1.6 上 1B 级专用 VLM 全面领先 pipeline（见第三节表）。
- **混合占优**：企业批量文档（大多数页干净、少数页难）。Marker 官方数据：`balanced` 16.9 页/秒、OmniParseBench 80.5，比 docling 高 13.0 分且快 8 倍；`fast`（CPU）23.6 页/秒、78.6 分。MinerU 4.x 官方称约 7% 的页走 layout 回退模型。

**结论：Pumice 不该选路线，该选「路由」。** 默认快路径 + 难页升级通道，与 01-engines.md 的混合式判断一致。

### 1.3 论文脉络（按时间）

| 时间 | 节点 | 意义 |
|---|---|---|
| 2019–2022 | PubLayNet / TableBank / DocLayNet / FinTabNet | 奠定「检测→识别」分阶段评测；DocLayNet 首次系统指出学术域基准与真实文档的落差 |
| 2024-06 ~ 2024-10 | PDF-Extract-Kit、MinerU 首版、Docling 技术报告（2024-08）、GOT-OCR 2.0（2024-09）、olmOCR 仓库（2024-09） | pipeline 工程化到顶 + OCR-2.0「统一端到端」概念提出 |
| 2024-07 / 2024-12 | DocBench（2024-07）、OmniDocBench（2024-12，CVPR 2025） | 评测从「单任务 mAP」转向「端到端 + 分项 + 属性」；OmniDocBench 成为后续所有专用 VLM 的主战场 |
| 2025-01 ~ 2025-08 | olmOCR-7B 公开（2025-01）、Granite-Docling 258M（2025-05）、olmOCR-Bench（2025-05）、dots.ocr（2025-07）、MiniCPM-V 4.5（2025-08） | 专用 VLM 密集发布；olmOCR-Bench 与 OmniDocBench 形成双基准 |
| 2025-09 ~ 2025-10 | MinerU 2.5（1.2B 解耦 VL，2025-09）、PaddleOCR-VL 0.9B（2025-10）、olmOCR-2（2025-10）、DeepSeek-OCR（2025-10） | **1B 级甜点区确立**；光学压缩成为效率新范式 |
| 2026-01 ~ 2026-06 | PaddleOCR-VL 1.5/1.6、PP-OCRv5 论文、Real5-OmniDocBench（2026-03）、MinerU-Diffusion（2026-03）、ParseFixer（2026-06）、HPD-Parsing（2026-07） | 物理鲁棒评测补齐；agentic 修复与并行解码出现 |
| 2026-08 ~ 2026-12 | PaddleOCR-VL 1.8 + PP-DocLayoutV4（2026-08/12）、FinixDoc、DocTrace、ParseBench-2、surya-ocr-2.5（2026-10） | ODB v1.6 破 97%；可验证/严重度加权评测进入主流视野 |

**脉络判断：** 2024 是「评测年」（OmniDocBench/DocBench 立规矩），2025 是「小模型爆发年」（0.9–3B 专用 VLM 上位），2026 是「鲁棒性与可验证年」（Real5、ParseBench-2、证据图）。Pumice 的架构窗口正好落在第三阶段——不能只按 2024 的分阶段 pipeline 思维设计。

### 1.4 2026 年生产采用情况（可观察信号）

- **混合路由成为官方默认**：Marker 三模式（`fast`/`balanced`/`vllm`）、MinerU 四档（`flash`/`basic`/`standard`/`advanced` + 伪置信回退）、Docling standard→可选 VLM。
- **专用 1B 级 VLM 进入企业可采购范围**：PaddleOCR-VL 系列 HF 下载 4.3 万+（0.9B 初版）至 11 万+（1.6），说明私有化部署量级真实存在。
- **通用大 VLM 不再是解析默认**：GPT-5.2 / Qwen3-VL-235B 在 ODB v1.6 被 1.3B 专用模型甩开 7–10 分；企业选型已从「用最强多模态」转向「用最专用小模型」。
- **纯 pipeline 未死，但天花板可见**：MinerU-Pipeline ODB 86.47、Marker 78.44，与专用 VLM 的 97+ 差距主要来自表格与阅读顺序。

---

## 二、代表性工作与模型对比（2024–2026）

### 2.1 模型对比表

分数标注来源：**ODB** = OmniDocBench（官方 leaderboard / 官方 README 自报，v 版本已注明）；**olmB** = olmOCR-Bench；**OPB** = OmniParseBench（marker README 自报）。自报与第三方未区分处已注明「自报」。

| 模型 | 发布 | 参数 | 代码许可 | 权重许可 | 底座 | 关键分数 | 来源 |
|---|---|---|---|---|---|---|---|
| **Docling** + TableFormer | 2024-08（arXiv:2408.09869） | TableFormer 独立；Granite-Docling 258M/500M | **MIT** | CDLA-Permissive-2.0 + Apache-2.0（docling-models） | 规则+检测+表结构 | ODB v1.6 整体未进前列；marker 自报 `balanced` 比 docling +13.0 分（OPB） | github.com/docling-project/docling |
| **Marker** | 2023-10 起活跃，1.10.x 2025–2026 | Indra ONNX + Surya 2.5 VLM **0.69B** | Apache-2.0 | **OpenRAIL-M（$5M 门槛 + Output 传染）** | 混合 | ODB v1.6 overall **78.44**、TableTEDS **65.77**；OPB vllm **85.9** / balanced 80.5 / fast 78.6（自报） | github.com/datalab-to/marker |
| **olmOCR** | 2024-09 起；v0.1.58 公开 2025-02；olmOCR-2 2025-10 | **7B**（Qwen2.5-VL-7B 微调） | Apache-2.0 | Apache-2.0（HF 模型卡） | Qwen2.5-VL-7B-Instruct | olmB v0.4.0 **82.4±1.1**（2025-10-21，7000+ 用例/1400 文档） | github.com/allenai/olmocr；HF allenai/olmOCR-2-7B-1025 |
| **MinerU 2.5 / 2.5-Pro** | 2.5 论文 2025-09-26；Pro 2026-04 | **1.2B** 解耦 VL（低分辨率版面 + 原生分辨率识别） | Apache-2.0+附加条款 | **2.5-2509 权重 AGPL-3.0**；Pro-2604 模型卡标 Apache-2.0（存疑，见文末） | 自研/解耦 VL | ODB pipeline 模式 **86.47**、TableTEDS 81.88（官方 leaderboard） | arXiv:2509.22186；github.com/opendatalab/MinerU |
| **PaddleOCR-VL** | 0.9B 2025-10-16；1.5 2026-01；1.6 2026-05；**1.8 2026-08-31** | **0.9B**（NaViT 视觉 + ERNIE-4.5-0.3B） | Apache-2.0 | Apache-2.0（HF 模型卡） | ERNIE-4.5-0.3B | ODB v1.6：1.5=**94.5%**，1.6>**96.3%**，**1.8=97.44%**；MDPBench 91.02%；Real5 第 1（自报） | arXiv:2510.14528；github.com/PaddlePaddle/PaddleOCR |
| **PP-OCRv5 / v6** | v5 论文 2026-03；v6 2026-06-11 | v5 **5M**；v6 tiny 1.5M / small 7.7M / medium 34.5M | Apache-2.0 | Apache-2.0 | 两阶段 pipeline | v6 比 v5_server 检测 +4.6%、识别 +5.1%；CPU 5.2× 提速（自报） | arXiv:2603.24373；PaddleOCR README |
| **dots.ocr / dots.mocr** | 2025-07-30；base 2025-10-31；mocr 2026-03-19 | **1.7B LLM / 3B 总参**；mocr 3B | **MIT** | 仓内另有 LICENSE AGREEMENT，权重条款待核 | 自研 VLM | ODB v1.5 TextEdit/ReadOrder：ocr 0.048/0.053，**mocr 0.031/0.029**；olmB mocr **83.9±0.9**、ocr 79.1（自报） | github.com/studio-dots-ai/dots.ocr |
| **GOT-OCR 2.0** | 2024-09-03（arXiv:2409.01704） | **580M** | Apache-2.0（HF） | Apache-2.0（HF stepfun-ai/GOT-OCR2_0） | 自研 OCR-2.0 | ODB v1.0 公式 CDM **74.1**、表格 TEDS 74.9（官方分项） | arXiv:2409.01704 |
| **DeepSeek-OCR** | 论文 2025-10-21；HF 2025-10-17 | DeepEncoder + **3B MoE（激活 570M）** | **MIT** | **MIT**（HF deepseek-ai/DeepSeek-OCR） | 自研 | 压缩 <10×→**97%** 解码精度，20×→约 60%；<800 视觉 token 打平 MinerU2.0 6000+ token/page；单卡 A100 20 万页/日造数据（自报） | arXiv:2510.18234 |
| **Surya 2 / 2.5** | 2 2026-05；2.5 2026-10-25 | 2.5 约 **0.69B**（marker 集成口径） | Apache-2.0 | **OpenRAIL-M** | 自研 | marker 内置；无独立 ODB 总分公开 | HF datalab-to/surya-ocr-2.5 |
| **Granite-Docling** | 2025-05-19 | **258M**（另有 v2-500M） | Apache-2.0 | Apache-2.0 | Docling 生态 | 官方 Docling VLM 预设；无 ODB 总分 | HF ibm-granite/granite-docling-258M |
| **Qwen3-VL** | 2025-10 | 2B / 4B / 8B（…235B） | Apache-2.0 | Apache-2.0 | Qwen | ODB v1.6：235B overall **89.78**（通用 VLM 中游） | HF Qwen/Qwen3-VL-* |
| **MiniCPM-V 4.5** | 2025-08-24 / 论文 2025-09-16 | **8B** | Apache-2.0 | Apache-2.0 | 自研 3D-Resampler | 论文强调「文档知识与文本识别统一学习」；无 ODB 分项 | arXiv:2509.18154 |
| **InternVL3** | 2025-04 | 8B 等 | Apache-2.0 | Apache-2.0（base 标 qwen） | Qwen2.5 系 | ODB v1.0 公式 CDM 67.4（InternVL2-76B 口径） | arXiv:2504.10479 |

### 2.2 读表要点

- **0.9B–1.3B 是 2026 的甜点区**：PaddleOCR-VL-1.8（0.9B）ODB 97.44、Ki-OCR（1.3B）97.27，全面超过 GPT-5.2（86.59）。私有化单卡部署完全可行。
- **7B 级（olmOCR）在综合榜上已不占优**，olmB 82.4 被 dots.mocr 83.9、PaddleOCR-VL 80.0+ 反超；其价值在英文 born-digital 与长上下文线性化，不在 SOTA 榜。
- **表格分项差距远大于 overall 差距**（65.77 vs 97.13），企业文档必须单测表格。
- **许可干净度排序（权重）**：DeepSeek-OCR/MIT ≈ PaddleOCR-VL/Apache ≈ GOT-OCR/Apache ≈ Granite/Apache ＞ dots.ocr（条款待核）＞ Surya/Marker（OpenRAIL-M）＞ MinerU2.5（AGPL）。与 licenses.md 裁定一致。

### 2.3 分组细读

#### A. 传统 pipeline 阵营

**Docling + TableFormer（IBM / LF AI & Data，2024-08）**
- 代码 MIT，权重在 `ds4sd/docling-models`（CDLA-Permissive-2.0 + Apache-2.0），是许可最干净的结构化解析栈之一。
- TableFormer 负责表结构识别，与 layout/figure/code-formula 分模型；Granite-Docling 258M/500M 提供一体化 VLM 预设（Apache-2.0，2025-05）。
- 短板：综合解析分数在 2026 已落后专用 VLM（marker 自报 OPB 上 `balanced` 比 docling +13.0 分）；优势是格式覆盖 30+、DoclingDocument 统一 schema、生态稳定。
- **定位**：Pumice 默认结构化引擎（与 01-engines.md 一致），表格用 TableFormer，难页可升级。

**PaddleOCR pipeline（PP-OCRv5 / PP-StructureV3 / PP-DocLayoutV4）**
- PP-OCRv5：5M 参数两阶段（arXiv:2603.24373，2026-03），主打「比 VLM 更好的定位与更少幻觉」。
- PP-OCRv6（2026-06）：三档 1.5M / 7.7M / 34.5M，CPU OpenVINO 5.2×，检测 +4.6% / 识别 +5.1%（自报）。
- PP-DocLayoutV4（HF 2026-08-27，Apache-2.0，arXiv:2612.04209）：直接预测四边形框 + 同前向估计页面形变做校正；阅读顺序联合估计。
- **定位**：CPU 扫描件 OCR 与版面检测的默认基座，许可完全干净。

#### B. 端到端生成式阵营

**olmOCR（Allen AI，2024-09 起）**
- 时间线：7B-0225（2025-01）→ 7B-0825（2025-08）→ **olmOCR-2-7B-1025（2025-10-06）**；底座 Qwen2.5-VL-7B-Instruct，权重 Apache-2.0。
- olmOCR-Bench（2025-05 上线）：7000+ 用例 / 1400 文档；v0.4.0 总分 **82.4±1.1**（2025-10-21）。分域看：Headers & footers 96.1、Base 99.7，但 Old scans 只有 47.7（对手 Chandra 50.4）、Long tiny text 81.9（Nanonets 93.0）。
- 成本：官方称 <$200/百万页（外部推理商口径）。需 GPU（7B）。
- **定位**：英文高价值 born-digital 线性化 + 训练数据制造；2026 综合分已被 1B 级反超，不作默认。

**PaddleOCR-VL（百度，2025-10 起）**
- 0.9B = NaViT 动态分辨率视觉编码 + ERNIE-4.5-0.3B（arXiv:2510.14528）；109+ 语言。
- 迭代：1.5（2026-01，ODB **94.5%**）→ 1.6（2026-05，**>96.3%**）→ **1.8（2026-08-31，ODB v1.6 97.44%、MDPBench 91.02%、Real5 第 1、稀有字 47.92→98.91%）**。
- 配套 PP-DocLayoutV3/V4 做不规则版面（倾斜/扭曲/扫描/光照/屏摄）；1.8 加 region-level recognition + 多页后处理。
- 权重 Apache-2.0（HF 模型卡核验）。HF 下载：初版 4.3 万、1.6 11 万。
- **定位**：**私有化 GPU 升级档首选**——许可干净、单卡可跑、综合分第一梯队。

**dots.ocr / dots.mocr（studio-dots-ai，2025-07 起）**
- 2025-07-30 发布 1.7B LLM（表内 3B 总参）；2025-10-31 base；2026-03-19 重命名 dots.mocr（3B，含 SVG 变体）。
- ODB v1.5（分越低越好）：mocr TextEdit **0.031** / ReadOrder **0.029**；olmB mocr **83.9±0.9**（超过 olmOCR v0.4.0 的 82.4）。Elo（三基准均值）mocr 1124.7（Gemini 3 Pro API 1210.7 更高但闭源）。
- 代码 MIT；**权重有单独 LICENSE AGREEMENT，未逐条核验**（存疑）。
- vLLM ≥0.11.0 官方支持；CPU 推理可行但慢。
- **定位**：第二梯队可选插件（综合分强、许可待核）。

**MinerU 2.x（OpenDataLab，2024-02 起）**
- 2.5（2025-09-26，arXiv:2509.22186）：**1.2B 解耦 VL**——Stage1 低分辨率全局版面，Stage2 原生分辨率裁剪识别，绕开高分辨率全图开销。
- 2.5-Pro（2026-04，arXiv:2604.04771）：数据为中心的规模化。
- 4.x：四档 `flash/basic/standard/advanced`；flash 原生 PDF 解析 + **按页伪置信自动回退 layout 模型（样本集约 7% 页）**——第一个生产级「自愈路由」实例。
- ODB pipeline 模式：overall **86.47**、TableTEDS 81.88。
- **许可分裂**：代码 Apache-2.0+附加条款；MinerU2.5-2509 权重 **AGPL-3.0**（HF 核验）；Pro-2604 模型卡标 Apache-2.0（**存疑**）。底层 PDF-Extract-Kit / DocLayout-YOLO 均 AGPL。
- **定位**：客户自备可选插件，不进默认分发（与 licenses.md 一致）。

**GOT-OCR 2.0（2024-09-03）**
- **580M**，OCR-2.0 概念（文本/公式/表格/图表/五线谱/几何全部当「字符」）；支持区域级交互识别、动态分辨率、多页。
- ODB v1.0 分项：公式 CDM **74.1**、表格 TEDS 74.9。权重 Apache-2.0（stepfun-ai）。
- **定位**：轻量公式/结构化信号识别的历史参照；2026 综合分已被超越。

**DeepSeek-OCR（2025-10）**
- DeepEncoder + DeepSeek3B-MoE-A570M（激活 570M）；**上下文光学压缩**。
- 关键曲线：压缩 <10× → **97%** 解码精度；20× → 约 **60%**。用 <800 视觉 token 打平 MinerU2.0 6000+ token/page；100 token 打平 GOT-OCR2.0 的 256 token。
- 单卡 A100-40G 造训练数据 **20 万+ 页/日**（自报）。权重 **MIT**，论文 CC BY 4.0。
- **定位**：高吞吐造数据与 token 预算设计的参考实现；可作可选后端。

#### C. 通用 VLM 的文档能力（对照组）

- **Qwen3-VL**（2025-10，2B/4B/8B…235B，Apache-2.0）：235B 在 ODB v1.6 overall 89.78——通用旗舰仍低于专用 1.3B。
- **MiniCPM-V 4.5**（2025-08/09，8B，Apache-2.0）：论文明确「文档知识与文本识别统一学习」+ 3D-Resampler；OpenCompass 超 GPT-4o-latest，但无 ODB 分项公开。
- **InternVL3**（2025-04，8B 等，Apache-2.0）：ODB v1.0 公式 CDM 口径下 InternVL2-76B 67.4，明显低于专用公式模型。
- **结论**：通用 VLM 适合「问答/推理」，**不适合当解析默认**；解析应绑定专用小模型。

### 2.4 第三方 vs 自报的可信度分层

| 层级 | 证据 | 采信度 |
|---|---|---|
| 第一方 leaderboard（OmniDocBench 官方仓） | ODB v1.6 全表 | 高（基准方维护，但参赛模型多为自报提交） |
| 第二方交叉（dots.mocr README 引 olmB + Elo + ocrarena.ai） | 多基准交叉 | 中高（跨作者互比） |
| 厂商 README 自报（marker OPB、PaddleOCR ODB%、olmOCR olmB） | 单一来源 | 中（本文标「自报」） |
| 论文摘要定性 | 「SOTA」「superior」 | 低（不采信为分数） |

ocrarena.ai 为匿名对战 Elo（README 引用其与自家 Elo 一致），但本次抓取未取到榜单行数据，**未采信具体名次**。

---

## 三、评测基准与指标

### 3.1 基准表

| 基准 | 时间 | 规模 | 测什么 | 反映真实企业文档？ | 关键指标 |
|---|---|---|---|---|---|
| **OmniDocBench**（arXiv:2412.07626，CVPR 2025；v1.6 约 1651 页） | 2024-12 首发 | 9–10 类文档源（论文/教材/手写笔记/报纸/研究报告/试卷等）、19 版面类、15 属性标签 | 端到端解析综合质量 | **是**（多源 + 水印/模糊/彩色背景/旋转/合并单元格等属性标签） | 文本：归一化编辑距离（越低越好）/ BLEU / METEOR；表格：**TEDS**；公式：**CDM**（+ExpRate）；阅读顺序：编辑距离；版面：COCO mAP。Overall = ((1−TextED)×100 + TableTEDS + FormulaCDM)/3 |
| **olmOCR-Bench** | 2025-05 上线，持续更新 | 7000+ 用例 / 1400 文档 | 英文 PDF 线性化质量（含老扫描、多栏、页眉页脚、长小字） | 部分（偏英文、arXiv/扫描） | 分域准确率 + 总分 ± CI；olmOCR v0.4.0 = 82.4±1.1 |
| **OmniParseBench**（marker README 口径） | 2025–2026 | 16,288 用例 / 2,937 页 / 92 语言 | 多语言端到端解析 | 是（92 语言） | 总分；marker vllm 85.9 |
| **DocBench**（arXiv:2407.10701） | 2024-07-15 | 229 真实文档、1102 问、5 领域、4 题型 | **文档阅读系统**（解析+元数据+多模态+长上下文）端到端问答 | 是（真实文档 + 人写题） | 与人差距；无单一解析分 |
| **DocLayNet**（arXiv:2206.01062，KDD 2022） | 2022（仍是布局金标准） | **80,863 页**人工标注、11 类、COCO 格式 | 版面检测 | **是**（刻意覆盖非学术源；双/三标注测一致性） | mAP；模型比人间一致性仍低约 10 点；GLAM 80.8、HybriDLA 83.5 mAP |
| **PubLayNet** | 2019 | 学术（PubMed/arXiv） | 版面检测入门基准 | 否（学术域）；PubLayNet→DocLayNet 迁移平均 **−32.64%** | mAP（HybriDLA 97.3 vs DocLayNet 81.6） |
| **TableBank**（arXiv:1903.01949，LREC 2020） | 2019/2020 | **417K** 表（Word/LaTeX 弱监督） | 表格检测/识别 | 否（弱监督、偏规整） | 检测/识别准确率 |
| **FinTabNet**（经 GTE，arXiv:2005.00589，WACV 2021） | 2020/2021 | 真实金融+科研表格 | 表格结构识别 | **是**（金融域金标准之一） | 表格结构 TEDS；GTE 比基线 cell 结构 +45% |
| **Real5-OmniDocBench**（arXiv:2603.04205） | 2026-03-04 | 对 OmniDocBench v1.5 全量 1355 图做 1:1 物理重建 | 扫描/扭曲/屏摄/光照下的鲁棒性 | **是**（模拟真实物理采集） | 与数字版的落差；PaddleOCR-VL-1.8 官方称第 1 |
| **MDPBench** | 2026 | 未公开全细节 | 多样版面解析 | 是（PaddleOCR-VL-1.8 自报 91.02%） | 总分 |
| **ParseBench / ParseBench-2**（arXiv:2611.17400） | 2026-11 | 严重度策略 | 解析错误严重度加权 | 是（面向生产错误分级） | 严重度封顶分数 |
| **CC-Text / Fox** | — | — | 本次未检索到一手来源 | **存疑** | 不采信，见文末 |

### 3.2 OmniDocBench v1.6 官方 leaderboard 摘录（2026-12 读取）

| 类型 | 模型 | 参数 | Overall | TableTEDS |
|---|---|---|---:|---:|
| 专用 VLM | Ki-OCR | 1.3B | **97.27** | 96.64 |
| 专用 VLM | Sangfor-OCR | 1.2B | 97.12 | 95.65 |
| 专用 VLM | Youtu-Parsing-Omni | 5B | 97.11 | **97.13** |
| 通用 VLM | Gemini 3 Pro | — | 92.91 | — |
| 通用 VLM | Qwen3-VL-235B | 235B | 89.78 | — |
| 通用 VLM | GPT-5.2 | — | 86.59 | — |
| Pipeline | MinerU-Pipeline | — | 86.47 | 81.88 |
| Pipeline | Marker | — | 78.44 | 65.77 |

（来源：github.com/opendatalab/OmniDocBench README。数据集本身标注「research purposes only, not for commercial use」——只能当评测集，不能进分发物。）

### 3.3 该用哪些基准给 Pumice 做门禁

1. **解析质量回归**：OmniDocBench 官方子集（或自建等价物）盯 **TextED / TableTEDS / Formula CDM / 阅读顺序** 四条曲线，禁止只报 overall。
2. **企业版面**：DocLayNet 留作 layout 模型训练/回归；PubLayNet 只做冒烟。
3. **表格专项**：FinTabNet + 自建含合并单元格/无框表格的内部集（01-engines.md 已指出无框表是共性短板）。
4. **端到端问答**：DocBench 式「文件+问题→答案」小集，直接服务 RAG 验收。
5. **物理鲁棒**：Real5 式扰动（扫描/扭曲/屏摄/光照）作为 nightly 压力测试。

### 3.4 哪些基准真正反映企业文档

| 判据 | 达标基准 | 不达标（仅学术/回归用） |
|---|---|---|
| 文档源多样（非仅 PubMed/arXiv） | OmniDocBench（9–10 源）、DocLayNet（80,863 页多源）、DocBench（5 领域真实文档） | PubLayNet、TableBank（弱监督、规整） |
| 真实退化属性（水印/模糊/旋转/背景） | OmniDocBench 属性标签（15 类）、Real5（物理重建） | PubLayNet、TableBank |
| 覆盖表格/公式/阅读顺序分项 | OmniDocBench、FinTabNet（表格） | DocLayNet（只测版面） |
| 端到端到「问题答案」 | DocBench、TreasuryQA Bench（arXiv:2610.38924，1435 份真实美国财政部 PDF） | 纯版面/纯 OCR 基准 |
| 多页/长文档 | MPDocBench、MarathonDocBench（arXiv:2610.39308，百页级速度/内存）、CLDoc-HHRBench（标题层级 250 文档 11,212 页） | 单页基准 |
| 非商用数据集限制 | **OmniDocBench 数据集 research-only**——只能当评测参照，需自建等价内部集做门禁 | — |

**企业文档的三个特殊坑（基准必须覆盖）：**
1. **无框/合并/旋转表格**——StructEqTable 在旋转表上 TEDS 从 76.2 掉到 30.5（OmniDocBench 分项）。
2. **跨页章节与表格**——VLM 单页输出天然打断连续性（MinerU-Popo 论文动机）。
3. **页眉页脚/水印混入正文**——olmB 单列 Headers & footers 项；格式盲摄入会导致 agent「自信地错」（arXiv:2610.30026）。

---

## 四、对 RAG 真正有影响的技术点

### 4.1 有量化证据的结论

| 发现 | 数字 | 来源 |
|---|---|---|
| 结构感知分块（视觉解析 + LLM 章节解析 + DFS 分块）优于平铺分块 | 检索精度 **+8–15%**；ANLS QA **+2–3%** | MultiDocFusion，arXiv:2604.12352（EMNLP 2025） |
| 标题层级重建（跨页连续性） | 标题层级 TEDS **≥+20%**（5 个 OCR 模型上），并改善 RAG 精度、降单查询延迟 | MinerU-Popo，arXiv:2605.24973 |
| OCR 错误沿 RAG 传播；LLM 后修正经常有害 | Marker 直抽 **CER 98.70% / WER 97.71%** 最优；LLM 后修正「frequently degrades accurate extractions」 | arXiv:2608.24976（2026-08-25） |
| 版面/转录错误传导到检索与 grounding | 定性结论，15 模型、6 万文档难页抽样 | arXiv:2602.11960（2026-02-12） |
| 格式盲摄入导致 agent「自信地错」而非「可见地缺」 | 丢失定位到高亮/颜色线索 | arXiv:2610.30026（2026-10） |
| 证据图/可追溯长文档 VQA | 相对 Qwen3-VL-8B **+14.4 / +11.3 / +11.7** 绝对分（MMLongBench-Doc 等） | DocTrace，arXiv:2608.03292 |
| CPU 高速解析服务 RAG 前置 | DP-Bench TEDS 96.49%、NID 98.51% | NovaLAD，arXiv:2603.00122 |

### 4.2 工程推论（按对检索/回答的边际收益排序）

1. **阅读顺序与标题层级** > 单字 OCR 率。顺序错会整段污染 chunk，比丢几个字严重。
2. **表格结构（TEDS）** > 表格数量。合并单元格解析错会直接让数值检索命中错误答案。
3. **保留版面属性**（页码、章节路径、是否页眉页脚）供下游分块与引用。OmniDocBench 的属性标签体系可直接映射为 Pumice 输出 schema 的字段。
4. **不要默认上 LLM 后修正**。arXiv:2608.24976 显示其经常降低已正确抽取的质量；若上，必须配「仅低置信块触发 + 校验回滚」。
5. **置信度与证据回链**（bbox / page / 模型版本）让 RAG 能引用可验证来源——DocTrace/AtomCite 方向，也是企业合规刚需。

### 4.3 解析输出 → RAG 分块的映射建议

| Pumice 输出字段 | RAG 用途 | 不输出的后果 |
|---|---|---|
| `reading_order` + `block_type` | 语义分块边界、标题切分 | 平铺切分，多栏文档串行错乱 |
| `section_path`（章/节/小节） | 元数据过滤、父子检索 | 只能全文搜，无法按章节召回 |
| 表格 → HTML/JSON（含 rowspan/colspan） | 表格整块入库或转文本时保结构 | 数值错位，答非所问 |
| `page` + `bbox` + `confidence` | 引用回链、低置信降级、人工审核队列 | 无法做可验证问答 |
| 页眉页脚/水印标记 | 分块时剥离，避免噪声进索引 | 每个 chunk 都带「内部资料」污染 embedding |
| `token_count` / `page_span` | 长表格跨页合并、上下文预算 | 跨页表被截断 |

**量化锚点**：结构感知分块已证明检索精度 +8–15%（MultiDocFusion）。Pumice 不需要做 RAG，但**输出必须让下游能做结构感知分块**——这是解析服务对 RAG 的最大单点贡献。

### 4.4 哪些「解析质量提升」对 RAG 是伪收益

| 常见优化 | 对 RAG 的真实边际 | 说明 |
|---|---|---|
| 单字 CER 再降 1–2 点 | 低（数字/专名除外） | embedding 对轻微拼写噪声有一定容忍；专名/数字除外 |
| 公式 CDM 提升 | 中（学术/数学域高，企业域低） | 企业 RAG 很少问公式 |
| 阅读顺序 / 标题层级 | **高** | 直接决定 chunk 边界与父子关系 |
| 表格 TEDS | **高**（数值密集域极高） | 结构错 = 数值错 = 答案错 |
| 页眉页脚剥离准确率 | 中高 | 噪声进索引会稀释所有相关 chunk |
| 生成更「漂亮」的 Markdown | 低 | 下游要的是结构字段，不是排版 |

---

## 五、小模型与端侧部署

### 5.1 能在单卡甚至 CPU 跑出可用质量的选项

| 方案 | 资源 | 质量口径 | 许可 | 适用 |
|---|---|---|---|---|
| **PaddleOCR-VL 0.9B** | 单卡（<8GB 可量化） | ODB v1.6 **97.44%**（1.8） | Apache-2.0 | **私有化 GPU 默认首选** |
| **PP-OCRv6** tiny/small/medium（1.5M/7.7M/34.5M） | **纯 CPU**；OpenVINO 5.2× | 比 v5_server 检测 +4.6% / 识别 +5.1% | Apache-2.0 | 扫描件 CPU OCR 基座 |
| **MinerU basic 档** | ONNX ~0.8GB、2GB RAM、**CPU** | 官方四档最低 | 权重 AGPL（**不可默认分发**） | 仅客户自备 |
| **marker `fast` / `no_ocr`** | **CPU/MPS 无 GPU**；~29MB ONNX | OPB 78.6 / 42.4（自报） | 代码 Apache、**权重 RAIL-M** | 仅代码集成需隔离权重许可 |
| **Granite-Docling 258M** | 小卡/CPU 可行 | Docling 生态预设 | Apache-2.0 | 结构化 PDF 轻量 VLM |
| **DeepSeek-OCR 3B MoE** | 激活 570M，单卡友好 | 压缩 <10× 时 97% 精度 | **MIT** | 高吞吐造数据 / 可试产 |
| **OCRia-nano-1 8.1M**（arXiv:2611.38018） | **27.8 页/秒 CPU** | ParseBench-2 59.2 | 论文自报；**2026-12-19 核查：OCRia-nano 模型卡为改版 OpenRAIL-M，$2M 营收/融资门槛 + Competing Service + Output 条款** | 默认不引入；见 11 号复审与 licenses §七之二 |

### 5.2 成本模型含义

- **无 GPU 硬依赖可以成立**：CPU 两档（PP-OCRv6 小模型 + marker-fast 式 ONNX 快路径）+ 可选 0.9B GPU 升级档，覆盖 born-digital 与多数扫描件。
- **7B 不是必需品**：olmOCR 路线的 GPU 门槛在 2026 已被 0.9B 专用 VLM 超越；把 7B 留给「客户自带 GPU + 英文高价值文档」的可选插件即可。
- **token 预算应成为一等公民**：DeepSeek-OCR 的压缩-精度曲线（<10×→97%，20×→60%）说明多页入上下文存在硬折中，Pumice 的输出应带 page/token 计量，供上层 RAG 限流。

### 5.3 私有化部署的三档成本画像（推论）

| 档位 | 硬件 | 组件 | 覆盖 | 许可约束 |
|---|---|---|---|---|
| **L0 CPU-only** | 4–8 核 / 8GB RAM | 文本层 + PP-OCRv6 small + Tesseract 兜底 | born-digital + 规整扫描 | 全 Apache/MIT，可默认分发 |
| **L1 单卡** | 1×16GB（可量化到 8GB） | + PaddleOCR-VL-1.8（0.9B）或 Granite-Docling | 复杂表格/多栏/手写/多语言 | Apache-2.0，可默认分发 |
| **L2 自带 GPU 高价值** | 1×24GB+ / vLLM | olmOCR-2-7B 或 dots.mocr（条款核后）或客户自备 MinerU | 英文档案库、造数据、极限表格 | 按插件许可单独声明 |

**关键点：L0+L1 已覆盖绝大多数企业负载；L2 不是 Pumice 的交付前提。** 这是 2026 相对 2024（7B 才能打）的最大变化。

---

## 六、尚未成熟但值得下注的方向

| 方向 | 代表工作（一手） | 成熟度判断 | 对 Pumice 的动作 |
|---|---|---|---|
| **Agentic parsing**（agent 决定调用哪个解析器/是否重解析） | FinixDoc 金融 agentic 解析（arXiv:2608.22842，2026-08）；MADP 五代理 + HITL（arXiv:2605.17159）；ParseFixer 选择性多模态修正（arXiv:2606.11977，DataMFM 第 3） | 论文密集、生产个案 | **留路由扩展点**：`ParserRegistry` + 每页决策钩子，v1 只做规则路由 |
| **可验证解析**（输出带置信度与证据） | DocTrace 证据图（arXiv:2608.03292）；AtomCite 引用核对与确定性修复（arXiv:2609.05802）；Youtu-Parsing-Omni「感知层供 agent 引用」（arXiv:2610.39301） | 早期，但合规刚需 | **v1 就输出 bbox/page/置信度字段**（schema 预留，成本低、收益大） |
| **自愈式失败重试** | ParseFixer verify-and-rollback；DEC 视觉一致性指导的表格修复（arXiv:2608.09842）；MinerU 4.x 伪置信回退（约 7% 页） | 半成熟（回退已有生产例，修复仍论文） | **v1 做「降级链」**（VLM→pipeline→文本层），完整 verify-and-rollback 留 v2 |
| **跨页结构连续性** | MinerU-Popo（arXiv:2605.24973）；Heading Hierarchy / CLDoc-HHRBench（arXiv:2610.18232 口径） | 早期但 RAG 收益已量化 | 输出 schema 带 `section_path` / `page_span`，v2 做显式跨页合并 |
| **视觉-问答统一模型**（解析与 doc-QA 同一模型） | DocBench 揭示的 parse-then-read 差距；VLD-RAG verifier 引导（arXiv:2607.24748） | 研究向 | 不进解析主链；作为独立「文档问答」能力评估 |
| **扩散式/并行解码 OCR** | MinerU-Diffusion（ECCV 2026，arXiv 仓 2026-03）；HPD-Parsing 层级并行解码 4752 tokens/s（2026-07-22） | 论文/早期 | 观察；接口上不绑定自回归假设 |

### 6.1 成熟度分级（2026-12 口径）

| 级别 | 含义 | 已落入的方向 |
|---|---|---|
| **生产可用** | 多家商用产品内置，有可复现分数 | 混合路由、0.9B 专用 VLM、CPU 小模型 OCR、按页降级回退（MinerU 4.x 式） |
| **早期生产** | 有单点生产案例，工程化未标准化 | 跨页后处理（MinerU-Popo）、物理鲁棒评测（Real5）、严重度加权评测（ParseBench-2） |
| **论文密集** | 2025–2026 大量 arXiv，缺稳定开源工程实现 | Agentic 解析（FinixDoc/MADP）、verify-and-rollback（ParseFixer）、证据图（DocTrace） |
| **远期** | 与解析主链弱相关或依赖未成熟基座 | 扩散式 OCR、解析-问答统一模型、解析与 RAG 端到端联合训练 |

**决策规则：** 生产可用 → v1 默认路径；早期生产 → v1 留 schema/接口，v2 实现；论文密集 → 只留扩展点，每季度复查一次；远期 → 不进路线图，只在来源索引里跟踪。

---

## 对 Pumice 的含义

### 现在就该用（v1）

1. **混合路由架构**：文本层快路径（pypdf/pdfplumber）→ CPU OCR（PP-OCRv6 / Tesseract）→ 可选 0.9B VLM 升级档。与 01-engineers 默认栈一致，本前沿调研只强化「必须按页路由」而非换栈。
2. **输出 schema 带四件套**：阅读顺序、`section_path`、表格结构化（HTML/JSON 而非纯文本）、每块 `bbox + page + confidence`。前两件直接服务 RAG 分块，后两件服务可验证解析扩展点。
3. **评测门禁四曲线**：TextED、TableTEDS、Formula CDM、阅读顺序编辑距离——内部集自建，不依赖 OmniDocBench（其数据集禁止商用）。
4. **0.9B 专用 VLM 作为可选插件的默认候选**：PaddleOCR-VL-1.8（Apache-2.0，ODB 97.44）优先于 olmOCR（7B、综合分已被反超）；DeepSeek-OCR（MIT、激活 570M）作高吞吐备选。
5. **表格单独立项**：FinTabNet + 内部无框/合并单元格集；这是所有路线最大方差项。

### 留扩展点（v1 只留接口）

1. **ParserRegistry + 每页决策钩子**：为 agentic parsing 预留，v1 用规则阈值填充。
2. **降级链与伪置信回退**：对齐 MinerU 4.x 的 flash→layout 模式；完整 verify-and-rollback 留 v2。
3. **token/page 计量**：为 DeepSeek-OCR 式压缩预算与上层 RAG 限流预留。
4. **插件级许可元数据**：每个引擎声明 `code_license` / `weights_license` / `output_copyleft`（Marker RAIL-M 的 Output 传染、MinerU AGPL 权重必须被机器可读地标出）。

### 下一个版本的事

1. Agentic 路由与自愈修复（等 ParseFixer/DEC 类工作从论文走到可复现工程）。
2. 跨页标题层级与跨页表格合并（MinerU-Popo 方向，RAG 收益已量化但实现成本高）。
3. 文档级问答统一模型 / 证据图 RAG（DocTrace 方向）——属于问答层而非解析层。
4. 扩散/并行解码 OCR 的吞吐红利（观察 MinerU-Diffusion、HPD-Parsing 的生产化进度）。

---

## 来源索引（一手）

### 论文（arXiv）
- OmniDocBench — https://arxiv.org/abs/2412.07626 （2024-12-10，CVPR 2025）
- Real5-OmniDocBench — https://arxiv.org/abs/2603.04205 （2026-03-04）
- DocBench — https://arxiv.org/abs/2407.10701 （2024-07-15）
- DocLayNet — https://arxiv.org/abs/2206.01062 （2022-06-02，KDD 2022）
- TableBank — https://arxiv.org/abs/1903.01949 （2019-03-05，LREC 2020）
- FinTabNet（经 GTE）— https://arxiv.org/abs/2005.00589 （WACV 2021）
- PaddleOCR-VL — https://arxiv.org/abs/2510.14528 （2025-10-16）
- PP-OCRv5 — https://arxiv.org/abs/2603.24373 （2026-03-25）
- MinerU 2.5 — https://arxiv.org/abs/2509.22186 （2025-09-26）
- MinerU 2.5-Pro — https://arxiv.org/abs/2604.04771 （2026-04）
- DeepSeek-OCR — https://arxiv.org/abs/2510.18234 （2025-10-21）
- GOT-OCR 2.0 — https://arxiv.org/abs/2409.01704 （2024-09-03）
- Docling — https://arxiv.org/abs/2408.09869 （2024-08）
- MiniCPM-V 4.5 — https://arxiv.org/abs/2509.18154 （2025-09-16）
- InternVL3 — https://arxiv.org/abs/2504.10479 （2025-04）
- Granite-Docling — https://arxiv.org/abs/2501.17887 （2025-01）
- MultiDocFusion — https://arxiv.org/abs/2604.12352 （2026-04-14）
- MinerU-Popo — https://arxiv.org/abs/2605.24973 （2026-05-24）
- 历史文献数字化管线对比 — https://arxiv.org/abs/2608.24976 （2026-08-25）
- DocTrace — https://arxiv.org/abs/2608.03292 （2026-08-04）
- ParseFixer — https://arxiv.org/abs/2606.11977 （2026-06）
- FinixDoc — https://arxiv.org/abs/2608.22842 （2026-08）
- ParseBench-2 — https://arxiv.org/abs/2611.17400 （2026-11）
- NovaLAD — https://arxiv.org/abs/2603.00122 （2026-02-23）
- OCRia-nano-1 — https://arxiv.org/abs/2611.38018 （2026-11-23）
- Document Parsing Unveiled（综述）— https://arxiv.org/abs/2410.21169 （2024-10-28）
- 法语 PDF→Markdown 对比 — https://arxiv.org/abs/2602.11960 （2026-02-12）

### 官方仓库 / 模型卡
- OmniDocBench leaderboard — https://github.com/opendatalab/OmniDocBench
- PaddleOCR（VL 1.5/1.6/1.8 与 PP-OCRv5/v6 版本与分数）— https://github.com/PaddlePaddle/PaddleOCR
- dots.ocr / dots.mocr — https://github.com/studio-dots-ai/dots.ocr
- olmOCR（时间线与 olmB 分数）— https://github.com/allenai/olmocr
- marker（OmniParseBench 与模式对比）— https://github.com/datalab-to/marker
- MinerU（4.x 分档与回退）— https://github.com/opendatalab/MinerU
- Docling — https://github.com/docling-project/docling
- DeepSeek-OCR — https://github.com/deepseek-ai/DeepSeek-OCR
- HuggingFace 模型卡（许可与日期）：`PaddlePaddle/PaddleOCR-VL-1.8`、`opendatalab/MinerU2.5-2509-1.2B`、`allenai/olmOCR-2-7B-1025`、`deepseek-ai/DeepSeek-OCR`、`stepfun-ai/GOT-OCR2_0`、`datalab-to/surya-ocr-2.5`、`ibm-granite/granite-docling-258M`、`Qwen/Qwen3-VL-*`、`openbmb/MiniCPM-V-4_5`

### 存疑与未查到
1. **CC-Text、Fox**：未检索到 arXiv/官方仓库一手来源，本文不采信。
2. **MinerU2.5-Pro-2604-1.2B 权重许可**：HF 模型卡标 `apache-2.0`，与 licenses.md 已核验的 2509 权重 AGPL-3.0 不一致——可能 Pro 系列单独换许可，**需法务对照 Pro 模型卡与 LICENSE 原文再确认**；在确认前按 AGPL 保守处理（licenses §八已列为待办）。
3. **dots.ocr 权重许可**：仓为 MIT，但存在单独的 LICENSE AGREEMENT 文件，权重条款未逐条核验。
4. **PP-DocLayoutV2**：PaddleOCR README 已只提 V3/V4，V2 无独立论文与分数，本文不展开。
5. **Surya 独立 ODB 总分**、**TableFormer 单独 benchmark 分数**：未在官方 README 找到可引用数字，未编造。
6. arXiv API 限流导致部分检索改走 WebFetch 摘要页；**分数以官方 leaderboard/README 为准**，论文自报与第三方复现未能全部区分，表中已标「自报」处需谨慎引用。
