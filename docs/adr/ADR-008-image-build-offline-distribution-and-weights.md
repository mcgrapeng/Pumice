# ADR-008: 镜像构建、离线分发与权重预置

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 的交付形态是私有化部署的 OCI 镜像，无外网依赖；架构要求 `linux/amd64` + `linux/arm64` 双架构（NFR 部署前提 §0：国内客户大量 ARM 机器，ARM64 不是可选项），CPU-only 必须可用、GPU 可选。离线域硬需求 NFR-OFF-1..6 要求：构建不联网、权重锁定且运行时禁止隐式下载、同输入同镜像同输出、附 SBOM、tag 不可变、默认无遥测出网。

证据约束：

- 交叉结论 X7 与 [../research/07-airgap-readiness.md](../research/07-airgap-readiness.md)：气隙可行，但必须预置 + 逐依赖核对遥测。MinerU 新装遥测默认开（`MINERU_TELEMETRY_DISABLED=1` 才关，endpoint 代码内置不可配置）；unstructured 在 import 阶段就外联（`DO_NOT_TRACK` / `SCARF_NO_ANALYTICS` 任意非空值关闭）；vLLM 默认上报 `stats.vllm.ai`（`VLLM_NO_USAGE_STATS=1` 关）；HF 栈需 `HF_HUB_OFFLINE=1`，且 MinerU/Xet CAS 内网必须 `HF_HUB_DISABLE_XET=1` 否则连不上直接报错（07 §四 6）。
- 双架构实测（07 §五）：默认栈 Python 依赖在 arm64 上全部有 wheel，但三条真约束——系统二进制（tesseract / ghostscript / LibreOffice）需 apt arm64 包；`onnxruntime-gpu` 无 aarch64 wheel；GPU VLM 路径（olmOCR / PaddleOCR-VL / Surya balanced）无 arm64。且 §五明确留白：**未在 arm64 真机做过安装与冒烟**。
- 分歧 D4：VLM 权重体积与许可未决——vLLM 官方镜像 9.7–20.7 GB 且不含业务权重（07 结论要点 5/12），权重许可雷区见交叉结论 X6（MinerU2.5 / PDF-Extract-Kit 权重 AGPL-3.0），准入属 ADR-009。
- 07 §六 留白：所有「就绪」评级基于上游文档与 Dockerfile 静态分析，**未在真实气隙环境实跑**。

本 ADR 只裁决镜像分层、权重放置、离线交付方式与双架构产出时机；实现语言与构建工具链属 ADR-004（待第 4 步选型）。

## 备选方案

### 方案 A：维持现状 / 什么都不做

- **做法**：不做专门的镜像工程。单架构（linux/amd64）Dockerfile，依赖与权重靠引擎首次运行时自动下载，交付时给客户一个镜像 tar 和安装说明。
- **优点**：零构建成本；与上游默认行为一致；开发期迭代最快。
- **缺点**：与 NFR-OFF-1/2/6 直接冲突——断网环境首次解析必然失败或静默降级；运行时下载使同一 tag 两次运行可能加载不同权重，违反 NFR-OFF-3；MinerU / unstructured / vLLM 默认遥测在气隙里要么报错要么构成出网，违反 NFR-OFF-6 与 NFR-SEC-4；客户 ARM 机器上没有镜像可用。
- **代价**：故障全部推迟到客户现场爆发，交付团队承担排查成本；不留下任何可复用的构建资产。

### 方案 B：全量内置单镜像

- **做法**：把 VLM 权重也塞进默认镜像，一个 tag 覆盖全部路径，先只发单架构。
- **优点**：一个 tag 即全能力；离线语义最简单；不需要独立的权重分发通道。
- **缺点**：体积失控（vLLM 基础镜像 9.7–20.7 GB 且不含业务权重）；VLM 权重许可未过准入（X6 / D4），塞进默认镜像等于把未决许可问题带进每一次交付；CPU-only 客户为用不到的权重付出带宽；单架构不满足 ARM 硬要求。
- **代价**：CI 与分发带宽成本成倍上升；权重回滚要重发整镜像。

### 方案 C：默认镜像不含 VLM 权重，权重按插件分目录预置，双架构构建期产出（本决策）

