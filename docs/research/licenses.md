# 许可证核验报告（全部对照上游 LICENSE 原文）

核验日期：2026-12-05
方法：`raw.githubusercontent.com` 直接拉取各仓库 LICENSE 原文 + GitHub API 列举根目录许可证文件 + HuggingFace API 读模型卡 license 元数据 + Docling 官方 `docs/usage/model_catalog.md`。不依赖二手转述。

## 结论摘要

1. **代码许可证基本干净，模型权重许可证是真正的雷区。** Docling/MinerU/Marker/PaddleOCR 的代码许可都没问题，但 Marker 与 Surya 的权重带 $5M 营收门槛、竞品禁止条款和 Output 的 Share-a-Like 传染。
2. **MinerU 的风险比代码许可证显示的更大。** 代码是 Apache-2.0 + 3 项附加条款（违反即"许可自动终止且无需通知"），已核验的两个权重仓（`MinerU2.5-2509-1.2B`、`PDF-Extract-Kit-1.0`）是 AGPL-3.0；MinerU2.5-Pro-2604 的模型卡标 Apache-2.0，但只核到 `license` 字段，未核模型卡正文与 LICENSE 原文，按未核实处理、裁定前按 AGPL 保守对待。结论不变：MinerU 只能作为客户自备的可选插件，不能进入 Pumice 默认分发物。
3. **存在一条完全 permissive 的栈**：Docling(MIT) + docling-models(CDLA-Permissive-2.0/Apache-2.0) + Granite-Docling(Apache-2.0) + PaddleOCR/RapidOCR(Apache-2.0) + Tesseract(Apache-2.0)。这是 Pumice 私有化默认栈的候选。
4. **AGPL 雷区有三处**：`doclayout_yolo` pip 包（AGPL）、PDF-Extract-Kit-1.0 权重（AGPL）、MinerU2.5-1.2B 权重（AGPL）。均服务于 MinerU 一家，默认栈可完全绕开。

## 一、代码许可证（已核验原文）

| 项目 | SPDX | 原文核实 | 商用结论 |
|---|---|---|---|
| docling-project/docling | MIT | LICENSE 1072B，首行 `MIT License` | 可用 |
| docling-project/docling-serve | MIT | LICENSE 1088B | 可用 |
| docling-project/docling-ibm-models | MIT | GitHub API spdx=MIT | 可用 |
| Unstructured-IO/unstructured | Apache-2.0 | LICENSE.md 11360B | 可用 |
| apache/tika | Apache-2.0 | LICENSE.txt 32149B + NOTICE.txt 79485B | 可用（须带 NOTICE） |
| PaddlePaddle/PaddleOCR | Apache-2.0 | LICENSE 11376B | 可用 |
| tesseract-ocr/tesseract | Apache-2.0 | LICENSE 11358B | 可用 |
| datalab-to/marker | Apache-2.0 | LICENSE 11358B | 代码可用，**模型另受 RAIL-M 约束**（见二） |
| opendatalab/MinerU | Apache-2.0 + 3 项附加条款 | LICENSE.md 3301B | **代码**有条件可用，**权重**是 AGPL-3.0，见三 |
| opendatalab/PDF-Extract-Kit | **AGPL-3.0** | LICENSE.md 34522B，首行 GNU AFFERO | 见四 |
| opendatalab/DocLayout-YOLO | **AGPL-3.0** | LICENSE 34523B，首行 GNU AFFERO | 见四 |
| apache/poi（Apache POI） | Apache-2.0（**原文未核**） | 仓内 LICENSE 文件路径在 mirror 未命中，按 ASF 项目惯例与 pom 声明推断 | 核实前不进白名单；当前默认栈用 python-docx/openpyxl/python-pptx，不需要它 |
| plutext/docx4j | Apache-2.0（**原文未核**） | pom `<license>Apache 2</license>` 声明，历史双许可版本未排除 | 核实前不进白名单 |
| LibreOffice（legacy Office 转换） | GPL 系（**原文未核**，01-engines 记为 GPL-3.0） | 本轮未拉上游 LICENSE 原文，条款构成未核 | 只能作独立子进程调用，不可链入主程序；不进默认镜像 |

