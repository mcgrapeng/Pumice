# 17 · 把 MinerU 做成 Pumice 默认解析引擎（2026-12-25）

取证基线：`opendatalab/MinerU` master `c354f49`（2026-12-24T20:10:51Z，浅克隆到 `/tmp/mineru-src`），
另取 tag `mineru-3.2.3 / 3.3.1 / 3.4.0 / 3.4.5 / 4.0.12 / 4.1.0` 定点读源码；`myhloli/DocVortex`
`s schemas/middle-2.0.json`；GitHub API 与 HF / ModelScope / PyPI 元数据直查（2026-12-25）。
证据三档：**已核验**（一手原文逐字核过）/ **文档声称**（上游写了未实跑）/ **厂商自测**（利益相关方数字）。

## 一、结论摘要

| # | 结论 | 档位 |
|---|---|---|
| 1 | **「默认 MinerU」与 ADR-009 冲突，只能做成「默认路由 + 客户自备服务」**：代码许可是 `LicenseRef-MinerU-Open-Source-License`（PyPI `license_expression`），不在 `default_licenses` 任何一项里；`webui/LICENSE.md` 与主仓 LICENSE 逐字相同。Pumice 侧只发 HTTP（`mineru.py` 现状）时，交付物里没有 MinerU 组件，白名单不必改；一旦把 MinerU 服务打进镜像，必须走 exception 通道 + 控制台署名 | 已核验 |
| 2 | **权重侧的 AGPL 雷在 4.x 已经消失**：4.5 只用 `MinerU-4.5_models_torch/onnx`（HF `cardData.license=apache-2.0`、ModelScope `Apache License 2.0`，411.6 MB / 433.2 MB）与 `MinerU2.5-Pro-2605-1.2B`（HF+ModelScope 均 apache-2.0，2.31 GB）。`PDF-Extract-Kit-1.0`（AGPL-3.0）与 `MinerU2.5-2509-1.2B`（AGPL-3.0）**不在 4.5 的 `mineru/model/registry.py` 里** | 已核验 |
| 3 | **但 CPU / llama.cpp 默认路径的权重没有许可**：`jinzhenj/MinerU2.5-Pro-2605-1.2B-GGUF`（第三方上传，531 MB + 709 MB）HF tags 无 `license:*`、ModelScope `License: ""`。`model.vlm.engine=llama-cpp` 是 CPU 环境的自动选择 → **CPU 部署的默认 VLM 权重许可空缺** | 已核验 |
| 4 | **4.5 依赖闭包已无 PyMuPDF / doclayout_yolo / ultralytics**（PyPI `requires_dist` 逐项核过，vllm 只在 `full` extra）。`config/license-whitelist.json` 里「服务端依赖闭包含 PyMuPDF（AGPL）」与 `mineru.py:3-8` 的同款说法对 4.x 已过期 | 已核验 |
| 5 | **`mineru.py` 现在这份默认载荷对上游 3.2.3 根本不存在**：`effort` 与 `hybrid-engine` 在 `mineru-3.2.3-released` 全树 grep 为空；`effort` 与 `hybrid-engine` 是 **3.3.0** 才引入的（`mineru/cli/backend_options.py`、`validate_parse_effort`）。3.2.3 的 `hybrid-engine` 会被剥成 `engine` 交给 `mineru-vl-utils`，后者 `raise ValueError("Unsupported backend: engine")`。**「已对 3.2.3 联调通过」这条记录与上游 tag 矛盾**，实测实例几乎必然 ≥3.3 | 已核验（源码）+ 存疑（客户实例版本） |
| 6 | **4.1 起主 API Server 与 Router 都不暴露 `/file_parse`**；同步单文件形态独立成 `mineru-kit file-parse-server`（4.1.0 tag 首次出现 `mineru/kit/file_parse/`），只收 `multipart/form-data`、字段名 `file`（单数）、**拒绝未知与重复标量字段**、成功返回**二进制附件**（ZIP/DOCX/HTML）而非 JSON。现有 `_post_file` 的 `files={"files": ...}` + 9 个表单字段会直接 400 | 已核验 |
| 7 | **middle_json 换成 `docvortex.middle` 2.0，形状全变**：`pages[{page_idx, blocks[]}]`，**没有 `pdf_info`、没有 `page_size`、没有 `lines/spans` 三层嵌套**；文本是 `content: [InlineSpan]`；表格 HTML 是 `table.content[type=table_body].content` 字符串；bbox 恒为 `[0,1]`；页尺寸在 `extensions.docvortex_layout.pages[].width_pt/height_pt` | 已核验（`schemas/middle-2.0.json` + `docs/next/middle-json/current-medium.md`） |
| 8 | **4.5 默认开启页面矫正**，矫正页的 bbox 是矫正后坐标，回原文必须左乘 `extensions.mineru_source_transforms[str(page_idx)]` 的 3×3 逆矩阵；不处理则旋转/倾斜扫描件上的叠加框全错 | 已核验 |
| 9 | **API 没有逐页进度**：`progress` 只有 `completed/failed/total`（**文件数**，不是页数），全仓 grep 无 `page_progress`。Pumice 的逐页进度只能自己合成 | 已核验 |
| 10 | **CPU 成本量级**：上游自带 benchmark（4.0.12，19 页 basic/ocr）i7-12700 ONNX-CPU 97.1 s（≈5.1 s/页）；llama.cpp VLM 单页 standard 4 线程 66.8 s、advanced 4 线程 ≈119 s。Pumice 内核默认 `timeout_s=120`、`cpu_limit_seconds=180`（`kernel/runner.py:33`）**远低于**这个量级 | 厂商自测（上游仓内 JSON）+ 已核验（Pumice 侧常量） |

## 二、版本与发布节奏

| 项 | 值 | 出处 |
|---|---|---|
| stars / forks | 85,674 / 7,036（2026-12-25） | `gh api repos/opendatalab/MinerU` |
| created / pushed / archived | 2024-02-29 / 2026-12-24T22:43Z / false | 同上 |
| 仓库 license 字段 | `NOASSERTION`（LICENSE.md 3301 B） | 同上 |
| open issues | 仓库 API `open_issues_count=12`（含 PR）；`search is:issue is:open` = **11**，其中 2026-11-01 后新建仅 **4** | `gh api` + `search/issues` |
| 最新版本 | `mineru/version.py = 4.5.1`；PyPI `mineru==4.5.1`（`requires_python >=3.11,<3.15`） | 源码 + PyPI |
| 近 12 个月发布 | **79 个 stable + 6 个 prerelease**（2025-12-25→2026-12-25） | `gh api releases` 两页去重 |
| 月度分布 | 25-12:1 / 26-01:4 / 02:2 / 03:5 / 04:11 / 05:11 / 06:5 / 07:4 / 08:1 / 09:11 / 10:6 / 11:8 / 12:10 | 同上 |
| 近 30 天 commit | ≥100（`per_page=100` 截断，下界） | `gh api commits?since=2026-11-25` |
| 破坏性协议变更 | 4.0（入口/依赖组/配置）、**4.1（HTTP 协议，旧客户端与新服务端不可混用）**、4.5（模型包换代、页面矫正默认开） | `docs/en/reference/migration_4.md`、`migration_4_1.md`、`changelog.md` |
| tag 版本号偏移 | `mineru-3.2.3-released` 的 `version.py` 写 **3.2.2**；`mineru-3.4.5-released` 写 **3.4.4**（上游文档自认：「不能用版本字符串是否等于 3.4.5 识别格式」） | `git show <tag>:mineru/version.py`；`docs/next/middle-json/doclib-compatibility.md` |

**读法**：节奏是「每周 1–2 个补丁 + 每季度一次破坏性变更」。离线交付必须锁精确版本（`docker/global/Dockerfile` 装的是 `mineru[torch,webui]>=4.0,<5` **不锁版本**，官方文档自己提示「重建同一 tag 可能装到不同 4.x」）。

## 三、部署形态