- **做法**：见「决策」。
- **优点**：满足 NFR-OFF 全部条目且判据可执行；VLM 的体积与许可问题被隔离到独立包，不阻塞默认栈发布；双架构在构建期产出而不是交付前补。
- **缺点**：构建流水线复杂度上升；交付物从「一个镜像」变成「镜像 + 按需的权重包」；arm64 路径的验证成本前置到 CI。
- **代价**：CI 成本翻倍、镜像体积膨胀、系统二进制清单要长期维护（详见「后果」）。

### 方案 D：不发镜像，只发离线 bundle

- **做法**：交付 wheels + debs + 权重 tar + 构建脚本（07 §3.5 流程），客户在自己内网机器上构建镜像。
- **优点**：可适配客户的基础镜像与内网 apt/pip 源；增量分发只传变化部分。
- **缺点**：与 NFR 部署前提「交付 OCI 镜像」矛盾；把构建复杂度转嫁给客户，客户环境构建失败难以归因；NFR-OFF-1 的断网构建门禁只能在客户机复现，CI 验不到。
- **代价**：支持成本转移到交付与现场支持；每个客户产生一套漂移的构建环境。

## 决策

采纳**方案 C**，与决策清单中 ADR-008 的结论一致：**默认镜像不含 VLM 权重；权重按插件分目录预置，镜像可离线分发；构建期即产出双架构产物。** 具体口径：

1. **默认镜像不含 VLM 权重**，理由是体积 + 许可 + 私有化分发成本（D4 / X6）。VLM 走独立离线权重包，客户按需带入，与部署前提「GPU 可选，不能当硬依赖」一致。
2. **权重按插件分目录预置**，单一入口变量统一（照 07 §3.1 建议的 `PUMICE_ARTIFACTS_PATH`），下挂各引擎子目录与 `tessdata/`、`wheels/`；刻意避免 docling 的 `DOCLING_ARTIFACTS_PATH` vs `DOCLING_SERVE_ARTIFACTS_PATH` 双前缀踩坑——设错一个静默无效、回退联网（07 §四 5）。运行时语义取 MinerU `MINERU_MODEL_SOURCE=local` 与 docling-serve「缺模型 raise error 而不自动下载」：**缺文件即失败，绝不回退下载**。
3. **离线开关写死进镜像 ENV**（照 07 §3.2 全表，逐项核对过原文）：

   ```dockerfile
   ENV HF_HUB_OFFLINE=1 \
       TRANSFORMERS_OFFLINE=1 \
       HF_HUB_DISABLE_TELEMETRY=1 \
       HF_HUB_DISABLE_UPDATE_CHECK=1 \
       HF_HUB_DISABLE_XET=1 \
       DO_NOT_TRACK=1 \
       SCARF_NO_ANALYTICS=1 \
       MINERU_TELEMETRY_DISABLED=1 \
       VLLM_NO_USAGE_STATS=1 \
       ORT_DISABLE_TELEMETRY=1 \
       UNSTRUCTURED_DISABLE_NOTICE=1
   ```

   Pumice 自己的开关只认 `1/true`，不学 unstructured 的「任意非空值」语义（`DO_NOT_TRACK=false` 也算关闭，07 §四 9）。
