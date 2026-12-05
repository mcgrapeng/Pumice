# 07 · 气隙（air-gapped）部署就绪度调研

> 调研范围：11 个开源解析/推理相关项目，逐个核实「完全无外网内网能否装起来跑起来」。
> 方法：只从上游一手来源取证（Dockerfile/Containerfile、docs/、安装脚本、CI workflow、源码下载调用点、HF 模型卡、Docker Hub / quay.io / ghcr.io registry API）。
> 证据标注约定：**[实测]** = 我本次通过 curl 直接拉取上游原文/API 得到；**[文档声称]** = 上游文档的表述，未在真实气隙环境实机复现。
> 许可结论不在本文件展开，见同目录 `licenses.md`（本文件只在与离线分发强相关处交叉引用）。

---

## 结论要点

1. **离线就绪度第一梯队是 docling / docling-serve**：官方 FAQ 与 advanced_options 有专章（`docs/faq/index.md` "How do I run completely offline?"、`docs/usage/advanced_options.md` "Model prefetching and offline usage"），镜像构建期用 `docling-tools models download` 预置全部权重，运行时统一入口 `DOCLING_SERVE_ARTIFACTS_PATH`，且**缺模型时报错而不自动下载**（`docs/models.md` 明言这是为 "guarantee the system is not calling external services"）。**[实测]**
2. **MinerU 有最完整的离线命令链**：`mineru-kit models download/verify/show` + `MINERU_MODEL_SOURCE=local`（local 缺文件直接失败、绝不回退下载），并提供 china（ModelScope）/ global（HuggingFace）双 Dockerfile。**但**新安装遥测默认开启，必须 `MINERU_TELEMETRY_DISABLED=1`；且无 Docker Hub 官方镜像，需自建；权重为 AGPL-3.0（见 `licenses.md`）。**[实测]**
3. **PaddleOCR 是「离线镜像制作」的最佳范本**：原生 `BUILD_FOR_OFFLINE=true` 构建参数，把 4 个推理模型从百度 BOS 预置进 `~/.paddlex/official_models`、字体进 `~/.paddlex/fonts`，tag 自动加 `-offline` 后缀，`build_pipeline.sh --action tar` 直接 `docker buildx --output type=docker,dest=...tar` 导出可离线分发的 tar。**[实测]**
4. **unstructured 默认发遥测**到 `https://packages.unstructured.io/python-telemetry`（import 时 library-load ping + 每次顶层 partition 一次），关闭靠 `DO_NOT_TRACK` 或 `SCARF_NO_ANALYTICS` **任意非空值**（`"false"` 也算关）。Dockerfile 末尾已 `ENV HF_HUB_OFFLINE=1`。**仓库自带 `scripts/image/test-outbound-connectivity.sh`，用 tcpdump 在容器内抓包验证外联**——这是 11 个项目里唯一官方的气隙验收工具，Pumice 应直接借鉴。**[实测]**
5. **vLLM 默认匿名用量统计**上报 `https://stats.vllm.ai`，三重关闭：`VLLM_NO_USAGE_STATS=1` / `DO_NOT_TRACK=1` / `touch ~/.config/vllm/do_not_track`。有官方离线测试 `tests/entrypoints/llm/offline_mode/test_offline_mode.py`（设 `HF_HUB_OFFLINE=1` 验证用缓存权重构造 LLM）。镜像 9.7–20.7 GB，是离线分发体积大头。**[实测]**
6. **Marker 无官方 Dockerfile、无离线文档、权重带商用门槛**：`balanced`/`vllm` 模式首次使用才自动拉起本地 Surya 推理服务（vLLM Docker 或 llama.cpp）；代码 Apache 2.0，但权重是 modified OpenRAIL-M（营收/融资 >$5M 禁商用，另有竞业与 Output Share-a-Like）——**离线与商用双重风险，Pumice 不应纳入默认栈**。**[实测]**
7. **Tika / OCRmyPDF / MarkItDown 无 ML 权重，属「系统依赖离线」问题**：Tika 官方镜像 digest 固定 + GPG 校验 + 字体全预装（0.58 GB / full 1.16 GB）；OCRmyPDF 0.93 GB 且有版本 tag，tessdata 走 apt 包，rapidocr 有 `python -m ocrmypdf.builtin_plugins.rapidocr_ocr download` 预取命令；MarkItDown 设 `ORT_DISABLE_TELEMETRY=1` 但音频字幕/Azure 能力走云服务，需裁剪 extras。**[实测]**
8. **Tesseract 本体无官方 Dockerfile**，靠发行版打包；语言包 tessdata 是独立 git 仓库（`tesseract-ocr/tessdata_fast` 等），Debian/Ubuntu 包名 `tesseract-ocr-LANG`，离线装法 = 提前 `apt download` 或直接 clone 仓库拷贝到 `TESSDATA_PREFIX`。**[实测]**
9. **OmniDocBench 是评测工具而非服务**：需 TeX Live full（约 7 GB）+ ImageMagick 源码编译 + HF evaluate 预取（`bleu`/`meteor` 模块），`pyproject.toml` 明确 `needs_writable_hf_cache = true`；其 Docker 镜像 `ghcr.io/zeng-weijun/omnidocbench-eval` 属社区维护、非 opendatalab 官方。**[实测]**
10. **遥测/外联开关速查**：HF 栈 `HF_HUB_OFFLINE=1` + `TRANSFORMERS_OFFLINE=1` + `HF_HUB_DISABLE_TELEMETRY=1` + `HF_HUB_DISABLE_UPDATE_CHECK=1` + `HF_HUB_DISABLE_XET=1`；通用 `DO_NOT_TRACK=1`；MinerU `MINERU_TELEMETRY_DISABLED=1`；vLLM `VLLM_NO_USAGE_STATS=1`；unstructured `DO_NOT_TRACK` / `UNSTRUCTURED_DISABLE_NOTICE=1`；docling-serve `DOCLING_SERVE_OTEL_ENABLE_METRICS=false` + `DOCLING_SERVE_OTEL_ENABLE_TRACES=false` + `DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false`。**[实测]**
11. **踩坑**：docling-serve 仓库根的构建文件名是 `Containerfile` 不是 `Dockerfile`；docling CLI 与 serve 的环境变量前缀不同（`DOCLING_ARTIFACTS_PATH` vs `DOCLING_SERVE_ARTIFACTS_PATH`）；MinerU/Xet CAS 需 `HF_HUB_DISABLE_XET=1` 否则内网不可达时报错；`latest` tag 不可固化（OCRmyPDF 文档明示、unstructured Docker Hub 仅 0.14.8 且 2024-07 停更、paddlecloud/paddleocr 2023 停更）；MinerU 安装用版本范围 `>=4.0,<5` 不锁精确版本；unstructured 构建期 `git clone tessdata`，**构建机必须联网**；Tika 的 CFF 版 Noto CJK 在 PDFBox 3.0.x 不可用，官方改用 ipafont/wqy 做非嵌入回退。**[实测]**
12. **镜像体积实测**（registry API 汇总 layer sizes）：ghcr.io/docling-project/docling-serve amd64 main = 4.75 GB；quay.io/docling-project/docling-serve-cpu = 1.95 GB；vllm/vllm-openai stable = 9.7–20.7 GB；apache/tika 3.4.0.0 = 0.58 GB / -full 1.16 GB；jbarlow83/ocrmypdf v17.15.0 = 0.93 GB；unstructuredio/unstructured 仅 0.14.8 = 6.08 GB（陈旧）；paddlecloud/paddleocr 2.6.x = 2.43–6.38 GB（停更）。**[实测]**
13. **Pumice 应采纳的三条工程铁律**：(a) 权重一律构建期预置进镜像或独立卷，运行时 `local/offline` 模式缺文件即失败、绝不静默下载；(b) 镜像里写死全量遥测关闭环境变量，并附带一个抓包验收脚本（照抄 unstructured 的 test-outbound-connectivity.sh 模式）；(c) 分发用版本 tag + digest 固化 + `docker save` tar，永远不用 `latest`。

