# ADR-009: 第三方组件准入与许可策略

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 是私有化交付的商业产品，交付物建立在大量第三方代码与模型权重之上。约束：

- [NFR-SEC-11](../non-functional-requirements.md)：依赖树必须有 SBOM 与 CVE 扫描门禁（OSV / pip-audit / cargo-audit），阻断级 advisory 不得进入发布镜像。
- NFR-SEC-12：引擎插件清单必须声明其运行期外呼面（遥测 / 模型下载 / 云 API），默认禁止出网，声明了外呼的插件在气隙环境下必须能完全关闭。
- NFR-OFF-1：镜像构建过程不联网；NFR-OFF-2：权重在镜像内、版本锁定，运行时禁止隐式下载；NFR-OFF-4：镜像附 SBOM（SPDX）与第三方许可清单；NFR-OFF-6：无遥测、默认无出网。
- 部署前提：无外网依赖的 OCI 镜像，linux/amd64 + linux/arm64 双架构。

证据基础（[../research/00-index.md](../research/00-index.md) 交叉结论）：

- **X6：许可雷区在模型权重，不在代码。** [../research/licenses.md](../research/licenses.md) 逐条对照 LICENSE 原文核实：Marker/Surya 权重是 modified OpenRAIL-M，带 $5M 营收/融资门槛、竞业条款与 Output 的 Share-a-Like 传染；MinerU2.5 与 PDF-Extract-Kit 权重是 AGPL-3.0；PyMuPDF 代码本身 AGPL-3.0。代码许可干净不代表能商用。
- **X7：气隙可行但必须预置 + 逐依赖核对遥测。** [../research/07-airgap-readiness.md](../research/07-airgap-readiness.md) 实测：unstructured 在 import 阶段就向 `packages.unstructured.io` 发 library-load ping；MinerU 新装默认开遥测（`MINERU_TELEMETRY_DISABLED=1` 关）；vLLM 默认上报 `stats.vllm.ai`。许可干净不等于能进默认栈（licenses §七.4b）。
- licenses §五给出一条全 permissive 默认栈候选（Docling + docling-layout-heron + TableFormer + Granite-Docling + PaddleOCR/RapidOCR + Tesseract），并声明**该表是 SBOM 的 SPDX 事实源**——逐模型准确 license_id 以此为准，不得沿用「MIT 系」这类概括（01-engines 对 Docling 系的概括只对 `docling-ibm-models` 成立）。**2026-12-19 用户决定不引入 Docling，该候选不再作为默认栈路线；`certifi` 仍留在 exception 通道，不因 Docling 修改默认许可策略。**

遗留未核实项（licenses §八，如实保留）：Granite-Docling-v2-2B、SmolDocling、DeepSeek-OCR-3B、PP-DocLayoutV2、RapidOCR 的权重许可因 HF API 返回 401 未取到元数据；MinerU2.5-Pro-2604 权重模型卡标 apache-2.0 但未核正文，按 AGPL 保守处理；Apache POI、docx4j、LibreOffice 的代码许可未取到 LICENSE 原文，核实前进白名单；MinerU「基于 MinerU 提供在线服务」的法务定性未复核；最终依赖树的 SPDX 扫描尚未跑过。

## 备选方案

### 方案 A：维持现状 / 什么都不做 —— 不设准入门禁

- **做法**：哪个引擎好用引哪个，许可与遥测问题等交付前再人工看一遍。
- **优点**：零流程成本；选型不受约束，能第一时间用上新模型。
- **缺点**：X6 的雷区（OpenRAIL-M Output 传染、AGPL 权重）可能在开发中期才被发现，届时替换成本最高；NFR-SEC-11/12、NFR-OFF-4/6 没有落点，P0 硬需求直接不满足；file-parser-api 直连 MinerU 的教训（licenses §三裁定第 3 条）说明「先用起来再说」会在结构上锁死。
- **代价**：出问题时的返工费 + 法律风险敞口，且私有化交付冻结版本数月，发现问题时上游可能已改许可，核对更难。

### 方案 B：只审代码许可，不审模型权重

- **做法**：准入只看仓库 LICENSE 文件的 SPDX（MIT/Apache-2.0 即放行），权重随引擎默认下载。
- **优点**：审查面小、可自动化；覆盖了 pip 依赖树的大部分条目。
- **缺点**：正好放过真正的雷区——X6 明确指出雷区在权重不在代码：Marker 代码 Apache-2.0 但权重 OpenRAIL-M；MinerU 代码 Apache-2.0+附加条款而已核验的权重是 AGPL-3.0；PyMuPDF 是代码即 AGPL 的例外。权重体积大、条款长（Marker MODEL_LICENSE 14726B），人工不看就等于没审。
- **代价**：审了一半的假安全感；SBOM 只有代码层，交付物的 Output 来源许可是空白。

### 方案 C：逐案人工审批制