## 二、模型权重许可证（真正的雷区）

代码许可干净不代表能商用。解析服务的交付物直接建立在模型输出上，权重的条款才是落地约束。

| 权重 | 许可 | 实测条款 |
|---|---|---|
| ds4sd/docling-models（TableFormer、layout-base、figure classifier、code-formula 的总仓） | cdla-permissive-2.0 + apache-2.0 | HF API 元数据确认 |
| ds4sd/docling-layout-heron | apache-2.0 | HF API 确认，下载量 181 万 |
| docling-project/docling-models | cdla-permissive-2.0 + apache-2.0 | HF API 确认 |
| ibm-granite/granite-docling-258m / v2-500m | apache-2.0 | HF API 确认 |
| PaddlePaddle/PP-OCRv5_server_rec / mobile_det | apache-2.0 | HF API 确认 |
| **datalab-to/surya-ocr-2.5**（Docling 的 surya_ocr2_5 预设） | **modified OpenRAIL-M** | Docling 官方 model_catalog.md 原文："free for research, personal use, and organizations under USD 5M funding or revenue" |
| **datalab-to/marker 的模型** | **AI PUBS OPEN RAIL-M (MODIFIED)** | MODEL_LICENSE 14726B，见下 |
| **opendatalab/MinerU2.5-2509-1.2B**（MinerU 2.5 的 VLM） | **AGPL-3.0** | HF + ModelScope 模型卡 frontmatter 均为 `license: agpl-3.0` |
| **opendatalab/PDF-Extract-Kit-1.0**（MinerU pipeline 模式全部权重） | **AGPL-3.0** | HF 模型卡 README frontmatter `license: agpl-3.0` |
| opendatalab/MinerU2.5-Pro-2604-1.2B（MinerU 2.5-Pro 的 VLM） | apache-2.0（**存疑，未采信**） | HF 模型卡 `license` 字段标 apache-2.0；未取到模型卡正文与 LICENSE 原文核对 |

权重许可按模型仓逐一记录，不按系列概括。MinerU 2.5 的两个 VLM 权重仓是不同发布物：`MinerU2.5-2509-1.2B` 已核为 AGPL-3.0（HF 与 ModelScope 的 frontmatter 一致），`MinerU2.5-Pro-2604-1.2B` 的模型卡 `license` 字段标 apache-2.0，但未取到模型卡正文与 LICENSE 原文核对，故标存疑、不采信。Pro 系列是否单独换许可待法务确认，确认前两个仓一律按 AGPL 处理。

### Marker 模型的三条排除性条款

从 `datalab-to/marker/MODEL_LICENSE` 原文摘录：

**使用限制（Attachment A，节 2）**——以下情形禁止任何用途，个人/研究用途除外：

> (a) for any purpose if You (your employer, or the entity you are affiliated with) generated more than five million US Dollars ($5,000,000) in gross revenue in the prior year, except where Your Use is limited to personal use or research purposes;
> (b) ... has raised more than five million US dollars ($5,000,000) in total equity or debt funding ...
> (c) for any purpose if You ... provides or otherwise makes available any product or service that **competes with any product or service offered by or made available by Licensor** ...

(c) 是直接的竞业限制。Marker 的产品线本身就是 PDF→Markdown 转换，Pumice 是文档解析服务，是否构成"竞品"存在解释空间。对一个商业产品，这是不可接受的法律不确定性。

**Share-a-Like（节 8）**：

> You agree to apply this License (to the exclusion of all others) to any and all copies of the Model, Derivatives of the Model, ... and **to the Output** and any derivatives, changes or improvements to or of the Output.

解析服务的交付物就是 Output。Share-a-Like 传染到 Output，意味着客户的解析结果必须按 RAIL-M 授权。这条对 Pumice 是致命的。

**署名（节 7）**：要求对每个 Output 提供署名、原始模型链接、许可证副本与改动说明。

**裁定：Pumice 不采用 Marker 模型。** 理由不是"能不能用"，而是三条条款叠加后风险不可控，且有 Apache-2.0 + permissive 的等价替代。