| 形态 | 命令 / 入口 | 端口 | 需要 GPU | 证据 |
|---|---|---|---|---|
| API Server（异步 Tasks） | `mineru-kit api-server --host --port --tier auto\|flash\|basic\|standard\|advanced [--concurrency 1] [--task-timeout 3600] [--preload-models] [--api-key] [--retention-seconds 86400] [--upload-dir] [--url-timeout 60] [--allow-http-source] [--disable-image-analysis] [--vlm-*]` | 8000 | 否（CPU 可跑 basic/standard） | `mineru/kit/commands/api_server.py:16-100` |
| file-parse-server（同步单文件包装） | `mineru-kit file-parse-server --api-url http://127.0.0.1:8000 [--api-key] [--host 127.0.0.1] [--port 8003] [--state-dir $MINERU_HOME/file-parse] [--retention-seconds 86400]` | 8003 | 否（**自身不加载模型**，只代理上游） | `docs/en/usage/file_parse.md` |
| Router（多 worker / 多 GPU 入口） | `mineru-kit router --local-gpus auto\|none\|CSV --worker-tier --worker-concurrency 1 --upstream-url ... [--admin-api-key]` | 8002 | 取决于 worker | `mineru/kit/router/cli.py:22-56` |
| vlm-server（OpenAI 兼容推理，非解析 API） | `mineru-kit vlm-server --host --port` | 30000 | 是 | `docker/compose.yaml` |
| WebUI | `mineru-kit webui [--api-url] [--concurrency] [--max-pages]` | 7860 | 取决于后端 | `mineru/kit/commands/webui.py` |
| Docker | **无官方镜像**（Docker Hub `mineru/mineru` 404；`opendatalab` 命名空间只有 `labelu`）。自建：`docker/global/Dockerfile`（`vllm/vllm-openai:v0.35.0`，Python 3.14 + CUDA 13.2.1）、`docker/china/Dockerfile`（daocloud 镜像 + 阿里 pypi + ModelScope）；`docker/compose.yaml` 四个 profile（`webui/api/router/openai-server`），healthcheck `curl -f .../v1/health` | — | 官方 compose 全部 `deploy.resources.reservations.devices: nvidia` | `docker/*`、`docs/en/quick_start/docker_deployment.md` |
| 非 NVIDIA Docker | **官方明示 pending**（「Docker deployment for non-NVIDIA devices is pending an update」），CPU-only 客户只能原生安装（基础包含 ONNX Runtime + llama.cpp） | — | — | 同上 |

**档位与硬件自动推荐**（`docs/next/cli/mineru-kit-api-server.md`，已核验）：GPU → 上限 advanced（四档全开，请求默认 standard）；CPU ≥12 可用逻辑核 → standard；4–11 核 → basic；<4 核 → flash。CPU 不自动开 advanced。ONNX auto 选独显要求总显存四舍五入 ≥6 GB。基础包自动后端：Linux/Windows = ONNX + llama.cpp；装 `full` 且有加速器 = Torch + vLLM（Linux）/ LMDeploy（Windows）；macOS arm64 = Torch MPS + llama.cpp。

**资源与并发**（已核验）：`--concurrency`（默认 1）同时是解析名额与输入准备名额（`ExecutionStore.__init__` 两个同尺寸 `asyncio.Semaphore`）；`--task-timeout` 默认 3600 s，**从取得执行名额开始计**，不含上传/排队/预加载；Basic 档 GPU/MPS 默认两个处理窗口并行，CPU 不并行（`MINERU_MAX_CONCURRENT_WINDOWS=1` 可关）；规划口径「高吞吐本地部署至少 16 GB 内存，NVIDIA 8 GB 显存只是起点」。

**离线与权重预置**（已核验）：`MINERU_MODEL_SOURCE=local` → 只做 `verify_model_repo`，缺文件 `FileNotFoundError`（`_raise_not_ready`），**绝不回退下载**；`auto` 会 `requests.get` 探测 Hugging Face 可达性、失败回落 ModelScope（`mineru/model/download.py:212-228`）→ **必须显式设 `local`**。预置命令 `mineru-kit models download --tier basic|standard --small-backend onnx|torch --vlm-engine llama-cpp|vllm|lmdeploy|mlx --source huggingface|modelscope`（`--source local` 被拒）+ `models verify`（SHA-256）+ `models show`。4.5 与 4 代模型目录互不读取。`model.base_dir` / `MINERU_MODEL_BASE_DIR` 指定根目录。

**外呼面**（已核验）：
- 遥测只属 Doclib（`mineru/doclib/telemetry/*`），新装 enabled，`MINERU_TELEMETRY_DISABLED=1` 启动前禁用；**parser SDK / `mineru-kit parse` / V1 API Server 不使用**（`docs/next/telemetry-minimum.md`）。
- **但 `mineru-kit api-server` 会跑 CLI 更新检查**：`kit/commands/api_server.py:111` 的 `cli_update_check()` + `_base.py:31` 的 `start_update_check()`；`update_check.py:28 SOURCES={pypi, tuna}`；`enabled=auto` 仅在 **stdin+stderr 都是 tty 且非 CI** 时启用，长驻服务只在启动时查一次、不轮询。容器里默认不触发，但**必须显式设 `MINERU_UPDATE_CHECK_ENABLED=false`**。
- URL 输入源：仅公网单播、默认 HTTPS（`--allow-http-source` 放行 HTTP）、60 s 超时、默认 200 MiB、忽略 `HTTP(S)_PROXY`、拒绝重定向 → **Pumice 只能走上传，不能把内网对象存储地址当 `url` 传**。
- `/docs`、`/redoc` 资源本地化（`fastapi-offline` 依赖；ReDoc logo 换成 data URI，`api_server.py:2098`）。
- **陷阱**：`mineru/parser/api_client.py:125 DEFAULT_API_URL = "https://mineru.net/api"`、`kit/common.py:101` 同款——SDK/CLI 的默认远端是官方云。Pumice 绝不能裸用 `MinerUApiParser()`。

**吞吐数字**（全部 **厂商自测**，来自上游仓 `docs/archive/performance/benchmarks/*.json`，MinerU 4.0.12，`demo1+demo2` 合并 19 页，`tier=basic`、`parse_mode=ocr`，含模型初始化）：

| 机器 | 后端 | 19 页 basic | 折算 |
|---|---|---|---|
| i7-12700（20 线程） | ONNX CPU，线程 4/1 | 96.0 / 98.1 s，均值 **97.1 s** | ≈5.1 s/页 |
| 同机 NVIDIA（Vulkan） | ONNX GPU | 50.5 / 48.8 s，均值 49.7 s（1.95×） | ≈2.6 s/页 |
| 同机 Intel UHD 770 | ONNX WebGPU | 21.1 / 20.9 s，但 `valid_document: false` → 上游自己标无效 | — |
| Ultra 5 225H（14 线程） | ONNX CPU | 133.5 / 153.1 s，均值 143.3 s | ≈7.5 s/页 |
| 同上 | ONNX WebGPU | 96.2 / 93.4 s，均值 94.8 s（1.51×） | ≈5.0 s/页 |

VLM 档（llama.cpp，**单页**、ONNX 小模型跑 CPU）：Ultra 5 225H `tier=standard` 4 线程 66.8 s / 8 线程 59.5 s / 12 线程 58.9 s；`tier=advanced` 4 线程 118.7–120.3 s；RTX 3060 Ti Vulkan `advanced` 26.6 s（`GGML_VK_SERIALIZE_SUBMISSIONS` 开则 35.1 s）。`mineru-llama-cpp` README 另称 macOS arm64 Metal 7.3 s/页 vs CPU 47.1 s/页、Windows CPU 241.5 s/页（**文档声称**）。模型卡称 vLLM async engine 单 A100 2.12 fps（**厂商自测**）。精度：README 4.5 称 standard 在 OmniDocBench 1.6 = 95.71、Real5 95.07、Wild 91.85，basic = 93.07（**厂商自测**，不得当客观结论）。

## 四、许可逐条