4. **系统二进制显式清单化**：tesseract、ghostscript（OCRmyPDF 路径）、LibreOffice（legacy .doc/.ppt）、tesseract 语言包（Debian 包名 `tesseract-ocr-LANG`，或 clone `tesseract-ocr/tessdata_fast` 拷入 `TESSDATA_PREFIX`）按 apt 包列入交付清单并注明 arm64 包来源（07 §五 1、§二 4）。`TESSDATA_PREFIX` 路径必须由 Pumice 自定一个并写死——上游三套路径并存，用错则引擎静默回退系统默认、找不到中文包（07 §四 11）。镜像不是纯 Python，pip lock 清单覆盖不了这一层。
5. **双架构构建期产出**：`docker buildx` 一次产出 `linux/amd64` + `linux/arm64`，每架构跑最小解析用例。分发用内容可追溯的版本 tag + digest 固化 + `docker save` / `buildx --output type=docker,dest=xxx.tar` 导出（PaddleOCR `--action tar` 范式），产物 sha256 进交付清单；禁用 `latest`（NFR-OFF-5，07 结论要点 13(c)）。
6. **镜像分层**照 07 §3.3：L0 发行版 + 系统依赖 + 字体（CJK 清单见 07 §3.4，装完 `fc-cache -fv`；PDFBox 路径避开 CFF 版 Noto CJK，补 ipafont/wqy）→ L1 wheels（`pip download` 产出物进制品库，安装 `--no-index --find-links`）→ L2 引擎代码 → L3 权重（可拆独立层或独立卷）。
7. **气隙验收脚本入仓**：照 unstructured `scripts/image/test-outbound-connectivity.sh` 模式（11 个项目里唯一官方验收工具），场景至少覆盖 07 §3.6 的 `baseline` / `analytics-online-only` / `offline` / `offline-and-missing-models`——最后一个场景断言「离线 + 删权重 → 快速失败且零 DNS/SYN」。
8. **交付物清单**（一次版本发布产出，逐项有 sha256）：
   - `pumice-<version>-amd64.tar` / `pumice-<version>-arm64.tar`：`docker save` 导出的镜像，版本 tag + digest 双固定；
   - `pumice-vlm-<version>-<arch>.tar`：VLM 权重包（可选，按插件目录组织，仅在客户启用 VLM 路径时带入）；
   - `dist/wheels/` + `requirements.lock.txt`：锁版本的 pip 离线包；
   - `dist/debs/`：apt 离线包（含 `tesseract-ocr-LANG` 语言包），来源逐条可追；
   - `SBOM.spdx` + 第三方许可清单（NFR-OFF-4，与 ADR-009 的准入清单同源）；
   - `SHA256SUMS` 与气隙验收脚本的执行记录。

## 后果

### 正面

- NFR-OFF-1/2/6 从口号变成可执行门禁：断网构建、断网运行 + 抓包、零遥测都有明确判据。
- VLM 的体积与许可风险被隔离在默认栈之外，D4 推迟到 ADR-009 逐权重准入，不阻塞核心交付。
- 双架构在构建期产出，把 07 §五 暴露的「arm64 只有 wheel 证据、没有真机冒烟」这类问题前移到 CI，而不是留在客户现场。
- 单一 artifacts 入口 + 缺文件即失败，消除了「设错环境变量静默回退联网」这一类最难排查的气隙故障（07 §四 5）。

### 负面 / 代价

- **多架构构建使 CI 成本翻倍**：amd64 与 arm64 各跑一遍完整构建与冒烟，层缓存跨架构不共享时构建时长近似 ×2，且 arm64 段当前只能靠 QEMU/自建 runner，速度更差。
- **镜像体积膨胀**：L3 权重层进镜像后，参照 docling 系官方镜像 1.95–4.75 GB（07 实测），默认栈 + CJK 字体 + tessdata 的总体积会远高于纯 Python 服务；07 §六 还提醒 registry API 取的是压缩传输体积，`docker load` 后更大。分发带宽与内网拷贝时间都是真实成本。
- **系统二进制依赖让镜像不是纯 Python**：ghostscript / LibreOffice / tesseract 及语言包走 apt，基础镜像发行版与 apt 源被锁定，安全升级要整层重建；字体清单（含 PDFBox 的 CFF 字体坑）必须长期维护。
- **arm64 无 GPU wheel 限制 VLM 路径**：`onnxruntime-gpu` 无 aarch64 wheel，olmOCR / PaddleOCR-VL / Surya balanced 依赖 CUDA 而 arm64（Jetson 系除外）无 CUDA——VLM 在 arm64 上只能 CPU 慢路径或禁用，插件必须显式声明 `requires_gpu` 并在 arm64 默认禁用。**架构已备好（2026-12-19）**：`PluginSpec.requires_gpu` 字段保留（ADR-002 契约要求），准入三道闸实现于 `src/pumice/external_service.py`——全局开关 `PUMICE_ENABLE_GPU`、白名单 `external_services` 段登记、架构闸 `PUMICE_ALLOW_GPU_ARM64`（arm64 默认关）；没有可见 GPU 的机器在加载期就拒载。
- **GPU OCR 不自建（2026-12-19 决策）**：NFR-LIM-11 给解析进程 2 GB 内存上限，而 GPU OCR 权重本身 1.92 GB（PaddleOCR-VL）至 6.69 GB（Unlimited-OCR），加 KV cache 与 CUDA 运行时缓冲远超该上限——所以 GPU OCR 无论如何不能跑在解析进程里。最初实现为「独立常驻服务 + Pumice 侧 HTTP 客户端」（`src/pumice/plugins/gpu_ocr.py`），**后按用户决定删除**：客户环境已有 MinerU 服务在跑（PDF 深度解析能力包含 OCR），自建 GPU OCR 服务是重复投资，且要额外交付服务端镜像（~10 GB）与权重预置。GPU 插件位保留在契约里，将来确有需要时按同一形态重建。
- **留白未消除，本 ADR 的离线承诺在首次交付前属「文档声称」档**：07 §五 未在 arm64 真机做安装与冒烟（PyPI 有 aarch64 wheel ≠ 目标基础镜像可用，还要匹配 glibc ≥ 2.28 与 Python 标签）；07 §六 未做真实气隙实机复现。写进交付承诺之前，这两条必须先在 CI 里补掉。