## 三、MinerU 的附加条款（原文全文，中英对照见上游 LICENSE.md）

上游 LICENSE.md 共 3301 字节，四节。关键内容：

**第 1 条 商业许可门槛**——满足任一条件须先取得单独商业许可：

> a. monthly active users (MAU) exceed 100 million; or
> b. total monthly revenue exceeds USD 20 million.

**第 2 条 在线服务标识义务**：

> If you provide online services to third parties based on MinerU, you must clearly and prominently indicate, in the relevant product or service interface or in publicly available documentation, that MinerU is used.

**第 3 条 终止**：

> Where a separate commercial license is required under Section 1 but is not obtained before continuing such use, or where the attribution obligation under Section 2 is not complied with, this License and all rights granted under this License will terminate automatically, and no further notice from the Licensor is required.

### 对 Pumice 的具体影响

| 场景 | 判定 |
|---|---|
| Pumice 作为商业产品分发，内置 MinerU | 触发第 2 条。Pumice 是"基于 MinerU 提供在线服务"的第三方，必须在产品界面或公开文档显著位置标明使用 MinerU |
| 客户私有化部署到内部 | 阈值（MAU 1 亿 / 月收入 2000 万美元）通常不触发；但 Pumice 作为产品提供者仍需在分发物中履行第 2 条署名 |
| 违反的后果 | 许可自动终止，无需通知。相当于"用了就随时可能被收回授权" |
| 上游依赖 | MinerU 依赖 AGPL-3.0 的 PDF-Extract-Kit 与 DocLayout-YOLO，这与它为什么附加额外条款是自洽的 |

### 裁定

MinerU 的**代码**是 Apache-2.0 + 附加条款，但**已核验的权重是 AGPL-3.0**（见第二节）。两件事叠加，使 MinerU 不适合进入 Pumice 的默认分发物。

三条硬性约束：

1. **不得作为默认引擎**，也不得成为任何格式的唯一解析路径。
2. **不得在 Pumice 官方镜像中内置 MinerU 权重**。已核验的权重是 AGPL-3.0，随 Pumice 分发等于把 AGPL 组件交给客户；Pro-2604 即便日后核为 Apache-2.0，代码侧第 2 条署名义务与第 3 条自动终止依然适用，结论不变。推断（需法务确认）：AGPL 对"衍生作品"的界定在模型权重上不如在代码上明确，"独立进程 + 文件通信 + 未修改"这套抗传染论证在权重场景更脆弱——一旦有人微调，AGPL §13 的源码提供义务立刻生效。
3. **不得成为任何格式的必需依赖**。引擎层必须保证在 MinerU 完全缺席时，全格式仍可解析。

第 3 条是硬要求，也是 file-parser-api 当前的最大结构性缺陷——它直连 MinerU 远端，MinerU 不可用即整体降级。

若客户坚持要 MinerU，交付形式应是**独立的、可选的、不随 Pumice 分发的插件包**，由客户自行从 opendatalab 官方渠道获取权重并自行承担 AGPL 与署名义务。Pumice 只提供适配层代码与配置说明。

### MinerU 2.5 的两条管线（源码核实）

MinerU 2.5 有两条独立管线，许可状况不同：

| 管线 | 触发方式 | 依赖 | 权重 | AGPL 成分 |
|---|---|---|---|---|
| `pipeline`（经典） | 默认 | `pipeline` extra：`doclayout_yolo==0.0.4`、`ultralytics`、`torch`、`transformers`、`onnxruntime` 等 | `opendatalab/PDF-Extract-Kit-1.0` | `doclayout_yolo` 是 **AGPL-3.0 的 pip 包**；权重也 AGPL |
| `vlm`（2.5 新） | `mineru-vl-utils` / `qwen-vl-utils` | `vlm` extra：`torch`、`transformers`、`accelerate` | `opendatalab/MinerU2.5-2509-1.2B` | 无 AGPL pip 依赖，**但权重本身 AGPL-3.0** |