| 对象 | SPDX / 表述 | 出处 | 档位 |
|---|---|---|---|
| `opendatalab/MinerU` 代码 | `LicenseRef-MinerU-Open-Source-License` = Apache-2.0 + 4 节附加条款 | `LICENSE.md`（3301 B）；PyPI `license_expression` | 已核验 |
| 附加条款 1 | 商业可用免单独授权；但**合并口径** MAU > 1 亿 **或** 月总收入 > USD 2000 万，须先取得单独商业授权 | LICENSE.md §1 | 已核验 |
| 附加条款 2（署名） | 「如果您基于 MinerU 向第三方提供在线服务，您必须在相关产品或服务的操作界面，或对外公开文档的显著位置，清晰明确地标明其使用了 MinerU」 | LICENSE.md §2 中英并列 | 已核验 |
| 附加条款 3 | 需授权而未取得、或未履行署名义务 → **许可及全部权利自动终止，无需通知** | LICENSE.md §3 | 已核验 |
| 附加条款 4 | 「关联方」= 直接/间接控制、受控或共同控制；「控制」含股权、表决权、合同安排 | LICENSE.md §4 | 已核验 |
| `webui/LICENSE.md`（`mineru-webui` 4.5.1） | 与主仓 LICENSE **逐字相同**；PyPI 同为 `LicenseRef-MinerU-Open-Source-License` | 两文件对比 + PyPI | 已核验 |
| `MinerU-4.5_models_torch`（411.6 MB，15 文件） | HF `cardData.license: apache-2.0`；ModelScope `License: Apache License 2.0`。**仓内无 LICENSE 文件**（tree 只有 README.md + manifest.json + 权重） | HF API / tree、ModelScope API | 已核验（元数据） |
| `MinerU-4.5_models_onnx`（433.2 MB，15 文件） | 同上 | 同上 | 已核验（元数据） |
| `MinerU2.5-Pro-2605-1.2B`（1.156 B BF16，2,312,126,640 B） | HF `cardData.license: apache-2.0` + tag `license:apache-2.0`；ModelScope `License: apache-2.0`；**仓内无 LICENSE 文件** | HF API / tree、ModelScope API | 已核验（元数据） |
| `MinerU2.5-Pro-2604-1.2B` | HF `cardData.license: apache-2.0`（本轮核到元数据；仓内同样无 LICENSE 文件）。licenses.md §八「未核」项可降级为「元数据已核、无许可原文」 | HF API | 已核验（元数据） |
| `MinerU2.5-2509-1.2B`（旧 2.5 代） | **AGPL-3.0**（HF tags + cardData）；4.5 不再引用 | HF API | 已核验 |
| `PDF-Extract-Kit-1.0` | **AGPL-3.0**（README 末尾 `license: agpl-3.0`）；4.5 不再引用 | HF raw README | 已核验 |
| `jinzhenj/MinerU2.5-Pro-2605-1.2B-GGUF`（531 MB + 709 MB） | **无任何许可元数据**（HF tags 无 `license:*`，ModelScope `License: ""`），第三方上传者 | HF API、ModelScope API | 已核验 |
| 4.5 权重内含组件 | PP-DocLayoutV4、PP-OCRv6 Tiny/Small Det + Small Rec、PP-OCRv4 Seal Det、UNet、LynxTSR（eyes_splitter/head）、PP-FormulaNet Plus-M Lite R4 | `mineru/model/registry.py`、`docs/next/model-assets.md` | 已核验 |
| LynxTSR 表格代码与权重来源 | `mineru/model/table/rec/lynxtsr/NOTICE`：backbone/neck 源自 SLANet+（PaddleOCR, Apache-2.0）；LynxOCR 网络与字母表是 PP-OCRv6（PaddlePaddle, Apache-2.0，权重未改、图重建）；`teds.py` 源自 PubTabNet（IBM, Apache-2.0） | NOTICE 原文 | 已核验 |
| 上游组件仓 | `Torvexlabs/LynxTSR` Apache-2.0（10★，pushed 2026-12-24）；`RapidAI/RapidDoc` Apache-2.0；`RapidAI/TableStructureRec` Apache-2.0（963★，pushed 2025-08）；`PaddlePaddle/PaddleOCR` Apache-2.0（94,950★） | `gh api repos/*` + LICENSE 原文 | 已核验 |
| 4.5.1 依赖闭包 | 基础依赖逐项核过：**无 PyMuPDF / doclayout_yolo / ultralytics**；`vllm>=0.35,<0.36` 仅 `full` extra（Linux）、`lmdeploy` 仅 `full`（Windows）；`docvortex>=0.9.2,<0.10`、`mineru-vl-utils`（Apache-2.0）、`mineru-llama-cpp`（MIT）、`fastapi-offline`（MIT）、`mineru-magika`（Apache-2.0）、`onnxruntime` / `onnxruntime-ep-webgpu`（MIT） | PyPI `requires_dist` + 各包 `license_expression` | 已核验 |
| DocVortex 0.9.2 | PyPI `MIT AND Apache-2.0 AND BSD-3-Clause`；deps 逐个核过全 permissive（pypptx-with-oxml / resvg_py / ziamath / latex2mathml / pylatexenc / nh3 / fonttools MIT，olefile BSD，mammoth BSD-2，pypdf BSD-3，pypdfium2 BSD-3+Apache-2.0+CC-BY-4.0，lxml BSD-3，bs4 MIT，reportlab BSD）；**唯一空洞：`mathml2omml==0.0.2` PyPI 无许可元数据**（上游 `amedama41/mathml2omml` 仓标 MIT，12★，2019 年后未动） | PyPI + `gh api` | 已核验（`mathml2omml` 为待核） |
| 遥测 | Doclib 新装默认 enabled，`MINERU_TELEMETRY_DISABLED=1` 启动前禁用（不改写持久化偏好）；endpoint 代码内置不可配置；不发送正文/文件名/路径/API Key/traceback | `docs/next/telemetry-minimum.md` | 已核验 |
| CLI 更新检查 | `MINERU_UPDATE_CHECK_ENABLED=false` 全关；`auto` 仅 tty+非 CI；缓存 24 h；失败退避 1/2/4/6 h | `mineru/utils/update_check.py:295-352` | 已核验 |

**署名条款的适用边界（法务待复核，本轮只给事实）**：条款 2 的触发条件是「基于 MinerU 向第三方提供在线服务」。三种部署形态的定性不同——(a) 客户自建 MinerU、Pumice 只发 HTTP：Pumice 交付物不含 MinerU，但 Pumice 的操作台是「基于 MinerU 的服务界面」，稳妥做法仍是在控制台与公开文档标注；(b) Pumice 镜像内置 MinerU 服务：Pumice 是分发方，署名义务与自动终止风险直接落在 Pumice；(c) 客户内部使用、不对外提供服务：条款 2 字面不触发。条款 1 的门槛按「你及关联方合并口径」计，与客户规模无关。

## 五、契约对照（3.2.3/3.3 实测形态 vs 4.5.1 现行）

### 5.1 端点与请求