- **做法**：每个组件进栈前开会/法务签字，个案记录。
- **优点**：对高风险组件（MinerU、Marker 类）判断最审慎；能处理白名单覆盖不到的灰色条款。
- **缺点**：审批速度跟不上依赖树的日常变更（transitive 依赖每周都在动）；不可重复、不可自动化，CI 门禁无从谈起，NFR-SEC-11 的「门禁」要求落不了地；小团队评审带宽会被日常依赖升级吃光。
- **代价**：流程税；审批记录与实际依赖树容易漂移，出事时无法自证。

### 方案 D：全 permissive 白名单 + 权重逐个核 SPDX + 遥测面声明 + SBOM/CVE 入 CI 门禁

- **做法**：维护一份准入白名单（代码与权重的 license_id 白名单，含逐模型 SPDX 表）；每个组件（含插件依赖）必须声明运行期外呼面；SBOM（SPDX）与 CVE 扫描作为 CI 门禁，不通过不发版。
- **优点**：直接满足 NFR-SEC-11/12 与 NFR-OFF-4；白名单与 licenses §五的默认栈候选天然对齐，全 permissive 栈可商用可离线分发；遥测面声明与 07 的离线环境变量清单、抓包验收脚本衔接，X7 的「逐依赖核对」有了固定动作；与 ADR-002 的插件元数据（`license_id` + 依赖清单 + 外呼面）在同一字段上对接。
- **缺点**：见「负面 / 代价」——会挡住一些看起来有用的组件，门禁增加构建时间，逐权重核对是重投入。
- **代价**：白名单维护是永久性流程；新组件准入周期从「装一下」变成「核 LICENSE 原文 + 核模型卡 + 声明外呼面 + 过门禁」。

## 决策

采用**方案 D**，与 [README](README.md) 决策清单 ADR-009 行一致：**全 permissive 白名单；权重逐个核 SPDX；每依赖声明运行期遥测面；SBOM + CVE 扫描入 CI 门禁**。

细则：

1. **白名单范围**：代码与模型权重的 SPDX `license_id` 均须在白名单内。初始白名单的 license_id 分类按 licenses §五候选清单建立（该表是 SBOM 的 SPDX 事实源），但默认栈组件以当前工程依赖清单为准；**2026-12-19 用户决定不引入 Docling/TableFormer，以下 Docling 权重条目仅保留作许可记录，不进默认镜像、不进默认依赖**：

   | 环节 | 候选 | SPDX `license_id` |
   |---|---|---|
   | 版面分析 | docling-layout-heron（历史候选，不引入） | Apache-2.0 |
   | 表格结构 | TableFormer（docling-ibm-models；历史候选，不引入） | MIT / CDLA-Permissive-2.0 |
   | 图片分类 | DocumentFigureClassifier-v2.5 | CDLA-Permissive-2.0 |
   | 代码/公式 | CodeFormulaV2 | Apache-2.0 |
   | 端到端 VLM | Granite-Docling-v2-500M | Apache-2.0 |
   | OCR | PaddleOCR PP-OCRv5/v6 或 RapidOCR | Apache-2.0 |
   | OCR 备选 | Tesseract | Apache-2.0 |
   | 兜底 OCR | Surya OCR | modified OpenRAIL-M —— **不在白名单**，默认不启用 |

   AGPL-3.0、GPL 系与 OpenRAIL 系一律不入默认栈。不接受「MIT 系」这类概括（01-engines 的概括只对 `docling-ibm-models` 成立）。
2. **例外通道**：非白名单组件（如 MinerU、Marker、Surya OCR、PyMuPDF、LibreOffice）不进默认镜像；如客户点名，只能作为**独立可选插件包**由客户自备权重与许可义务（licenses §三裁定），插件元数据须带 `license_id` 与例外标记，ADR-002 的加载点拒绝其进入默认栈。
3. **遥测面声明**：每个依赖/插件在清单中声明外呼面与关闭开关，默认禁止出网（NFR-SEC-4）。初始开关清单取自 07 §3.2（写死进镜像 ENV）：

   | 类别 | 开关 |
   |---|---|
   | HF 离线栈 | `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` / `HF_HUB_DISABLE_TELEMETRY=1` / `HF_HUB_DISABLE_UPDATE_CHECK=1` / `HF_HUB_DISABLE_XET=1` |
   | 通用遥测 | `DO_NOT_TRACK=1` / `SCARF_NO_ANALYTICS=1` |
   | 引擎专项 | `MINERU_TELEMETRY_DISABLED=1` / `VLLM_NO_USAGE_STATS=1` / `ORT_DISABLE_TELEMETRY=1` / `UNSTRUCTURED_DISABLE_NOTICE=1` / `DOCLING_SERVE_OTEL_ENABLE_METRICS=false` / `DOCLING_SERVE_OTEL_ENABLE_TRACES=false` / `DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false` |
   | 路径 | `PUMICE_ARTIFACTS_PATH` / `TESSDATA_PREFIX` / `HF_HOME` 统一指向预置目录 |
4. **CI 门禁**：SBOM（SPDX）生成 + 白名单比对 + OSV/pip-audit/cargo-audit CVE 扫描，阻断级 advisory 与非白名单 license_id 均使构建失败（NFR-SEC-11、NFR-OFF-4）。
5. **署名义务**：licenses §六的 NOTICE 清单随分发物携带（Apache-2.0 系保留版权与 NOTICE，Tika 额外带上游 NOTICE.txt）。