值得注意的是，`PDF-Extract-Kit` 在 MinerU 里**不是 pip 依赖**，只是模型权重的托管名（`opendatalab/PDF-Extract-Kit-1.0`）。AGPL 传染的载体是 `doclayout_yolo` 这个 pip 包和权重本身，不是那个仓库的 Python 代码。

### MinerU 的离线部署配方（源码核实）

`mineru/utils/models_download_utils.py` 的 `auto_download_and_get_model_root_path` 读 `MINERU_MODEL_SOURCE` 环境变量，取值 `huggingface`（默认）/ `modelscope` / `local`：

- `MINERU_MODEL_SOURCE=modelscope` → 从魔搭拉取，国内离线环境必须用这个源
- `MINERU_MODEL_SOURCE=local` → 完全不联网，从配置文件里的 `models-dir` 读取本地路径
- `mineru-models-download --model-source modelscope --model-type pipeline|vlm` → 预置权重的官方命令

这三条构成了完整的离线预置路径：先在有网机器上用 `--model-source modelscope` 拉全量权重，打包进镜像，运行时设 `MINERU_MODEL_SOURCE=local` 并在配置里指定 `models-dir`。

需要注意 `huggingface-hub` 与 `modelscope` 都有各自的缓存目录（`HF_HOME` / `MODELSCOPE_CACHE`），离线镜像构建时需要一并固化，否则运行时仍会去校验远端 revision。

## 四、AGPL-3.0 边界

涉及四处，均与 MinerU 相关：`opendatalab/DocLayout-YOLO`（GitHub 仓库与 `doclayout_yolo` pip 包）、`opendatalab/PDF-Extract-Kit`（仓库代码）、`opendatalab/PDF-Extract-Kit-1.0`（权重）、`opendatalab/MinerU2.5-2509-1.2B`（权重）。`MinerU2.5-Pro-2604-1.2B` 不在此列——其许可未核实，未确认即按 AGPL 保守处理。

AGPL 的触发条件不是"调用"，而是：

- **修改后通过网络向用户提供服务**（AGPL §13）：必须向这些用户提供修改版的完整源码。
- **与 AGPL 程序构成衍生作品**（链接/静态链接成同一作品）：整个产品转为 AGPL。

安全做法是把 AGPL 组件作为**未经修改的独立进程**调用，与 Pumice 主程序之间只通过文件或标准输入输出通信，不做链接。这样 Pumice 自身不受 AGPL 传染。

但对 Pumice 而言，更省事的结论是：**默认栈完全不含 AGPL 组件**。Docling 栈没有 AGPL 依赖，两个 AGPL 仓库都只服务 MinerU。

## 五、由此得出的默认栈候选

| 环节 | 候选 | 许可 | 离线可行性 |
|---|---|---|---|
| 版面分析 | docling-layout-heron | Apache-2.0 | 权重可预置进镜像 |
| 表格结构 | TableFormer（docling-ibm-models） | MIT / CDLA-Permissive-2.0 | 同上 |
| 图片分类 | DocumentFigureClassifier-v2.5 | CDLA-Permissive-2.0 | 同上 |
| 代码/公式 | CodeFormulaV2 | Apache-2.0（docling-models 仓） | 同上 |
| 端到端 VLM | Granite-Docling-v2-500M | Apache-2.0 | 需本地 vLLM / MLX / Ollama |
| OCR | PaddleOCR PP-OCRv5/v6 或 RapidOCR | Apache-2.0 | 权重可预置 |
| OCR 备选 | Tesseract | Apache-2.0 | 系统包，无权重 |
| 兜底 OCR | Surya OCR | **modified OpenRAIL-M** | **默认不启用**，显式 opt-in |

整条默认栈 permissive，可离线分发，可商用。唯一需要 opt-in 的是 Surya。

**本表是 SBOM 的 SPDX 事实源。** [01-engines.md](01-engines.md) 把 Docling 系模型概括为「MIT 系」，那只对 `docling-ibm-models` 成立；逐模型的准确 SPDX 如上表（layout-heron 是 Apache-2.0，TableFormer 与 figure classifier 是 CDLA-Permissive-2.0）。生成 SBOM 时按本表逐项填 `license_id`，不要沿用概括说法。