---

## 一、逐项目就绪度矩阵

| 项目 | 权重获取 | 镜像预置权重 | 遥测开关 | 首次运行联网 | 离线安装文档 | 离线就绪度 |
|------|----------|--------------|----------|--------------|--------------|------------|
| docling | HF Hub，`docling-tools models download` 预取 | 官方镜像构建期预置（serve-cpu 1.95 GB / serve 4.75 GB） | HF 层开关 + OTEL 开关（`DOCLING_SERVE_OTEL_*`） | 默认首次用自动下载；预置后不联网 | **有**：FAQ 离线专章 + advanced_options 预取章节 + serve models.md 四种方案 | **就绪** |
| docling-serve | 同上，`MODELS_LIST` 构建参数 | 是，`DOCLING_SERVE_ARTIFACTS_PATH` 预置 | `DOCLING_SERVE_OTEL_ENABLE_METRICS/TRACES=false`、`ENABLE_REMOTE_SERVICES=false`（默认即 false） | 缺模型**报错不下载** | **有**：docs/models.md 离线部署四方案（含 K8s PVC+Job） | **就绪** |
| MinerU | HF / ModelScope / local 三源可切；`mineru-kit models download` | 自建 Dockerfile 构建期预置（global 用 HF、china 用 ModelScope） | **新装默认开**，`MINERU_TELEMETRY_DISABLED=1` 关；CLI `mineru telemetry disable` | `MINERU_MODEL_SOURCE=local` 时不联网；缺文件直接失败 | **有**：docs/en/usage/model_source.md "Download, verify, and run offline" 专章 | **就绪**（需自建镜像 + 关遥测） |
| PaddleOCR | 百度 BOS + HF/ModelScope；`BUILD_FOR_OFFLINE=true` 预置 4 模型 + 字体 | 是，`--offline` tag 后缀 | 未见独立遥测端点；依赖 Paddle/PaddleX 自身 | offline 构建时不联网；默认构建需联网 | **有**：`deploy/paddleocr_vl_docker/build_pipeline.sh --offline` + `.env.offline` + tar 导出 | **就绪**（离线镜像范本） |
| Tesseract | 无 ML 权重；tessdata 语言包（git 仓库 / apt 包） | 依赖发行版打包，无官方镜像 | 无遥测 | 否（纯本地） | 无专章；靠 INSTALL + tessdata 仓库 README | **需准备**（自行打包 tessdata + apt 离线包） |
| OCRmyPDF | 无 ML 权重；rapidocr 可选，有 `... download` 预取命令 | 官方镜像 0.93 GB（不含 rapidocr，含则 +500 MB） | 未见独立遥测端点 | rapidocr 首次用会下载模型到 volume | **有**：docs/docker.md rapidocr 离线预取段 + 明确要求 pin 版本 tag | **就绪**（rapidocr 需预取） |
| Marker | HF（Surya/Indra/ODEN 权重）；部分仓库 gated（401） | **无官方 Dockerfile** | 未核实到专用开关（仓库内无 `HF_HUB_OFFLINE` 引用） | `balanced`/`vllm` 首次使用才拉起本地推理服务 | **无**（code search 无 offline/air-gap 文档） | **不可行**（权重 $5M 商用门槛 + 无离线文档） |
| unstructured | HF + 自建 opencv wheel；Dockerfile 构建期预热 spaCy/table-transformer | 是，`ENV HF_HUB_OFFLINE=1` + 构建期预热 | `DO_NOT_TRACK` / `SCARF_NO_ANALYTICS` 任意非空值；`UNSTRUCTURED_DISABLE_NOTICE=1` | 镜像内已预热；pip 裸装默认首次联网 | **有**：自带 `scripts/image/test-outbound-connectivity.sh` 抓包验收 | **就绪**（注意默认遥测开） |
| Tika | 无 ML 权重 | 官方镜像 digest 固定 + tika-server GPG 校验；0.58/1.16 GB | 未见遥测 | 否（tika-server jar 已内置） | 无专章；Dockerfile 本身就是完整离线清单 | **就绪** |
| MarkItDown | 无 ML 权重（本地模式） | 无官方镜像 | `ORT_DISABLE_TELEMETRY=1` | 本地模式不联网；音频/字幕/Azure 走云 | README 说明哪些能力依赖 web-hosted services | **需准备**（裁剪云依赖 extras） |
| vLLM | HF / 本地权重；`HF_HUB_OFFLINE` 有官方测试 | 官方镜像 9.7–20.7 GB（**不含你的模型权重**） | `VLLM_NO_USAGE_STATS=1` / `DO_NOT_TRACK=1` / `~/.config/vllm/do_not_track` | 加载 HF 模型默认联网；离线测试证明缓存可用 | 有 usage_stats 文档 + 离线模式测试，无完整气隙部署章 | **需准备**（权重需另置，镜像巨大） |
| OmniDocBench | HF 数据集 + evaluate 预取 `bleu`/`meteor` | 社区镜像（zeng-weijun），非官方 | 未核实到 | `needs_writable_hf_cache = true`，默认联网 | pyproject 声明系统依赖清单，无离线专章 | **需准备**（TeX Live 7 GB + 社区镜像风险） |