| 面 | 3.2.3（`mineru/cli/fast_api.py:1224`） | 4.0.12（`mineru/parser/task_api.py`） | 4.5.1（`docs/en/usage/tasks.md` / `file_parse.md`） |
|---|---|---|---|
| 同步单文件 | `POST /file_parse`（multipart，字段 `files`） | `POST /v1/file_parse`（**参数走 query**：`tier/ocr_mode/page_range/output_formats/filename/sha256sum` + `response_format` + `wait_timeout` 1–3600；multipart 字段 `files`；或 `application/json` / `application/octet-stream`） | **主 Server 与 Router 都不暴露**；独立 `mineru-kit file-parse-server` 的 `POST /v1/file_parse`，**只收 multipart**，字段白名单 `{file, request_id, wait_timeout, tier, ocr_mode, page_range, output_formats}`，未知/重复标量字段 400，`include_model_output` 传了即 400 |
| 异步 | `POST /tasks`（202）+ `GET /tasks/{id}` + `GET /tasks/{id}/result` | `POST /v1/tasks`（JSON 或 multipart）+ `GET` + `DELETE /v1/tasks/{id}` + `GET /v1/tasks/{id}/result?response_format=json\|zip`；另有旧 `/v1/uploads` + `/v1/parse/jobs` | `POST /v1/tasks`（**只收 `application/json`** 清单，1–100 文件）+ `PUT files[].upload.url` + `GET /v1/tasks/{id}` + `POST /v1/tasks/{id}/cancel`；`/v1/uploads`、`/v1/parse/jobs` 已 404；无列表、无公开 DELETE |
| 成功响应体 | JSON：`{task_id,status,backend,version,results:{<stem>:{md_content,middle_json,…}}}`，`middle_json` 是**字符串** | JSON：`files[].content.{markdown,middle_json,structured_content}`，`middle_json` 是**对象**；或 ZIP | Tasks：`files[].result_url`（每文件一个，无父级 URL）；file-parse：200 = **原始附件字节**（`report.zip` / `.docx` / `.html`），带 `Content-Disposition`/`X-Request-ID`/`X-Task-ID`；202 = `StatusResponse` + `Location` + `Retry-After: 2` |
| 质量档位参数 | `backend`（3.2.3 默认 `hybrid-auto-engine`；3.3+ `pipeline/vlm-engine/hybrid-engine/vlm-http-client/hybrid-http-client`，旧名走 `LEGACY_BACKEND_ALIASES`）+ `effort`（**3.3.0 引入**，`medium/high`，默认 `medium`） | `tier`（`flash/basic/standard/advanced`，可空） | `tier`（同上；省略按 `standard→basic→flash→advanced` 选，显式不支持则 400 不改档；原生文档恒 flash） |
| OCR 开关 | `parse_method`（`auto/txt/ocr`） | `ocr_mode` | `ocr_mode` |
| 语言 | `lang_list`（数组，默认 `["ch"]`） | **已移除** | **已移除**（4.5 全树 grep 无 `lang_list`） |
| 功能开关 | `formula_enable` / `table_enable` / `image_analysis`（默认 True）/ `return_md` / `return_middle_json`（默认 **False**）/ `return_model_output` / `return_content_list` / `return_images` / `response_format_zip` / `return_original_file` / `client_side_output_generation` | `output_formats` ∈ `{markdown, middle_json, structured_content, zip}` | `output_formats` ∈ `{default, docx, html, latex}`（`default` = ZIP：`markdown.md` + `middle_json.json` + `structured_content.json` + `images/`；分页时附 `pagination/source.pdf` + `pagination/plan.json`） |
| 页范围 | `start_page_id` / `end_page_id`（**0 基、闭区间**） | `page_range`（**1 基**字符串） | `page_range`（**1 基**：`5` / `1-5` / `1-3,7,10-12` / `all` / `r1` / `r5-r1`；支持离散集合；倒序报错 `page_range_invalid`；可按文件覆盖） |
| 体积上限 | 无 | `MAX_TASK_FILE_BYTES = 200 MiB`（413 `file_too_large`） | 直接上传无固定上限（`/v1/usage.limits.max_file_size_bytes=null`）；URL 源默认 200 MiB |
| 幂等 / 恢复 | 无 | `sha256sum` 命中缓存可跳过上传 | file-parse：`request_id` + 指纹（文件名+size+sha256+归一化选项）复用同一任务，冲突 409 `request_id_conflict`，`wait_timeout` 不参与身份；Tasks：创建**不自动重放**，未知结果留 `submission_unknown` |
| 取消 | 无 | `DELETE /v1/tasks/{id}` | Tasks `POST /v1/tasks/{id}/cancel`（终态再取消 409）；**file-parse 包装层无取消端点**，要取消得直连上游；客户端断连/等待超时**不取消**上游工作 |
| 上传链接有效期 | — | — | 创建后 3600 s，轮询不续期；过期 410 `upload_expired`，需新建任务 |
| 保留期 | 24 h 任务保留 | — | `--retention-seconds` / `MINERU_API_RETENTION_SECONDS`，默认 86400，每 300 s 扫描；**任务与产物索引在内存，重启不保证恢复** |
| 能力发现 | `GET /health`（`{status,version,protocol_version,queued_tasks,processing_tasks,…,max_concurrent_requests,processing_window_size}`） | `/v1/health`、`/v1/tiers`、`/v1/models`、`/v1/usage` | 同 4.0，但 `features` 改为 `{task_output_formats, sources}`，新增 `runtime.device`（`cpu/gpu`，未选型时省略）；`/v1/tiers` 只描述 PDF/图片档位 |
| 认证 | 无 | `--api-key` Bearer | `--api-key` Bearer（`invalid_api_key` 401）；Router 另有独立 `--admin-api-key`（不设则管理端点 404） |
| 多租户 | 无 | 无 | **API Server `owner_scope = "local"`（`task_backend.py:36`）——无租户隔离**；Router 按 `Authorization` 的 sha256 派生 `owner_scope`（`kit/router/app.py:49-54`），仅在 Router 层隔离 |
| 背压 | `_request_semaphore`（`max_concurrent_requests`，macOS 固定 1） | 同 4.5 | `--concurrency`（默认 1）；**Python 实现不发 429、不承诺每分钟配额、无 `X-RateLimit-*`**；队列在内存无界 |

### 5.2 middle_json 形状

| 字段 | 3.2.3 / 3.4.5 | 4.5.1（`docvortex.middle` 2.0） |
|---|---|---|
| 顶层 | `{"pdf_info":[…], "_backend":"hybrid", "_ocr_enable":…, "_vlm_ocr_enable":…, "_version_name":…}` | `{"schema":"docvortex.middle","schema_version":"2.0","metadata":{"file_suffix","producer":{"name","version"},"document"?},"extensions":{…},"is_full_document":bool,"pages":[…]}`（`schema`/`schema_version`/`metadata`/`pages`/`is_full_document` 必填） |
| 页 | `{"preproc_blocks":[…], "para_blocks":[…], "discarded_blocks":[…], "page_size":[w,h], "page_idx":i}` | `{"page_idx":i, "blocks":[…]}`（**只有这两个键**；`additionalProperties:false`） |
| 块类型 | `type` 字符串（`text/table/image/chart/code/list/index/…`），视觉父块用 `blocks[]` 装 `table_body` 等 | 16 个顶层 discriminator：`aside_text, chart, code, doc_title, equation, footer, header, image, index, list, page_footnote, page_number, paragraph_title, ref_text, table, text`；视觉父块 `content` 只能是 `{table_body, table_caption, table_footnote}` 之类 |
| 文本 | `lines[].spans[].content`（三层嵌套） | `content: [InlineSpan]`，span 类型 `text`（`content` + `styles` ∈ bold/italic/underline/emphasis/strikethrough/superscript/subscript）/ `equation_inline` / `code_inline` / `hyperlink`（`url` + 子 span，禁嵌套） |
| 表格 | `blocks[type=table_body].lines[].spans[].html`（**三层**） | `block.content[type=table_body].content` = **字符串**（安全 HTML 或空间投影文本；样式用 `strong/em/u/s/sup/sub`）；另有 `image_base64/image_path/image_url` |
| 坐标 | 块与 span 的 `bbox` 是**绝对点值**（`MagicModel.cal_real_bbox` 把归一化值乘页宽高取整），`page_size` 为 pdfium 点值 | 顶层块 bbox 恒为 `[0,1]` 归一化（PDF/OFD 必填，其它格式可省）；页尺寸在 `extensions.docvortex_layout.pages[{page_idx,width_pt,height_pt,image_rotations}]`（整数点，四舍五入、.5 进位） |
| 标题层级 | `type=title` + `level`（`doc_title`→1，`paragraph_title`→2） | `doc_title.level=1`、`paragraph_title.level=2..6`（必填） |
| 跨页 | 无显式标记（靠 `cross_page_table_merge` 后处理） | 顶层 `text/ref_text/list/table` 可带 `continues_prev`；`table.continues_prev=true` 指向**紧邻上一页**的最近顶层表格；标记只确认关系，不保证内容已合并 |
| 矫正页 | 无 | `extensions.mineru_source_transforms{"<page_idx>": [[3×3]]}`；把四角左乘矩阵再除以第三分量得原页归一化坐标 |
| 段内小图 | 无 | 正文可含 `[IMG-1]` 形态 `HyperlinkSpan`，`url`/`anchor` 配对（`#mineru-inline-p5-img-1`），编号每页从 1 重启 |
| 严格性 | 宽松 | Pydantic `extra="forbid"`；读取必须匹配 `schema`+`schema_version`；旧 `pdf_info` 只有 Doclib 缓存读取器（`mineru/backend/postprocess/legacy_schema_adapter.py`）兼容 |