Docling 官方文档还显示其 VLM 后端支持 Transformers / MLX / vLLM / OpenAI-compatible API 四种，可指向客户内网的 vLLM 服务，这对私有化是直接可用的能力。

## 六、署名义务清单（Pumice 分发物必须携带）

| 来源 | 义务 | 形式 |
|---|---|---|
| MinerU（若内置） | 第 2 条显著标明使用 MinerU | 产品内 NOTICE + 公开文档 |
| Apache-2.0（Tika / PaddleOCR / Unstructured / Marker 代码 / Granite 模型） | 保留版权与许可声明、标注改动 | NOTICE 文件 |
| Apache-2.0（Tika 额外） | 附带上游 NOTICE.txt | NOTICE 文件 |
| modified OpenRAIL-M（Surya / Marker，若启用） | Output 署名 + 原始链接 + 许可副本 + 改动说明；Share-a-Like 传染 Output | 逐 Output 附加元数据，或不启用 |

## 七、对架构决策的直接影响

1. **引擎层必须是可插拔的，且默认栈不依赖 MinerU。** 这与 file-parser-api 的"直连 MinerU 远端"是架构级差异，不是配置差异。
2. **Pumice 的输出 schema 不得承诺任何特定引擎的专有结构。** 若采用 DoclingDocument 作为中间表示，DoclingDocument 本身是 MIT，但内置的引擎产出物要另行评估。
3. **模型权重必须能在无网环境预置。** 权重分发目录要与代码分发目录分离，镜像构建时离线灌入，运行时禁止隐式下载。
4. **每个适配器都要有许可清单字段**，让部署方能一眼看出当前环境启用了哪些受限组件。
4b. **准入清单要多一维：运行期遥测外呼。** 许可干净不等于能进默认栈。07 号调研实测：unstructured 在 `import` 阶段就向 `packages.unstructured.io` 发 library-load ping（`DO_NOT_TRACK` 任意非空值才关）；MinerU 新装默认开遥测（`MINERU_TELEMETRY_DISABLED=1`）；vLLM 默认上报 `stats.vllm.ai`（三重开关）。Pumice 的「无遥测」硬约束要求**逐依赖核对运行期外呼面**，不能只看 LICENSE。
5. **Pumice 自身的 LICENSE 应选 MIT 或 Apache-2.0**，以最大化下游客户的商用自由度，避免客户因 Pumice 的许可而无法在其产品中使用解析结果。

## 七之二、2026-12-19 增补核验