---

## 二、逐项目详情（实测证据）

### 1. docling / docling-serve —— 就绪

**权重获取**
- `docling/Dockerfile`（实测，raw.githubusercontent.com/docling-project/docling/main/Dockerfile）：
  ```
  ENV HF_HOME=/tmp/
  ENV TORCH_HOME=/tmp/
  RUN docling-tools models download
  ```
  官方注释：运行时传 `DOCLING_ARTIFACTS_PATH=/root/.cache/docling/models` 即可使用镜像内预置权重。
- 底层实现 `docling/models/stages/table_structure/table_structure_model.py`：
  ```python
  if artifacts_path is None:
      artifacts_path = self.download_models() / self._model_path
  ```
  即**只有未显式指定 artifacts_path 时才触发下载**。
- 配置面 `docling/settings.py`：`env_prefix="DOCLING_"`、`cache_dir` 默认 `~/.cache/docling`、`artifacts_path: Optional[Path] = None`。

**docling-serve 镜像**（注意文件名是 `Containerfile` 不是 `Dockerfile`，实测通过 git trees API 确认根目录文件名）：
```
ENV DOCLING_SERVE_ARTIFACTS_PATH=/opt/app-root/src/.cache/docling/models
ARG MODELS_LIST="layout tableformer picture_classifier rapidocr easyocr"
RUN ... HF_HUB_DOWNLOAD_TIMEOUT="90" HF_HUB_ETAG_TIMEOUT="90" \
    docling-tools models download -o "${DOCLING_SERVE_ARTIFACTS_PATH}" ${MODELS_LIST} ...
ENV TESSDATA_PREFIX=/usr/share/tesseract/tessdata/
```

**离线文档**
- `docs/faq/index.md`："How do I run completely offline?" → "Docling is not using any remote service, hence it can run in completely isolated air-gapped environments. The only requirement is pointing the Docling runtime to the location where the model artifacts have been stored."
- `docs/usage/advanced_options.md` 章节标题 `## Model prefetching and offline usage`："By default, models are downloaded automatically upon first usage. If you would prefer to explicitly prefetch them for offline use (e.g. in air-gapped environments)..." → `docling-tools models download --output-dir /models` + `--artifacts-path`。
- `docling-serve/docs/models.md`："If required models are missing, Docling Serve will raise runtime errors rather than downloading them automatically. This default choice wants to guarantee the system is not calling external services." 并给出 4 种方案：清空 artifacts path 触发自动下载 / 自建镜像预下载 / entrypoint 下载 / 挂载预下载卷 + K8s PVC+Job。

**遥测**
- `docling-serve/docs/configuration.md`：`DOCLING_SERVE_OTEL_ENABLE_METRICS=true`（默认）、`ENABLE_TRACES=false`、`ENABLE_PROMETHEUS=true`、`ENABLE_OTLP_METRICS=false`、`OTEL_EXPORTER_OTLP_ENDPOINT`；`DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false`（默认）。
- `examples/OTEL.md`："To disable all OTEL features: `DOCLING_SERVE_OTEL_ENABLE_METRICS=false` / `DOCLING_SERVE_OTEL_ENABLE_TRACES=false`"。

**镜像体积 [实测]**：ghcr.io docling-serve amd64 main = 4.75 GB（3.73 + 0.84 GB 两层）；quay.io docling-serve-cpu amd64 main = 1.95 GB。docling 系官方镜像在 quay.io/docling-project/（13 个仓库）与 ghcr.io。

### 2. MinerU —— 就绪（需自建镜像 + 关遥测）

**权重三源**
- `docs/en/usage/model_source.md` 专章 "Download, verify, and run offline"：
  ```bash
  mineru-kit models download --tier standard --source huggingface
  mineru-kit models verify --tier standard
  mineru-kit models show
  export MINERU_MODEL_SOURCE=local   # local 缺文件直接失败不下载
  ```