### 5.3 错误码（4.5.1）

| HTTP | code | Pumice 侧应映射 |
|---|---|---|
| 400 | `invalid_request`、`page_range_invalid`、`upload_size_mismatch`、`file_hash_mismatch`、`upload_interrupted`、`unsupported_output_format` | 插件/请求构造问题——**不要静默降级**，要报错并记 warning |
| 401 / 403 | `invalid_api_key`、`feature_requires_api_key` | 部署问题 → `unsupported`（让路由降级）+ 熔断 |
| 404 / 409 / 410 | `task_not_found`、`upload_not_found`；`task_already_terminal`、`file_already_terminal`、`result_not_ready`、`task_not_created`；`upload_expired` | 状态机问题；`upload_expired` 需重建任务 |
| 413 | `file_too_large` | `too_large` |
| 503 | `quality_tier_unavailable`、`server_shutting_down`、`model_preload_dependency_missing/files_missing/device_unavailable/failed`、`engine_dead`、`engine_unavailable`、`task_timeout` | `unsupported`（降级到 `pdf-inspector`）+ 熔断；**`engine_dead` 与 `task_timeout` 会锁存**（`require_ready` 之后一直 503，`_fail_timeout` 把同批其它任务标 `worker_restarted`），必须重启服务 |
| 200 快照内 `files[].error` | `file_encrypted`（PDFium `FPDF_ERR_PASSWORD`）、`file_corrupted`（`FPDF_ERR_FORMAT` / 抽页失败）、`resource_limit`、`file_type_unsupported`、`parse_failed`、`parse_empty`、`parse_page_remap_failed` | `encrypted` / `corrupt` / `too_large` / `unsupported` / `empty`；**HTTP 200 不代表解析成功，必须逐文件查 status 与 error** |
| file-parse 包装层 | 400 `invalid_request`/`upload_interrupted`；404 `request_not_found`；408 `upload_receive_timeout`；409 `request_id_conflict`/`result_not_ready`/`task_not_created`；410 `upload_expired`；415 `unsupported_media_type`；500 `storage_error`；502 `submission_unknown`/`upstream_unreachable`/`upstream_protocol_error`/`invalid_result`/上游码 | 同上；`submission_unknown` 不自动重放 |

## 六、已知缺陷与 issue 画像

| 类别 | 现象 | issue / 出处 | 状态 |
|---|---|---|---|
| 表格·合并单元格 | standard/advanced（VLM 管线）丢表头前的合并信息行，basic 正常 | **#5554** | open |
| 表格·伪合并 | 用颜色标注的合并单元格识别不了 | **#5788** | open |
| 表格·无边框 | 无框表格对应关系可优化 | **#5787** | open |
| 表格·Excel | Excel 表格列错位 | **#5715** | open |
| 表格·退化 | 4.4.6 advanced 在密集表页返回退化表（`rowspan=465`，约 96% 空单元格），standard 与 4.2.3 正常 | #5882 | closed |
| 表格·分隔符 | VLM 档多行单元格无空格/`<br>` 拼接（`0x20660x344a`） | #5817、#5803、#5833 | closed |
| 表格·截断串格 | 纯文本 OTSL 模式遇到 `30<H≤60` 识成 `30≤15` | #5821 | closed |
| 表格·上下标 | 表头同时含上下标的数学符号丢下标（`f_t^b`→`f^b`） | #5822 | closed |
| 表格·丢组/丢行 | 两组表格丢右侧一组；表格丢最后一行 | #5824、#5716 | closed |
| 表格·嵌套表头 | basic 档嵌套表头（跨行/跨列）文本被拆散或错位 | #5621 | closed |
| 表格·误判 | 装饰竖线+横线使纯文字区被误判为表格（4.0.12 还会整行静默丢字） | #5805 | closed |
| 表格·标题归属 | 连续多表格章节，表格标题被挂到上一个表格 | #5909 | closed |
| 跨页表格 | 未做单元格合并；页界行丢左侧键列/合并相邻行；换行单元格被拆成两行 | #5474、#5417、#5418 | closed |
| 图片表格 | 单元格内多行被合并成单行；复杂表格丢整列且排版错乱 | #5386 | closed |
| 公式 | 公式解析错误（两例未结）；`\left…\right` 内 `\rightarrow` 被后处理破坏；pipeline 丢化学式下标 | **#5574**、**#5266**、#5852、#5540 | open / closed |
| 公式·OCR | 中文扫描件里行内数字/单位被加错符号 | #5790 | closed |
| 多栏 / 阅读顺序 | OFD 同行文本块输出顺序错乱；basic 档页顶标题的阅读序排在正文之后 | #5666、#5628 | closed |
| 旋转 / 倾斜 | 旋转图片识别效果不好；斜体（sheared font）被当旋转水印丢弃后再 OCR；PDF 旋转属性下可视化框位置不准 | #5123、#5731、#704 | closed |
| 竖排 | 竖排古籍整页静默失败 + 整段复读 | #5619 | closed |
| 文本层被覆盖 | born-digital PDF 正确的文本层被模型输出静默替换 | #5705 | closed |
| 静默丢内容 | advanced 档缺 `lines` 的文本块整块丢弃（4.0.0–4.0.5 回归）；首字下沉丢首字母；行末连字符映射成 U+FFFE 静默输出坏文本 | #5565、#5635、#5636 | closed |
| 中文 / 繁体 | VLM 把「閨」识成「閏/閩/閻」；basic 档低清繁体页输出简体 | #5767、#5766 | closed |
| 多语言 | 阿拉伯文提取顺序不符语言顺序；阿拉伯语识别结果与原文对不上 | **#2551**、**#1367** | open |
| 编码 | VLM 输出在 UTF-8 多字节中间被截断 → 整个处理窗口（整份文档）失败 | #5604 | closed |
| 重复生成 | 图形类内容（地图标注/心电图）陷入重复生成，单页膨胀 7 倍 / 30 万字节 | #5671、#5728 | closed |
| 超大 / 长文档 | 104 页 PDF 进度 100% 后失败；长文档崩溃；tensor 展开超限；RSS 跨文档无界增长直到 OOM；海光 K100AI 解析一定量后 OOM | #5324、#5488、#4376、#5313、#5773 | closed |
| 加密 / 损坏 | **有明确错误码**：`FPDF_ERR_PASSWORD`→`file_encrypted`、`FPDF_ERR_FORMAT`/抽页失败→`file_corrupted`；未检索到相关 issue | `mineru/parser/mineru_parser.py:288-303` | 已核验 |
| 服务可用性 | router 报 503 而 api 节点正常；运行时崩溃但 `/health` 正常；remote 任何 `page_range` 都落 `page_range_invalid`/`parse_page_remap_failed` | #5820、#5268、#5823 | closed |
| 平台 | Windows DML 在 RTX A5500 上 `nvlddmkm.sys` 0xD1 崩溃（4.2+）；NVIDIA GB10/Blackwell 不兼容 | #5786、#4374、#4350 | closed |