### 需要后续处理

- **CI 待办（对应 07 §五 留白，未完成前不算解决）**：buildx 双架构构建 + 每架构最小解析用例；arm64 真机或 QEMU 安装冒烟，验证 glibc / Python 标签组合。
- **CI 待办（对应 07 §六 留白）**：真实断网环境的安装与启动复现，不能只靠静态分析。
- 断网构建门禁的分段解释：07 §四 10 指出上游常态是「构建机联网、运行时离线」（unstructured 构建期 clone tessdata、OCRmyPDF 构建期编译 jbig2enc）。NFR-OFF-1 的落地方式是两段式——联网机制作预置产物（wheels / debs / 权重，07 §3.5），CI 镜像构建阶段只消费本地产物、`--no-index` 安装。
- VLM 独立权重包的许可准入与遥测面声明走 ADR-009；本 ADR 只定「默认不含」。
- ADR-004 选定实现语言与构建工具链后，回填具体 Dockerfile / 构建脚本形态。
- gated 权重（HF 实测 `ds4sd/docling-TableFormer`、`datalab-to/surya-ocr` 返回 401）必须在联网机用凭据预取，气隙内无法补下（07 §四 15）。

## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md)：

| 条目 | 验证手段 |
|---|---|
| NFR-OFF-1 | 断网构建 CI：构建阶段断网 + `--no-index` 安装，构建成功为过 |
| NFR-OFF-2 | 断网运行 + 抓包：断网环境启动镜像并解析，断言所有模型从本地目录加载、无外呼；故意删一个权重，断言快速失败且抓包零 DNS/SYN（07 §3.6 `offline-and-missing-models` 场景） |
| NFR-OFF-3 | 同一镜像对同一输入双次解析，输出规范化后等价（浮点字段除外） |
| NFR-OFF-4 | CI 产物检查：镜像附 SPDX SBOM 与第三方许可清单 |
| NFR-OFF-5 | 镜像标签策略检查：生产 tag 不可变、无 `latest`，tag + digest 双固定 |
| NFR-OFF-6 | 抓包断言：默认配置跑一遍解析，tcpdump 零外发；先用 `analytics-online-only` 场景验证脚本本身能抓到包，避免假阴性（07 §3.6） |
| NFR-AVL-6 | 离线 CI 环境：无外网、无 VLM 权重、无 GPU 下服务可启动，且 docx/xlsx/pptx/txt 原生格式解析通过 |
| 双架构（部署前提 §0） | `docker buildx` 产出 amd64 + arm64 两份产物，每架构跑同一组最小解析用例；arm64 结果入 CI 门禁——补 07 §五 的真机留白 |
| 系统二进制 | 交付清单核对：apt 包（含 `tesseract-ocr-LANG` 语言包）逐条有 arm64 来源；容器内 `tesseract --list-langs` / `gs --version` / `soffice --version` 断言可用 |

注入用例（最小集）：无 ToUnicode PDF、扫描版 PDF、跨页表 PDF、加密 PDF 各一份进离线冒烟集，断言分别命中出口四件套（NFR-AVL-7）与错误分类（NFR-AVL-8），且全程抓包零外联。