- 配置 `$MINERU_HOME/config.yaml`（`MINERU_HOME` 默认 `~/.mineru`）：`model.source: auto|huggingface|modelscope|local`、`model.base_dir: ~/.mineru/models`；环境变量 `MINERU_MODEL_SOURCE` / `MINERU_MODEL_SMALL_BACKEND` / `MINERU_MODEL_VLM_ENGINE`。
- 文档明示："Hugging Face uses hf_xet by default... set `HF_HUB_DISABLE_XET=1`... For offline deployment, download and verify before selecting `local`."

**双 Dockerfile**
- `docker/global/Dockerfile`：`FROM vllm/vllm-openai:v0.21.0` → `pip install -U 'mineru[torch]>=4.0,<5'` → `mineru-kit models download ... -s huggingface` → `ENTRYPOINT` 里 `export MINERU_MODEL_SOURCE=local`。
- `docker/china/Dockerfile`：`FROM docker.m.daocloud.io/vllm/vllm-openai:v0.21.0` + aliyun pypi + `-s modelscope`。
- `docs/en/quick_start/docker_deployment.md`："The China Dockerfile uses ModelScope; the global version uses Hugging Face"，并告警版本范围安装不锁定精确版本。

**遥测（默认开，必须显式关）**
- `docs/next/telemetry-minimum.md`：Doclib 遥测**新安装默认 enabled(source=default)**；启动前 `MINERU_TELEMETRY_DISABLED=1`；CLI `mineru telemetry status|preview|disable|enable|flush`；环境禁用 source=environment 不写回；flush 默认每 7200 秒；endpoint 代码内置不可配置；不发送文档正文/文件名/路径/API Key/traceback。

**许可交叉引用**：代码 Apache-2.0 + 3 附加条款（MAU>1 亿或月收入>$20M 需商业许可；在线服务须署名；违反自动终止）；**权重为 AGPL-3.0**（MinerU2.5-1.2B、PDF-Extract-Kit-1.0、doclayout_yolo）。详见 `licenses.md`。HF 实测 `opendatalab/MinerU-4_models_torch` = apache-2.0、`MinerU-4_models_onnx` = None。

**镜像**：Docker Hub `mineru/mineru` 404，**无官方镜像**，需按上述 Dockerfile 自建。

### 3. PaddleOCR —— 就绪（离线镜像范本）

**构建参数**
- `deploy/paddleocr_vl_docker/pipeline.Dockerfile`：
  ```
  ARG BUILD_FOR_OFFLINE=false
  RUN if [ "${BUILD_FOR_OFFLINE}" = 'true' ]; then \
        mkdir -p "${HOME}/.paddlex/official_models" && cd ... && \
        wget https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/{UVDoc_infer,PP-LCNet_x1_0_doc_ori_infer,PP-DocLayoutV4_infer,PaddleOCR-VL-1.8_infer}.tar ... \
        && mkdir -p "${HOME}/.paddlex/fonts" && wget -P .../fonts .../PingFang-SC-Regular.ttf \
        && python -c "from paddlex... import download_official_bundle; download_official_bundle()"; \
      fi
  ```
  apt 字体清单：`fonts-dejavu-core fonts-liberation fonts-noto-cjk fonts-wqy-microhei fonts-freefont-ttf` + `fc-cache -fv`。

**构建脚本**
- `build_pipeline.sh --offline` → `build_for_offline='true'` → `tag_suffix="${tag_suffix}-offline"` → `--build-arg BUILD_FOR_OFFLINE=...`。
- `--action tar` 分支：`tar_file="${output_dir}/${base_image_name}-${tag_suffix}-${platform//\//_}.tar"` + `build_args+=("--output" "type=docker,dest=${tar_file}")`，完成后提示 `docker load -i ${tar_file}` —— **官方支持导出 tar 离线分发**。
- `.env.offline`：`API_IMAGE_TAG_SUFFIX=paddleocr3.8-nvidia-gpu-sm120-offline`、`VLM_IMAGE_TAG_SUFFIX=...-offline`。

**镜像体积 [实测]**：`paddlecloud/paddleocr` 2.6.x = 2.43–6.38 GB，但该 namespace **2023 年已停更**——实际应自建，不拉官方旧镜像。

### 4. Tesseract —— 需准备

- 本体无官方 Dockerfile，靠发行版打包（README "Installing Tesseract via pre-built binary package"）。
- 语言包是独立仓库 `tesseract-ocr/tessdata_fast`（LSTM 专用），README 明示 Debian/Ubuntu 包名 `tesseract-ocr-LANG` / `tesseract-ocr-script-SCRIPT`；legacy 引擎需 `tesseract-ocr/tessdata`。
- 离线装法：提前 `apt download tesseract-ocr-chi-sim ...` 打 deb 包，或直接 clone tessdata 仓库拷贝到 `TESSDATA_PREFIX`（docling-serve/OCRmyPDF/unstructured 三种镜像分别用 `/usr/share/tesseract/tessdata/`、`/usr/share/tesseract-ocr/<ver>/tessdata`、`/usr/local/share/tessdata`——路径不统一，Pumice 需自己定一个）。
- 无登录/key 门槛，无遥测。

### 5. OCRmyPDF —— 就绪