**画像读法**：表格与公式是持续 inflow 的缺陷面（近 3 个月 15+ 条），且**同一缺陷在 basic 与 standard/advanced 表现相反**（#5554、#5766、#5767）——选档不是「越高越好」，Pumice 的默认档位要按样本实测决定，不能照抄上游推荐。「成功但内容错/静默丢字」类（#5565、#5635、#5636、#5705、#5805）是 X4 的 MinerU 侧证据：出口断言必须自建。

## 七、MinerU 自带前端可借鉴的交互

| 交互 | 源码路径 | 可借鉴点 |
|---|---|---|
| 结果 ↔ 原文双向溯源 | `webui/mineru_webui/artifacts.py:232 _add_trace_preview`（注入 `layoutRegions` = `docvortex.visualization.collect_layout_regions` + `gradio_trace_html.js`）；`resources/gradio_trace.js`（114 行，父页面协调）；`resources/gradio_trace_html.js`（273 行，结果 iframe 内） | `data-docvortex-trace-id` + `data-docvortex-sources`（`{page_idx, block_index, child_path, bbox}`）承载身份；`sourceKey = JSON.stringify([page_idx, block_index, child_path])` 区分合并正文里的多个同页来源；`postMessage` 通道带 `documentId`/`sourceId` 双重校验；点原文高亮正文、点正文回原文；`--trace-color` 按块类型上色 |
| 版面标注开关 | `resources/pdf_preview/trace.mjs`（`#trace-toggle`、`aria-pressed`、SVG `mineru-merge-layer` 画跨页合并连线） | 标注层用独立 SVG 覆盖滚动视口，**不随 PDF 缩放改变笔画粗细**；跨页线段可穿过页面边界 |
| 跨页块的「来源页」切换 | `resources/gradio_trace_html.js`（`.mineru-trace-pages` 固定导航，按 `entry.sources[].page_idx` 生成按钮，`aria-pressed`） | 合并后的段落/表格需要显式告知「这段来自哪几页」，并允许切页 |
| 滚动动效 | `resources/pdf_preview/preview_scroll.js`（`createMineruPreviewScroll`，`duration = min(360, 190 + 80*sqrt(distance/clientHeight))`，smoothstep，`prefers-reduced-motion` 直接 instant） | 两个隔离预览共用一条曲线；用户接管时 `cancel()` 返回「是否打断了未完成的动画」，避免把视口拉回 |
| 解析阶段条 | `webui/mineru_webui/status.py`（8 步 `prepare/check/submit/queue/process/download/outputs/done`，单调时钟，`data-mineru-phase-id`/`data-mineru-status-seq`）+ `resources/gradio_status_timer.js` | 阶段是**固定序列 + 服务端耗时只更新数值不重启动画**；排队与处理分开计时 |
| 档位选择器 | `resources/gradio_tier.js`（288 行）+ `gradio_tier.html/css` | 胶囊 + 轨道 + 圆点，星点数按档位 `{flash:0, basic:4, standard:8, advanced:12}`；提交值夹紧到**服务实际开放的档位**；原生文档锁定 flash 并显示设备 tooltip |
| 页范围双滑块 | `resources/gradio_page_range.js`（111 行）+ `gradio_page_range_model.js` | 纯前端状态转换，不逐次向服务端发拖动请求；错误文本一律 `escapeHtml`；`maxPages` 夹紧 |
| Office 预览隔离 | `webui/frontend/viewer.jsx` + `viewer.html` | 严格 CSP（`default-src 'none'`）+ sandbox iframe + 同源文件校验；`@exav/viewer` 0.0.3 + `@silurus/ooxml` |
| 目录（TOC） | `resources/gradio_outline.js/css` + `artifacts.py:309 _add_outline_preview` | 标题锚点 + `data-mineru-outline-label` 纯文本标签，公式替换为 `data-docvortex-latex` |
| 离线预览资产 | `resources/render`（MathJax 4.1.2 + NewCM 字体 Apache-2.0、Prism、Mermaid，16 MB）、`resources/office_preview`（21 MB）、`resources/pdf_preview/vendor/pdfjs`（6.2 MB，**含 `cmaps/`、`standard_fonts/`、`wasm/` 及各自 LICENSE**） | 直接对应 14 号文档查出的「pdf.js cmaps/standard_fonts/wasm 一个都没进产物」——MinerU 已经把离线资产与许可文件一起vendored，可照抄清单 |
| 粘贴/拖拽上传 | `resources/gradio_upload.js/html`（含 `gradio_upload.LICENSE`） | 剪贴板贴文件/图片 |

## 八、与现有 `src/pumice/plugins/mineru.py` 的差异清单