| 组件 | 许可事实 | 准入判断 |
|---|---|---|
| firecrawl/pdf-inspector 1.27.2 | MIT；Python wheel 的 `requires_dist=[]`；可选 OCR 运行时需外部 PDFium/ONNX Runtime/PP-OCRv6 模型 | 代码可进默认白名单；默认只走 native 路径，OCR 运行时单独声明 |
| python-calamine 0.11.0 | MIT；wheel 覆盖 cp311–cp313 manylinux x86_64/aarch64 与 macOS | 可进默认白名单/锁文件 |
| docling / docling-slim 2.159.1 | 代码 MIT；`docling-slim` 基础依赖含 `certifi>=2024.7.4`（MPL-2.0）、`requests` | **用户 2026-12-19 已决定不引入 Docling**；`certifi` 仍只在 exception；不再作为默认栈待裁决项 |
| `llamaindex/OCRia-nano`（LiteParse） | 改版 OpenRAIL-M：年营收/融资 > $2M 限制；Competing Service 明确覆盖 document parsing/OCR/extraction；条款覆盖 Licensed Code 与 Output；原文称 Licensed Code is not open-source | 默认不引入；LiteParse 只可按 Apache-2.0 代码部分评估且不得预置 OCRia 权重 |
| baidu/Unlimited-OCR | 代码 LICENSE 原文 = 标准 MIT（无营收门槛、无 Competing Service、无 Output 限制）；权重 LICENSE 原文同为 MIT；权重 6,688,559,630 B ≈ 6.69 GB；**闭包含 PyMuPDF = AGPL-3.0 OR Artifex Commercial（硬雷区）** | 代码与权重许可干净，但闭包 AGPL 使其**不能进默认栈**；仅可选 GPU 插件，且 PyMuPDF 必须替换为 Pumice 自有的 pdf-inspector 渲染路径 |
| RapidOCR 3.10.1 | **代码 LICENSE 原文 = 标准 Apache-2.0**（无附加条款）；**权重许可已核实**——上游专发 `MODEL_LICENSES.md`，`default_models.yaml` 注册的全部模型（PP-OCRv3/v4/v5/v6 全代）一律 Apache-2.0，HF 官方模型卡 `license: apache-2.0` 交叉印证；默认三模型内置在 wheel 内（`PP-OCRv6_det_small.onnx` / `PP-OCRv6_rec_small.onnx` / `ch_ppocr_mobile_v2.0_cls_mobile.onnx`），sha256 自校验使其开箱即离线。**但闭包含 MPL-2.0（certifi、tqdm、ORT 内 Eigen）、OpenCV wheel 内 LGPL-2.1/3.0、numpy/OpenCV wheel 内 GPL-3.0-or-later WITH GCC-exception-3.1** | 代码与权重均可接受；**闭包不进默认栈**——走 exception 通道做独立可选 CPU OCR 插件（`rapidocr` / `rapidocr-pdf`），显式 `model_path` 让下载分支不可达 |
| PaddlePaddle/PaddleOCR-VL | 代码 LICENSE 原文 = Apache-2.0；**v1 与 1.6 权重 LICENSE 原文 = Apache-2.0**；1.8 与 PP-DocLayoutV4 **权重仓无 LICENSE 文件**（仅模型卡 YAML 声明 apache-2.0），按「原文核实前不进白名单」应改用 1.6；权重 1,917,255,968 B ≈ 1.92 GB；闭包含 LGPL-3.0（python-bidi）、LGPL-2.1（crc32c）、MPL-2.0（certifi、tqdm） | 代码与权重（1.6）许可干净，权重体积是 Unlimited-OCR 的 1/3.2；闭包非 permissive → 独立可选 GPU 插件，不进默认镜像 |

`docs/research/11-capability-upgrade-recheck.md` 为本次复审的完整证据来源；SBOM 的 SPDX 事实源仍以本文件 §五 + 本节增补为准。

## 八、待办

- [ ] 复核 Granite-Docling-v2-**2B** 与 SmolDocling 的权重许可（HF API 返回 401，未取到元数据）。
      注意与 §五 区分：默认栈候选是 **v2-500M**（许可已核为 Apache-2.0），v2-2B 是更大的变体，
      若要把它放进默认栈才需要先核实。同样待核的还有 Granite-Docling-v2-500M 的模型卡正文
      （§五 只核了 `license` 字段）。
- [ ] 确认 DeepSeek-OCR-3B、PP-DocLayoutV2 的权重许可（同样 401）。
      **RapidOCR 已结案（2026-12-19）**：上游 `MODEL_LICENSES.md` 声明全部注册模型为 Apache-2.0，HF 官方模型卡交叉印证。
- [ ] 核 `MinerU2.5-Pro-2604-1.2B` 的权重许可：拉模型卡正文与 LICENSE 原文，确认 apache-2.0 标注是否覆盖权重文件本体、
      以及它与 2509 是否属同一发布协议。确认前按 AGPL 处理，不写入白名单（05-frontier §存疑第 2 条）
- [ ] 核 Apache POI、docx4j、LibreOffice 的 LICENSE 原文（POI 仓内 LICENSE 路径在 mirror 未命中；
      docx4j 以 pom 声明为准但历史双许可版本未排除；LibreOffice 只有 01-engines 的二手记述）。
      三者在核实前按「未核实」处理，不进白名单——01-engines 原把 POI 列为「许可干净可做默认依赖」，该处已同步修正，以本表为准
- [ ] 在选型确定后，对最终依赖树跑一次 SPDX 扫描（`license-checker` / `pip-licenses` + `cargo-license`）并入库为 CI 门禁
- [ ] 法务复核：Pumice 作为"基于 MinerU 提供在线服务"的定性（第 2 条是否必然触发）