- 官方镜像 `jbarlow83/ocrmypdf`（alias ubuntu）/ `-alpine` / `-ubuntu`，**有版本 tag**（v17.15.0），体积 [实测] 0.93 GB。
- `docs/docker.md` 明确警告："you should pin a specific version of the OCRmyPDF Docker image"，且 "The underlying OS ... subject to change at minor releases"。
- 构建期装：tesseract-ocr + chi-sim/deu/eng/fra/por/spa + `fonts-noto-cjk fonts-droid-fallback fonts-noto-core` + ghostscript/jbig2dec/pngquant/unpaper；jbig2enc 从 github tarball 源码编译（**构建需联网**）。
- RapidOCR 离线段（docs/docker.md 原文）：
  > "The first run downloads every model it needs into the volume... The same `python -m ocrmypdf.builtin_plugins.rapidocr_ocr download` command that the Dockerfile runs works outside Docker, to fetch models in advance on a machine that will later be offline."
  另有 `OCRMYPDF_RAPIDOCR_MODEL_DIR` 指向持久卷、`--build-arg RAPIDOCR_LANGUAGES="kor rus"` 构建期预取多语言。
- tessdata 扩展示例：`COPY chi_tra_vert.traineddata /usr/share/tesseract-ocr/<data version>/tessdata/`。

### 6. Marker —— 不可行（离线 + 商用双重风险）

- 无官方 Dockerfile；README 推 `pip install marker-pdf[full]`。
- 推理后端："Surya auto-spawns the server on first use, and you need `vllm` (NVIDIA GPU) or `llama.cpp` (CPU / Apple Silicon)" —— **`balanced`/`vllm` 模式首次使用才拉起本地推理服务**，环境变量 `SURYA_INFERENCE_URL` / `SURYA_INFERENCE_BACKEND` / `VLLM_GPUS`。
- `fast`/`no_ocr` 模式用进程内 Indra ONNX，不需外部服务——但这是降级路径。
- 许可：代码 Apache 2.0；权重 "model weights use a modified AI Pubs Open Rail-M license (free for research, personal use, and startups under $5M funding/revenue)"，LICENSE 第 55-57 行营收/融资 >$5M 禁商用，README 提及竞业条款与 Output Share-a-Like。HF 实测 `datalab-to/surya-ocr*` 部分仓库 401（gated）。
- code search 对 `marker` + `offline` 返回 0 命中，**无离线文档**。

### 7. unstructured —— 就绪（注意默认遥测开）

- Dockerfile（实测）：末尾 `ENV HF_HUB_OFFLINE=1`；`UV_PYTHON_DOWNLOADS=never`；构建期 `git clone tesseract-ocr/tessdata` + tessconfigs 到 `/usr/local/share/tessdata`；构建期预热 spaCy + `model_init` + `microsoft/table-transformer-structure-recognition`；自编 opencv wheel（GitHub releases + sha256 校验）；`ENV TESSDATA_PREFIX=/usr/local/share/tessdata`。
- 遥测 `unstructured/telemetry.py`：`_ENDPOINT = "https://packages.unstructured.io/python-telemetry"`、`_HTTP_TIMEOUT = (0.5, 0.5)`，import 时 library-load ping + 每次顶层 partition 一次 best-effort。
- 关闭 `unstructured/utils.py`：
  ```python
  def _telemetry_opt_out() -> bool:
      return bool((os.getenv("DO_NOT_TRACK") or "").strip()) or bool(
          (os.getenv("SCARF_NO_ANALYTICS") or "").strip())
  ```
  测试 `test_unstructured/test_telemetry.py` 证实 `DO_NOT_TRACK=false`、`SCARF_NO_ANALYTICS=0` **也算关闭**（任意非空值）。
- 另有 `UNSTRUCTURED_DISABLE_NOTICE=1` 关使用提示。
- **气隙验收工具** `scripts/image/test-outbound-connectivity.sh`：场景 `baseline|missing-models|analytics-online-only|offline|offline-and-missing-models`，容器内 tcpdump 抓包，`DO_NOT_TRACK=true HF_HUB_OFFLINE=1`，HF 缓存 `/home/notebook-user/.cache/huggingface`。
- CHANGELOG 交叉印证：telemetry 曾改默认关又 "Restore default-on library-load telemetry"；"Updated Docker file with ENV HF_HUB_OFFLINE=1 to prevent the container from trying to access the internet"。
- 镜像：Docker Hub `unstructuredio/unstructured` 仅 `0.14.8`（2024-07-01，6.08 GB，**陈旧**）；实际发 `downloads.unstructured.io/unstructured-io/unstructured:{commit|version|latest}`。

### 8. Tika —— 就绪

- `docker/tika-full.Dockerfile`：`FROM ubuntu:resolute` **digest 固定**；wget tika-server zip 三源 fallback + GPG verify；`openjdk-25-jre-headless`、gdal-bin、imagemagick、ffmpeg、tesseract-ocr + `LANGUAGES='eng ita fra spa deu jpn'`；字体 `fonts-freefont-ttf fonts-liberation fonts-noto-cjk fonts-ipafont-gothic fonts-ipafont-mincho fonts-wqy-zenhei`。
- 关键注释：**PDFBox 3.0.x 不能用 CFF 版 Noto CJK 做非嵌入字体回退**，所以才装 ipafont/wqy。
- `ENV OMP_THREAD_LIMIT=1`；`JAVA_TOOL_OPTIONS` 调 XML 限制。
- 无 ML 权重、无遥测、无登录门槛；镜像体积 [实测] 3.4.0.0 = 0.58 GB、3.4.0.0-full = 1.16 GB、4.3.x-SNAPSHOT-full = 1.88 GB。

### 9. MarkItDown —— 需准备