| # | 位置 | 现状 | 4.5.1 事实 | 要改什么 |
|---|---|---|---|---|
| D1 | `:55 DEFAULT_SERVICE_URL`、`:519 local_service=("127.0.0.1:8000",)` | `http://127.0.0.1:8000/file_parse`，端口写死 | 主 Server 无 `/file_parse`；同步形态在 file-parse-server（默认 8003） | 基址改为「服务根 + 协议探测」；`local_service` 不能写死端口（气隙门禁按它放行本机 IPC） |
| D2 | `:100-128 _data()` | 9 个表单字段：`lang_list`、`backend`、`effort`、`parse_method`、`return_middle_json`、`return_md`、`formula_enable`、`table_enable`、`image_analysis` | 4.x 只认 `tier` / `ocr_mode` / `page_range` / `output_formats` / `wait_timeout` / `request_id`；**其余 8 个字段全部不存在**，file-parse-server 对未知字段直接 400 | 重写为 `{tier, ocr_mode, page_range, output_formats, request_id, wait_timeout}`；`effort=high` 的语义迁到 `tier=standard`（`tier.py:12 _EFFORT_BY_TIER`：`basic→medium`、`standard→high`、`advanced→xhigh`） |
| D3 | `:126-127` `start_page_id` / `end_page_id`、`:453-467 _page_span` | 0 基闭区间；目标页不连续时只能取 min..max（多解析中间页） | `page_range` 是 **1 基**字符串，**支持离散集合** `1-3,7,10-12` 与 `r1`/`all` | 0 基 → 1 基（`+1`）；用 `format_page_range` 生成离散表达式，**去掉「只能连续区间」的限制**（顺带修掉多算页的浪费）；空 → 省略（不要传空串，客户端 SDK 4.4 专门修过「不再发空 page_range」） |
| D4 | `:135-165 _post_file` | `files={"files": (name, data, mime)}` + `response.json()` | file-parse 字段名是 `file`（单数）；成功返回**二进制附件** | 字段改名；响应按 `Content-Type` 分支：`application/zip` → 流式读 ZIP 成员 `middle_json.json`；202 → 走 `status_url`/`result_url` 轮询（`Retry-After: 2`） |
| D5 | `:167-192 _extract_middle_json` | 在 `results[<文件stem>]` 里找**字符串** `middle_json`，兼容顶层 | 3.x 才有 `results`（键是 stem）；4.x 是 ZIP 成员或 `files[].content.middle_json`（**对象**） | 删掉 `results` 分支；新增 ZIP / Tasks 两条取法；保留 3.x 分支仅作旧实例兼容 |
| D6 | `:194-222 _load_middle_json`、`:73 DEFAULT_MAX_MIDDLE_JSON_BYTES` | `json.loads(str)`，50 MB 上限 | 4.x 已是对象；大结果走 ZIP（可能远大于 50 MB） | 上限改为卡**响应/ZIP 字节数**（建议按 NFR-LIM-11 留 2 GB 余量），ZIP 读取必须流式（`zipfile` 逐成员，不整包进内存）；`:487 middle.get("pdf_info")` 改为 `middle["pages"]` |
| D7 | `:224-253 _iter_spans` / `_iter_lines`、`:255-279 _block_text` | 下钻 `lines[].spans[].content` | 三层嵌套**不存在**；文本是 `content: [InlineSpan]` | 改为遍历 InlineSpan：`text`（拼 `content`，`styles` 映射为标记）、`equation_inline`（LaTeX）、`code_inline`、`hyperlink`（`url` + 子 span） |
| D8 | `:281-321 _table_html` | 依次找 `span.html` → `block.html` → `block.csv`（CSV 兜底拼 `<table>`） | 表格 HTML = `block.content[type=table_body].content` **字符串**；无 csv；`table_caption`/`table_footnote` 是兄弟块 | 改成读 `table_body.content`；**保留** `span.html` 分支给 3.x；caption/footnote 单独产出（可作 `TableBlock` 旁的 TextBlock，`content_origin` 用 `table` 之外的值需谨慎——schema 只允许 12 值，caption 归 `body` 或 `footnote`）；`continues_prev=true` 时**不要**在 Pumice 侧再合并（上游已给标记，合并语义在 DocVortex `merge_table_content()`） |
| D9 | `:323-339 _page_size` | 读 `page["page_size"]` | PageInfo 只有 `page_idx` + `blocks` | 改读 `extensions.docvortex_layout.pages[i].width_pt/height_pt`（整数点）；缺失时按 bbox 已归一化处理（不再需要页尺寸做换算） |
| D10 | `:341-370 _block_bbox` | `max(x0,y0,x1,y1) > 1.0` 判绝对值再除页尺寸 | 2.0 恒 `[0,1]`；**矫正页坐标是矫正后的** | 去掉启发式（或仅留给 3.x 分支）；**新增 `extensions.mineru_source_transforms` 逆变换**：四角左乘矩阵 → 除以第三分量 → 取外接框 → 裁到页内；`MINERU_MODEL_PAGE_RECTIFICATION=false` 可关矫正（`mineru/config.py:624`） |
| D11 | `:372-431 _page_blocks` | 先收 `para_blocks` 再收 `preproc_blocks`，只对表格 HTML 去重 | 2.0 只有一个 `blocks`；**且 3.x 的 `para_blocks` 就是 `preproc_blocks` 的 deepcopy**（`build_para_blocks_from_preproc`），上游自己的兼容适配器只读 `preproc_blocks`（`legacy_schema_adapter.py:104-106`） | 2.0：单列表遍历。3.x 兼容分支：**只读 `preproc_blocks`**，否则文本块会重复（现有 `seen_tables` 只挡表格，挡不住文本）——这条建议实测确认后再改 |
| D12 | `:433-451 _normalize_page_number` | 用 `page_idx`（0 基） | 语义不变，但**分页后 `page_idx` 是派生页号** | 命中分页时读 `pagination/plan.json`：`page_mappings[{output_page_index, source_page_index, strategy}]` + `scope` + `source_pdf_sha256` + `source_page_count`/`output_page_count`，把派生页映射回源页 |
| D13 | `:75 SUPPORTED_FORMATS = {"pdf"}` | 只做 PDF | 4.x 原生支持图片 + Office/ODF/EPUB/HTML/MHTML/CSV/TSV/OFD（恒 flash） | **保持 PDF-only**：Office 结构直读是 ADR-002 硬约束，渲染识别只作显式降级。可另加 `image` 格式（扫描图直识）作为可选 |
| D14 | `:70 DEFAULT_TIMEOUT_S = 300` | 300 s 单请求超时 | MinerU `--task-timeout` 默认 3600 s、file-parse `wait_timeout` 默认 3600 s；**CPU standard ≈60 s/页** | 超时按页数给（`base + per_page × pages`），或改用 `wait_timeout=0` + 轮询；**同时必须抬 Pumice 内核预算**：`kernel/runner.py:33 timeout_s=120`、`cpu_limit_seconds=180` 会先把 MinerU 调用掐死 |
| D15 | `:148-158` 错误映射 | 超时/连接失败 → `unsupported`；HTTP ≥400 → `corrupt` | 4.x 错误码语义分明（见 §5.3） | 按 §5.3 表逐码映射；**HTTP 200 必须逐文件查 `status`/`error`**；`engine_dead`/`task_timeout` 锁存 503 → 熔断 + 告警（需重启上游）；`file_encrypted` → `encrypted`（路由遇到 `encrypted` 会直接抛出不降级，正确） |
| D16 | `:511-524 register()` | `license_id="MIT"`、`egress=()`、`local_service=("127.0.0.1:8000",)`、`exception=False` | 适配层只依赖 httpx（BSD-3），MIT 声明成立 | `install_hint` 与 `config/license-whitelist.json` 的 `external_services.mineru.service_protocol`（「MinerU 3.2.3 POST /file_parse」）必须改写；`note` 里「服务端依赖闭包含 PyMuPDF（AGPL）」对 4.x 已过期 |
| D17 | 新增能力 | 无 | `/v1/health`（`version` + `features` + `runtime.device`）、`/v1/tiers`、`/v1/models`（`mineru-<version>`）、`/v1/usage`（`max_concurrent_jobs`、`max_files_per_job=100`、保留天数） | 加**启动期能力协商**：探测版本 → 决定走 3.x 分支还是 4.x 分支；按 `/v1/tiers` 决定可用档位；`runtime.device` 写进 diagnostics（成本模型要用） |
| D18 | 逐页进度 | 无 | API 只有文件级 `progress` | 进度由 Pumice 合成：页数用 `pdf-inspector.classify_pdf_bytes` 先拿，`PageResult` 逐页落库；MinerU 侧只在完成时给 `parse.duration_ms`（含下载/校验/解析/导出，不含排队） |

## 九、「默认 MinerU」落地清单（任务粒度）

**A. 许可与交付形态（先决，阻塞其余）**

- **A1** 定形态：推荐「默认**路由**指向 MinerU + 客户自备服务」，Pumice 镜像不含 MinerU。若产品要求「开箱即用默认 MinerU」，则必须：独立 sidecar 镜像（不与 Pumice 主镜像合并）+ 白名单 `exception` 段登记 `LicenseRef-MinerU-Open-Source-License` + `PUMICE_ALLOW_EXCEPTION_PLUGINS` 点名 + 控制台与公开文档显著署名（LICENSE §2）+ NOTICE 随包。**这是与 ADR-009 的正面冲突，需用户/法务裁决**。
- **A2** 权重许可逐个登记 SPDX：`MinerU-4.5_models_torch`/`_onnx`（Apache-2.0，元数据已核、无 LICENSE 原文）、`MinerU2.5-Pro-2605-1.2B`（Apache-2.0，同上）。**GGUF 仓无许可 → CPU/llama.cpp 默认路径不得随包分发**；要么改用 vLLM/Torch + 原始权重（需 GPU），要么由客户自行获取并承担。
- **A3** 复核 `mathml2omml`（DocVortex 传递依赖，PyPI 无许可元数据，上游仓 MIT）。
- **A4** 改白名单文案：删掉「服务端依赖闭包含 PyMuPDF（AGPL）」，改为「4.x 依赖闭包已无 PyMuPDF / doclayout_yolo / ultralytics（PyPI requires_dist 逐项核过）」。
- **A5** 法务复核 LICENSE §2 对「私有化交付给单一客户」与「客户自建 MinerU、Pumice 只发 HTTP」两种情形的定性（licenses.md §八遗留项）。

**B. 部署编排**

- **B1** 交付一份 compose（`mineru-api` + 可选 `mineru-file-parse` + 可选 `mineru-router`），全部 `MINERU_MODEL_SOURCE=local`、`MINERU_UPDATE_CHECK_ENABLED=false`、`MINERU_TELEMETRY_DISABLED=1`、`HF_HUB_OFFLINE=1`、`HF_HUB_DISABLE_XET=1`；healthcheck 用 `GET /v1/health`（**不是** `/health`）。
- **B2** 版本锁定：把 Dockerfile 的 `mineru[torch,webui]>=4.0,<5` 改成精确版本（上游文档自认范围安装不可复现），基础镜像按 digest 固定；构建后 `mineru version --json` 校验并打 tag。
- **B3** 权重预置：构建机联网跑 `mineru-kit models download --tier <basic|standard> --small-backend <onnx|torch> --vlm-engine <llama-cpp|vllm> --source <huggingface|modelscope>` + `models verify`；运行期 `MINERU_MODEL_SOURCE=local`（缺文件即失败，不回退下载）。
- **B4** CPU-only 客户走**原生安装**（官方非 NVIDIA Docker 仍 pending）；GPU 客户用 `docker/global/Dockerfile`（CUDA 13.2.1 / vLLM 0.35.0）或 4.4.6 的 cu129 版本。
- **B5** 端口与网络：`api-server` 8000、`file-parse-server` 8003、`router` 8002；Pumice 只连本机/内网地址，`egress=()`；**绝不使用 `MinerUApiParser()` 默认 `https://mineru.net/api`**。