## 后果

### 正面

- 默认栈全 permissive、可商用、可离线分发，与部署前提（无外网 OCI 镜像）和 X7 的预置策略闭环。
- SBOM + CVE 门禁把 NFR-SEC-11 从文档要求变成流水线事实；私有化冻结期间新出的 advisory 会在下次构建被拦住。
- 遥测面声明 + 抓包验收（07 §3.6 借鉴 unstructured 的 `test-outbound-connectivity.sh`）让 NFR-OFF-6 可自动化验证，而不是靠「上游说关了」。
- 与 ADR-002 对接：插件声明依赖与许可，白名单在插件加载点与构建期双重校验。

### 负面 / 代价

- **白名单会挡住一些看起来有用的组件**：MinerU（权重 AGPL）、Marker/Surya（OpenRAIL-M 门槛与 Output 传染）、PyMuPDF（AGPL）、LibreOffice（GPL 系，仅子进程隔离可用）都在挡板外；01-engines 结论 10 明确把它们降级为可选插件，客户点名时要走例外通道，交付流程变长。
- **SBOM 与 CVE 门禁会增加构建时间**：每次构建多跑 SPDX 扫描 + OSV/pip-audit/cargo-audit 全树查询，依赖树大时是分钟级开销；扫描误报需要人工豁免登记，也占带宽。
- **逐权重核 SPDX 是一次性的重投入，且上游改许可时要重做**：模型卡元数据、MODEL_LICENSE 原文要逐个拉取核对（licenses 已核的条目是逐条对照原文做的），上游换 LICENSE 或改模型卡后已核结论失效，必须重核；HF API 401 未取到元数据的条目（见背景「遗留未核实项」）在核实前不能宣称已审。
- 白名单本身会成为瓶颈：新许可（如某新模型引入 CDLA-Domain-Referenced 或 Llama 系社区许可）要改白名单、走评审，准入速度受限。
- 遥测面声明依赖上游诚实：声明为零外联但实际 import 期外联的组件，只有抓包验收能抓到，门禁本身拦不住。

### 需要后续处理

- licenses §八待办全部未完成项：Granite-Docling-v2-2B / SmolDocling / DeepSeek-OCR-3B / PP-DocLayoutV2 / RapidOCR 权重许可核实（HF API 401）；MinerU2.5-Pro-2604 权重许可核实（模型卡标 apache-2.0，未核正文）；Apache POI / docx4j / LibreOffice 的 LICENSE 原文核实；最终依赖树一次全量 SPDX 扫描入库；MinerU 法务定性复核。**在完成前，这些条目按「未核实」处理，不得写入白名单。**
- 白名单文件的版本化与变更流程（谁批、记录在哪）。
- CVE 扫描的阻断级阈值定义（何为「阻断级 advisory」——CVSS 阈值还是 OSV severities）。
- 抓包验收脚本的 CI 集成方式（07 §3.6 的 baseline / analytics-online-only 双场景）。

## 验收

| NFR | 验证手段 |
|---|---|
| NFR-SEC-11 | CI 门禁：每次构建跑 SPDX 扫描 + OSV/pip-audit（Python）/ cargo-audit（若引入 Rust 组件），出现阻断级 advisory 或扫描失败则构建失败；用注入一个已知 CVE 的旧版依赖的分支验证门禁确实拦截 |
| NFR-SEC-11（白名单） | CI 门禁：SBOM 中任一 `license_id` 不在白名单文件内则构建失败；构造一个声明 `AGPL-3.0` 的测试依赖，断言被拦 |
| NFR-SEC-12 | 契约测试：插件/依赖清单中外呼面字段必填；断言声明了外呼的插件在配置关闭开关后，集成测试中对应出网调用为零；未声明外呼面的插件拒绝加载（与 ADR-002 加载点联测） |
| NFR-OFF-4 | CI 产物检查：发布镜像附 SPDX SBOM 与第三方许可清单文件，缺任一则发版失败；SBOM 抽查 license_id 与 licenses §五表逐项一致 |
| NFR-OFF-1 | 断网构建 CI：在无外网 runner 上完成镜像构建，断言无网络访问（构建机仅允许从预置 wheels/ 离线包安装） |
| NFR-OFF-2 | 断网运行 + 审计网络调用：容器内跑全格式解析，抓包断言零外联；权重路径缺失时断言显式失败而非回退下载（07 §3.1 local 模式语义） |
| NFR-OFF-6 | 抓包脚本（照 07 §3.6 双场景）：baseline 零外联；analytics-online-only 故意开遥测必须抓到包，证明脚本非假阴性 |
| 与 ADR-002 对接 | 装载一个依赖声明缺失或 `license_id` 超白名单的测试插件，断言插件加载被拒绝且错误信息给出缺失字段/越界 license_id |
| 遗留风险可追踪 | licenses §八每条待办在仓库中有对应 issue/检查项；任一条目未关闭时，CI 中该组件处于 `license_unverified` 状态并阻止其进入默认镜像 |