- `Dockerfile`：`ENV ORT_DISABLE_TELEMETRY=1`；apt ffmpeg + libimage-exiftool-perl；**无模型**。
- README："image captioning, speech transcription, Azure Document Intelligence, and Azure Content Understanding rely on web-hosted services to function. For local-only operations, install only the optional dependencies that you need" —— 离线部署必须裁剪 extras。
- Docker Hub `microsoft/markitdown` 404，**无官方镜像**。

### 10. vLLM —— 需准备

- 遥测 `docs/usage/usage_stats.md`："vLLM collects anonymous usage data by default"，三种关闭：`export VLLM_NO_USAGE_STATS=1` / `export DO_NOT_TRACK=1` / `mkdir -p ~/.config/vllm && touch ~/.config/vllm/do_not_track`；预览 `tail ~/.config/vllm/usage_stats.json`。
- 源码 `vllm/envs.py`：`VLLM_USAGE_STATS_SERVER = "https://stats.vllm.ai"`、`VLLM_NO_USAGE_STATS` 默认 False。
- 离线测试 `tests/entrypoints/llm/offline_mode/test_offline_mode.py`：`m.setenv("HF_HUB_OFFLINE", "1")` 验证离线仍可构造 LLM、用缓存模型文件。
- 镜像体积 [实测]：stable 标签 hy4 20.55 GB / qwen4 20.70 GB / x86_64-cu13x 9.7–10.9 GB；nightly 22–23 GB。**镜像不含你的业务模型权重**，权重需另行预置。

### 11. OmniDocBench —— 需准备

- `pyproject.toml`：
  ```toml
  [tool.omnidocbench.runtime]
  needs_writable_hf_cache = true
  hf_cache_env = ["HF_HOME", "XDG_CACHE_HOME", "HUGGINGFACE_HUB_CACHE"]
  prefetch_evaluate_modules = ["bleu", "meteor"]

  [tool.omnidocbench.system-dependencies]
  required = ["Ghostscript (CDM)", "ImageMagick (CDM)", "TeX Live pdflatex/kpsewhich (CDM)", "TeX Live CJK CJK.sty/c70gkai.fd"]
  ```
- README：TeX Live full 约 7 GB、ImageMagick 7.x 需源码编译；数据集在 HF `opendatalab/OmniDocBench`。
- Docker 镜像 `ghcr.io/zeng-weijun/omnidocbench-eval:repro-ubuntu2204` —— **社区维护，非 opendatalab 官方**，离线分发需自行审计该镜像来源与内容。

---

## 三、离线部署通用做法清单（Pumice 应采纳）

### 3.1 权重预置目录结构

```
/opt/pumice/
  models/                      # 统一 artifacts 根，由 PUMICE_ARTIFACTS_PATH 指向
    docling/                   # docling-tools models download --output-dir 的产物
      layout/ tableformer/ picture_classifier/ rapidocr/ easyocr/
    paddle/                    # ~/.paddlex/official_models 平移
      UVDoc_infer/ PP-DocLayoutV4_infer/ ...
    fonts/
      PingFang-SC-Regular.ttf  # PaddleOCR 官方字体
  tessdata/                    # 统一 TESSDATA_PREFIX
    chi_sim.traineddata eng.traineddata ...
  hf-cache/                    # HF_HOME（若确需 HF 栈）
  wheels/                      # pip 离线包
    -r requirements.lock.txt --find-links ./wheels
```

要点：
- **单一环境变量统一入口**（借鉴 `DOCLING_SERVE_ARTIFACTS_PATH` / `MINERU_MODEL_SOURCE=local`），所有引擎子路径在其下，避免 docling 那种 `DOCLING_` vs `DOCLING_SERVE_` 双前缀混乱。
- **运行时 `local/offline` 模式缺文件即失败，绝不回退下载**（MinerU `MINERU_MODEL_SOURCE=local` 语义，docling-serve "raise runtime errors rather than downloading" 语义）。
- 权重目录可单独挂卷（K8s PVC + init Job 预下载，docling-serve docs/models.md 第 4 方案），镜像本体不含权重以便同一镜像多环境复用。

### 3.2 离线环境变量（写死进镜像 ENV）

```dockerfile
# HF 离线栈
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    HF_HUB_DISABLE_UPDATE_CHECK=1 \
    HF_HUB_DISABLE_XET=1

# 通用遥测
ENV DO_NOT_TRACK=1 \
    SCARF_NO_ANALYTICS=1

# 引擎专项
ENV MINERU_TELEMETRY_DISABLED=1 \
    VLLM_NO_USAGE_STATS=1 \
    ORT_DISABLE_TELEMETRY=1 \
    UNSTRUCTURED_DISABLE_NOTICE=1 \
    DOCLING_SERVE_OTEL_ENABLE_METRICS=false \
    DOCLING_SERVE_OTEL_ENABLE_TRACES=false \
    DOCLING_SERVE_ENABLE_REMOTE_SERVICES=false

# 路径
ENV PUMICE_ARTIFACTS_PATH=/opt/pumice/models \
    TESSDATA_PREFIX=/opt/pumice/tessdata \
    HF_HOME=/opt/pumice/hf-cache
```

### 3.3 镜像分层策略

1. **L0 base**：发行版 + 系统依赖 + 字体（变化最少，复用率最高）。
2. **L1 python/wheels**：`pip download -r requirements.lock.txt -d wheels/` 后 `pip install --no-index --find-links wheels/`——构建机联网一次，产出物进 git 或制品库。
3. **L2 引擎代码**：pip/conda 安装解析引擎。
4. **L3 权重**（可拆独立镜像层或独立卷）：`docling-tools models download` / `mineru-kit models download` / PaddleOCR `BUILD_FOR_OFFLINE=true`。
5. **tag 固化**：`pumice:1.2.0-paddleocr3.8-docling2.14` 这类**内容可追溯的版本 tag** + digest，禁用 `latest`。
6. **导出**：`docker save` / `docker buildx --output type=docker,dest=xxx.tar`（PaddleOCR `--action tar` 范式），产物 sha256 记录在交付清单。