**C. 版本探测与能力协商**

- **C1** 启动/首次调用时 `GET {base}/v1/health`：读 `version`、`features.task_output_formats`、`features.sources`、`runtime.device`。
- **C2** `GET {base}/v1/tiers` → 可用档位集合；按集合决定默认 `tier`（`standard→basic→flash→advanced` 顺序，显式不支持则报错不改档）。
- **C3** 协议分支：`/v1/health` 存在 → 4.x 分支（Tasks 或 file-parse）；只有 `/health` 且 `protocol_version` → 3.x 分支（保留现有实现）。
- **C4** 把 `version`、`tier`、`runtime.device`、`parse.duration_ms`、`parser_version` 写进 `PageResult.extra` / diagnostics，供成本模型与质检台展示。

**D. 并发、背压、超时、熔断**

- **D1** 上游 `--concurrency` 与 Pumice 侧并发对齐（默认 1）；Pumice 侧按 `max_concurrent_jobs` 限流，**上游不发 429**，队列在内存无界 → Pumice 必须自己做背压（排队 + 超时）。
- **D2** 超时三层：Pumice HTTP 超时 ≥ `wait_timeout`；`wait_timeout` ≤ MinerU `--task-timeout`；内核 `timeout_s` / `cpu_limit_seconds` 必须按页数抬（CPU standard ≈60 s/页、advanced ≈120 s/页）。建议 MinerU 调用**走 `wait_timeout=0` + 轮询**，不占内核同步预算。
- **D3** 熔断：`engine_dead` / `task_timeout` / `engine_unavailable` / `model_preload_*` → 立刻打开 Pumice 熔断（`circuit.py` 3 次/30 s）并告警「上游需重启」；普通 `parse_failed` 不熔断。
- **D4** 保留期：`--retention-seconds` 与 Pumice 结果保留对齐；**上游重启不保证任务恢复** → Pumice 侧必须能重提（幂等靠 `request_id` 指纹或 sha256）。
- **D5** 取消：Pumice 取消任务时直连上游 `POST /v1/tasks/{id}/cancel`（file-parse 包装层无取消端点）；客户端断连不等于取消。

**E. 失败模式与降级判据**

- **E1** 降级到 `pdf-inspector` 的判据：上游不可达 / 401 / 403 / 503（`quality_tier_unavailable`、`engine_*`、`model_preload_*`、`task_timeout`、`server_shutting_down`）/ 超时 / 熔断打开。**不降级**：`file_encrypted`（路由直接抛 `encrypted`）、`file_corrupted`（换引擎也没用，但可按页重试）、400 系列（请求构造问题）、`resource_limit`/`file_too_large`（应缩输入或报 `too_large`）。
- **E2** 出口断言照旧（`quality.py` 四件套）：MinerU 的「成功但静默丢字/丢行」有 issue 证据（#5565、#5635、#5636、#5705、#5805），空页/空块必须能被 `mineru_page_empty` 之外的通用断言抓住。
- **E3** 逐页补漏：MinerU 整份文档一次返回，路由按页升档的模型要保留——MinerU 返回的页若缺内容，仍可让 `pdf-inspector`/OCR 档补该页。
- **E4** 档位选择按样本实测，不照抄上游推荐：同一缺陷在 basic 与 standard/advanced 表现相反（#5554、#5766、#5767）。

**F. 成本模型**

- **F1** CPU：basic ≈5–7.5 s/页（19 页 97–143 s，厂商自测）；standard ≈60 s/页、advanced ≈120 s/页（单页 llama.cpp CPU）。→ CPU 客户默认 `tier=basic` 或 `flash`，standard/advanced 只在有 GPU 时开。
- **F2** GPU：basic ONNX 1.5–2× CPU；VLM advanced 单页 26.6 s（RTX 3060 Ti Vulkan）。规划口径 16 GB 内存 / 8 GB 显存起。
- **F3** 把 `runtime.device` + `parse.duration_ms` + 页数写进指标，产出「每页成本」曲线；不要用上游 README 的 OmniDocBench 分数当质量依据（厂商自测）。

**G. 多实例与多租户**

- **G1** API Server **无租户隔离**（`owner_scope="local"`）→ 多租户必须经 Router（按 `Authorization` sha256 派生 scope）或由 Pumice 自己按租户分实例/分队列。
- **G2** 一个 `upload-dir` 只能被一个 API 实例占用；多实例各配目录。
- **G3** Router 动态注册不持久（重启回到 `--upstream-url` 列表）；外层 Router 是单点，任务不保证跨重启恢复。
- **G4** Router 管理面用独立 `--admin-api-key`（不设则管理端点 404），与解析凭据分离、不向下游转发。

**H. 前端（与 ParseVizUx 交界）**

- **H1** 逐页进度由 Pumice 合成（MinerU 只给文件级 progress）。
- **H2** 溯源交互按 §七 抄 MinerU WebUI 的 `sourceKey`/`layoutRegions`/`trace-toggle`/`trace-pages` 四件套；Pumice 的 bbox 已是 0..1 归一化，但要处理 `mineru_source_transforms`。
- **H3** pdf.js 离线资产清单照抄 `webui/mineru_webui/resources/pdf_preview/vendor/pdfjs`（cmaps / standard_fonts / wasm + LICENSE）。

## 十、存疑与未查到

1. **`mineru.py` 声称的「MinerU 3.2.3 联调」与上游源码矛盾**（`effort`/`hybrid-engine` 是 3.3.0 才有；3.2.3 tag 的 `version.py` 写 3.2.2）。客户实例的真实版本未取到——**必须向客户确认版本号**（`mineru version --json` 或 `GET /health` 的 `version`），否则 3.x 兼容分支的判据不可靠。档位：**存疑**。
2. **3.x 的 `para_blocks` / `preproc_blocks` 是否真会重复产出文本**：源码上 `build_para_blocks_from_preproc` 是 deepcopy（已核验），但插件实测没报重复（可能因为 para 侧做了段落合并、或消费侧未察觉）。建议实测确认后再改 D11。档位：**已核验（源码）+ 推断（运行期）**。
3. **上游 benchmark 全部是厂商自测**（单机、含模型初始化、demo 样本），无第三方复现；本报告未在目标硬件实测。档位：**厂商自测**。
4. **PP-DocLayoutV4 / PP-OCRv6 / PP-FormulaNet Plus-M Lite 各自的模型卡许可未逐个取**（只核到 PaddleOCR 仓 Apache-2.0 与 LynxTSR NOTICE 的溯源声明）。档位：**待核**。
5. **`jinzhenj/…-GGUF` 的许可**为空——是「未声明」还是「继承原权重」无法从元数据判断。档位：**已核验（无元数据）+ 定性待法务**。
6. **`mathml2omml` PyPI 无许可元数据**（上游仓 MIT，2019 年后未更新）。档位：**待核**。
7. **LICENSE §2 的法务定性**未复核（licenses.md §八遗留）。档位：**待法务**。
8. GitHub search 在本次取证末尾触发速率限制，缺陷表里「无对应 issue」的判断（如加密 PDF）只基于已检索的关键词，未做全量扫描。档位：**部分覆盖**。
9. MinerU 4.5.1 的 `docvortex>=0.9.2,<0.10` 与 DocVortex 0.9 的 Windows 升级陷阱（需先卸 `onnxruntime-directml`）未在目标环境验证。档位：**文档声称**。
10. 未在断网环境实跑任何 MinerU 版本（延续 07 号文档的同一限制）。