### 3.4 字体清单（CJK 必装）

从 5 个上游 Dockerfile 汇总去重（全部 [实测]）：

| 用途 | 包/文件 | 出处 |
|------|---------|------|
| 通用 CJK | `fonts-noto-cjk` | paddle / tika / ocrmypdf |
| 中文黑体/文泉驿 | `fonts-wqy-microhei` / `fonts-wqy-zenhei` | paddle / tika |
| 日文 IPA | `fonts-ipafont-gothic` / `fonts-ipafont-mincho` | tika |
| 兜底拉丁 | `fonts-dejavu-core` `fonts-liberation` `fonts-freefont-ttf` `fonts-noto-core` | paddle / tika / ocrmypdf |
| Android 兜底 | `fonts-droid-fallback` | ocrmypdf |
| PDFBox 专用 | 避免 CFF 版 Noto CJK，用 ipafont/wqy 做非嵌入回退 | tika Dockerfile 注释 |
| PaddleOCR 官方 | `PingFang-SC-Regular.ttf` → `~/.paddlex/fonts` | paddle Dockerfile |

装完必须 `fc-cache -fv`（paddle Dockerfile 有）。

### 3.5 依赖离线包制作流程

```sh
# 1) 联网机制作 wheel（锁版本）
pip download -r requirements.lock.txt -d dist/wheels/

# 2) apt 离线包
mkdir dist/debs && cd dist/debs
apt-get download $(cat apt-packages.txt)   # 含 tesseract-ocr-chi-sim 等 tessdata 包
# 或 dpkg-repack 已安装机器

# 3) 权重预取（联网机）
docling-tools models download -o dist/models/docling
mineru-kit models download --tier standard
python -m ocrmypdf.builtin_plugins.rapidocr_ocr download

# 4) 打包校验
tar czf pumice-airgap-bundle-1.2.0.tar.gz dist/ && sha256sum ... > SHA256SUMS

# 5) 内网安装
pip install --no-index --find-links dist/wheels -r requirements.lock.txt
dpkg -i dist/debs/*.deb
docker load -i pumice-1.2.0.tar
```

### 3.6 气隙验收（照抄 unstructured）

新增 `scripts/airgap/test-outbound-connectivity.sh`，场景至少覆盖：
- `baseline`：默认配置跑一遍解析，tcpdump 应**零外联**。
- `analytics-online-only`：故意只开遥测，验证能抓到包（证明脚本本身有效，避免假阴性）。
- `offline`：`HF_HUB_OFFLINE=1 DO_NOT_TRACK=1 ...` 全量开关打开，零外联。
- `offline-and-missing-models`：离线 + 故意删一个权重，必须**快速失败**且不产生外联 DNS/ SYN。

---

## 四、离线部署踩坑点

1. **import 阶段就偷联**：unstructured 在 import 时发 library-load ping（`telemetry.py`），不是调用时才发——裸 `pip install` 后 import 即外联。对策：import 层就要有 `DO_NOT_TRACK`，且用抓包脚本验收，别信文档。
2. **启动/首次使用才下载**：docling 默认 "models are downloaded automatically upon first usage"；marker `balanced`/`vllm` 首次使用才拉起 Surya 服务；OCRmyPDF rapidocr "The first run downloads every model it needs into the volume"；vLLM 加载 HF 模型默认联网。对策：**预取命令必须进交付脚本，不能靠"跑一次就好了"**。
3. **`latest` tag 不适合离线固化**：OCRmyPDF 文档明示镜像实现细节 "subject to change at minor releases" 要求 pin；unstructured Docker Hub 仅 0.14.8（2024-07 停更）；paddlecloud/paddleocr 2023 停更。对策：版本 tag + digest 双固定。
4. **构建文件名不是 Dockerfile**：docling-serve 根目录是 `Containerfile`（git trees API 实测）。按惯例找 `Dockerfile` 会 404。
5. **同项目双环境变量前缀**：docling CLI 用 `DOCLING_ARTIFACTS_PATH`，serve 用 `DOCLING_SERVE_ARTIFACTS_PATH`，设错一个静默无效、回退去联网。
6. **Xet CAS**：MinerU 文档明示 HF 默认走 hf_xet，内网必须 `HF_HUB_DISABLE_XET=1`，否则连不上 CAS 直接报错。
7. **版本范围安装不锁版本**：MinerU Dockerfile 是 `pip install -U 'mineru[torch]>=4.0,<5'`，两次构建可能得到不同版本——离线交付必须 lock 精确版本。
8. **遥测默认开、且 endpoint 内置**：MinerU Doclib 新装默认 enabled，endpoint "代码内置不可配置"，只能整体禁用。别指望改 URL。
9. **任意非空值即关闭的陷阱**：unstructured 的 `DO_NOT_TRACK=false` 也算关闭（测试证实）——这既是宽容也是坑：写 `DO_NOT_TRACK=0` 的人以为没关，其实关了；反之若上游改语义，旧行为会悄悄变。Pumice 自己的开关应只认 `1/true`。
10. **构建期必须联网 ≠ 运行期联网**：unstructured 构建期 `git clone tessdata`、OCRmyPDF 构建期编译 jbig2enc、Tika 构建期 wget 三源 fallback——**构建机联网是常态，别试图离线构建**；离线的是"交付到内网后的运行时"。
11. **tessdata 路径三套并存**：`/usr/share/tesseract/tessdata`（docling）/ `/usr/share/tesseract-ocr/<ver>/tessdata`（OCRmyPDF）/ `/usr/local/share/tessdata`（unstructured）。Pumice 必须自己定一个并写进 `TESSDATA_PREFIX`，否则引擎静默用回系统默认、找不到中文包。
12. **CFF 字体坑**：PDFBox 3.0.x 不能用 CFF 版 Noto CJK 做非嵌入字体回退（Tika Dockerfile 注释）——装了 `fonts-noto-cjk` 也可能渲染异常，需补 ipafont/wqy。
13. **社区镜像风险**：OmniDocBench 的 `ghcr.io/zeng-weijun/...` 非官方，离线分发前要审计镜像内容与来源；unstructured 官方 Docker Hub 镜像陈旧，应从 `downloads.unstructured.io` 取。
14. **无官方镜像的项目要自建**：mineru/mineru、microsoft/markitdown、paddle/paddleocr 在 Docker Hub 均 404——别把"pull 不到"误判为项目不可用，上游给的是 Dockerfile 让你自建。
15. **gated 权重**：HF API 实测 `ds4sd/docling-TableFormer`、`datalab-to/surya-ocr` 返回 401——需登录/token 才能下载，**气隙环境无法在内网补下**，必须在联网机用凭据预取后再带入。

---

## 五、双架构（linux/arm64）wheel 可得性实测

NFR §0 部署前提把 `linux/amd64` + `linux/arm64` 双架构列为硬要求，并要求 CPU-only 必须可用、GPU 可选。本节回答的是「默认栈在 arm64 上装不装得上」——用 PyPI JSON API 取最新版本的实际文件名（2026-12-05 实测），不靠文档推测。

**纯 Python（`py3-none-any`，架构无关）**

| 包 | 版本 | 说明 |
|---|---|---|
| docling | 2.156.0 | 纯元包；真正的二进制依赖在它自己的依赖树里，见下表 |
| pypdf | 7.2.0 | 快路径主力 |
| pdfplumber | 0.11.11 | 依赖 pdfminer.six（纯 Python） |
| pdfminer.six | 20260107 | |
| openpyxl | 3.1.5 | XLSX |
| python-docx / python-pptx | 1.2.0 / 1.0.2 | Office |
| pytesseract | 0.3.13 | 只是 Tesseract 的 Python 壳 |
| transformers | 5.26.0 | 纯 Python |
| huggingface-hub | 2.6.0 | 纯 Python |

**有 `manylinux_*_aarch64` wheel（arm64 可直装）**

| 包 | 版本 | wheel 前缀 |
|---|---|---|
| onnxruntime | 1.32.0 | `manylinux_2_28_aarch64` |
| torch | 2.15.0 | `manylinux_2_28_aarch64` |
| torchvision | 0.29.2 | `manylinux_*_aarch64` |
| tokenizers | 0.23.3 | `manylinux_2_17_aarch64` |
| safetensors | 0.8.0 | `manylinux_*_aarch64` |
| tesserocr | 2.13.0 | `manylinux_2_27_aarch64`（含 `manylinux_2_28`） |
| numpy | 2.5.5 | `manylinux_2_27_aarch64` |
| pillow | 13.0.0 | `manylinux_2_27_aarch64` |

**结论**：默认栈的 Python 依赖在 linux/arm64 上**全部装得上**，Docling 的 layout 模型（torch + onnxruntime）也有 arm64 CPU wheel——01-engines.md 里「Docling 布局模型 PyTorch CPU 有 arm64 wheel」这句得到证实。真正的 arm64 约束不在 wheel 层面，而在三处：

1. **系统二进制**：tesseract、ghostscript（OCRmyPDF）、LibreOffice（legacy .doc/.ppt）需要 apt arm64 包，不能靠 pip 解决。
2. **ONNX 算子覆盖**：`manylinux` 包在 arm64 上是 CPU-only 构建，GPU 版 `onnxruntime-gpu` 没有 aarch64 wheel——任何走 onnxruntime GPU 的路径在 arm64 上不存在。
3. **GPU VLM 路径无 arm64**：olmOCR / PaddleOCR-VL / Surya balanced 依赖 CUDA，arm64（NVIDIA Jetson 系除外）无 CUDA——这与 NFR §0 部署前提「GPU 可选、不能把 GPU 当硬依赖」的定位一致，但插件必须显式标注 `requires_gpu` 且在 arm64 上默认禁用。

**留白**：PyPI 上有 aarch64 wheel ≠ 在目标基础镜像里一定可用——还需匹配 glibc（`manylinux_2_28` 需 glibc ≥ 2.28，Debian 11 / Ubuntu 20.04 不满足）和 Python 版本标签。本节**未在 arm64 真机上做过安装与冒烟**，CI 必须补双架构构建与最小用例。

---

## 六、未核实 / 留白

以下为本次未能一手核实、或属"文档声称"层面的项，汇总时请勿当作已验证事实：

- **未做真实气隙实机复现**：所有"就绪"评级基于上游文档 + Dockerfile 静态分析，未在断网环境实跑。
- marker/surya/indra 的具体 HF 下载调用点与离线开关未逐行核实，仅确认仓库内无 `HF_HUB_OFFLINE` 引用。
- OmniDocBench 的遥测/外联开关未核实。
- Tika / MarkItDown / Tesseract 的 pip 层（非镜像）离线安装官方文档未见专章，属通用 `--no-index --find-links` 范畴。
- 本机 Python urllib 存在 `SSL: CERTIFICATE_VERIFY_FAILED`，全部取证改用 curl；不影响上游原文内容。
- 镜像体积为 registry API 汇总 layer sizes 的**压缩传输体积**，`docker load` 后解压体积会更大。
