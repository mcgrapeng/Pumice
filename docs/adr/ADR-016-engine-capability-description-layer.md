# ADR-016: 引擎能力描述层

- 状态：提议
- 日期：2026-12-25
- 决策者：架构组
- 关联：ADR-002（插件注册表与扩展契约）、ADR-005（引擎适配层、降级链与熔断）、ADR-009（组件准入与许可）、ADR-011（API 契约）、ADR-017（页级预路由，本层的首个消费者）；前置调研见 [../research/17-mineru-default-2026.md](../research/17-mineru-default-2026.md)、[../research/18-engine-capability-surpass-2026.md](../research/18-engine-capability-surpass-2026.md)、[../research/19-file-parser-api-parity-audit-2026.md](../research/19-file-parser-api-parity-audit-2026.md)

## 背景

`PluginSpec`（`src/pumice/plugins/base.py:60`）目前只声明 `formats / license_id / handler / converter / version / dependencies / requires_* / egress / local_service / exception / encrypted / resource_limits / install_hint / output_format`。它回答「能不能加载、处理哪个格式」，不回答：

1. **这个引擎擅长哪种页**（文本层 / 版面分析 / 表格结构 / OCR / 公式）；
2. **产出哪些字段**（块级坐标 `bbox`、阅读顺序、图片区域）；
3. **代价量级**（`fast` / `standard` / `heavy`）；
4. **按页取子集的支持程度**（只能整份 / 连续区间 / 任意离散页）；
5. **对外服务协议标识**（例如 MinerU `/file_parse` 的版本）。

后果：

- `describe_engines()`（`registry.py:234`）只能输出档位与可用性；`/v1/ready` 与 `/ui/api/engines` 给不出「这个引擎能干什么、代价多重、按页能力如何」。
- ADR-002 的 NFR-EXT-2 要求插件声明能力，当前只兑现了许可/依赖/资源上限，能力部分空缺。
- 多引擎共存时选谁只能靠人为排档位（`formats.py:34` 的 `_PDF_TIER`），没有可被程序消费的能力事实。
- ADR-017 的预路由需要按页型筛选候选引擎；没有能力声明就只能把「谁擅长什么」硬编码在策略表里。

约束：

- **NFR-EXT-2**：插件必须声明能力。承载点只能是注册表（ADR-002 决策：显式注册表为主、entry points 为辅）。
- **NFR-EXT-4**：插件接口向后兼容两个次版本——新字段必须有默认值，旧插件不改也能加载。
- **调研口径**（research/00 §六）：厂商自测的准确率不能作为能力声明。
- **NFR-OFF-3 / ADR-005**：能力声明是静态事实，不含耗时、随机性。
- **ADR-011**：`/v1/ready` 的响应 schema 在 baseline 里是 `additionalProperties: true`（`config/openapi-baseline.json:2313`），加键不构成 major；`/ui/api/engines` 不在 OpenAPI 基线内。

## 备选方案

### 方案 A：维持现状 / 什么都不做

- **做法**：不加字段。引擎能力靠人读源码与文档，选引擎靠改档位顺序或 `PUMICE_PDF_ENGINES`。
- **优点**：零改动；无迁移成本。
- **缺点**：NFR-EXT-2 的「能力」部分继续空缺；`/v1/ready` 与 UI 无法回答「能干什么」；ADR-017 的预路由没有可消费的声明，只能硬编码引擎名，插件一换就失效。
- **代价**：每加一个引擎都要改核心策略代码；第三方插件无法声明自身能力，只能挤进档位顺序。

### 方案 B：`PluginSpec` 增受控词表字段 + 注册点校验（选定）

- **做法**：在 `PluginSpec` 上追加 `capabilities / cost_class / page_select / protocol / probe`（全部有默认值）；词表与枚举集中在 `plugins/signals.py`；`register()` 校验词表与枚举；`describe_engines()` 透出字段。
- **优点**：单一事实源就在插件声明处；注册时即拒非法值（与 `license_id` 必填同法）；旧插件零改动；审计面（显式注册表）自然带出能力；`describe_engines` 一份实现同时喂 `/v1/ready` 与 `/ui/api/engines`。
- **缺点**：`PluginSpec` 字段继续变多（已 15 个字段）；能力是自报，可能与实现不符，需要契约测试钉住；受控词表演进要走兼容流程。
- **代价**：新增一个模块与若干断言；每加一个能力词都要同步策略表（ADR-017）与测试。

### 方案 C：独立能力清单文件（每个插件一份 JSON / entry points 元数据）

- **做法**：插件在分发包里附 `capabilities.json` 或 entry point 的 extra 元数据，加载时读文件。
- **优点**：声明与代码解耦；可被外部工具静态扫描，不需要 import 插件。
- **缺点**：**两份事实源会漂移**（代码行为变了清单没改）；内置插件也要造一个文件的拷贝；entry points 元数据没有标准承载位置（ADR-002 已指出）；安全审计面变大（文件可被替换）。
- **代价**：注册期多一次 IO 与校验；文档与实现不同步的排障成本转嫁给维护者。

### 方案 D：运行时探测推断能力（探测 handler 行为）

- **做法**：加载后对每个插件跑一组样本，根据输出块类型/坐标是否存在推断它有哪些能力。
- **优点**：能力与实际行为一致，不依赖自报。
- **缺点**：**加载期要执行不可信引擎代码**（违反 ADR-001 的隔离：服务进程不加载引擎代码）；探测本身耗时且需要样本语料；不同输入可能给出不同结论，能力不再是静态事实。
- **代价**：启动延迟、安全面变大、非确定性。不可接受。

## 决策

采用**方案 B**：**能力描述放在 `PluginSpec`，词表与枚举集中在 `plugins/signals.py`，注册点校验，`describe_engines()` 透出**。

### 受控词表与数据结构（`src/pumice/plugins/signals.py`，新模块）

```python
CAPABILITIES: frozenset[str] = frozenset({
    "text_layer",        # 能从 born-digital 文本层直接取字
    "layout",            # 版面分析（分栏/阅读顺序）
    "table_structure",   # 结构化表格（HTML 主形式）
    "ocr",               # 图像/扫描页文字识别
    "reading_order",     # 跨栏/跨块阅读顺序
    "bbox",              # 块级坐标（0..1 归一化）
    "formula",           # 公式
    "image_region",      # 图片/图表区域
    "native_structure",  # Office 结构直读（ADR-002 Office 约束）
})

COST_CLASSES = ("fast", "standard", "heavy")
PAGE_SELECT_MODES = ("none", "span", "exact")

@dataclass(frozen=True)
class PageSignal:          # 预路由信号（ADR-017 使用；本 ADR 只定义类型）
    page: int                                # 0-based
    needs_ocr: bool = False
    has_table: bool = False
    has_columns: bool = False
    is_complex: bool = False
    blank: bool = False
    reasons: tuple[str, ...] = ()
    confidence: float = 0.0

@dataclass(frozen=True)
class DocumentSignals:
    pages: tuple[PageSignal, ...] = ()
    page_count: int | None = None
    source: str = ""
```

### `PluginSpec` 追加字段（`src/pumice/plugins/base.py:60`，全部有默认值）

```python
from pumice.plugins.signals import DocumentSignals

ProbeFn = Callable[[bytes, EngineContext], DocumentSignals | None]

# PluginSpec 内：
capabilities: frozenset[str] = frozenset()  # 受控词表内；未声明 = 旧行为
cost_class: str = "standard"                # fast / standard / heavy
page_select: str = "none"                   # none / span / exact（ctx.pages 语义）
protocol: str = ""                          # 外部服务协议标识，如 "mineru-file_parse/3.2"
probe: ProbeFn | None = None                # 轻量探针；不得产出内容块
```

校验规则（落在 `registry.register()`，`registry.py:71`）：

- `capabilities` 每项必须 ∈ `CAPABILITIES`，否则 `ValueError` 拒收。
- `cost_class` ∈ `COST_CLASSES`，`page_select` ∈ `PAGE_SELECT_MODES`，否则 `ValueError`。
- `_identity()`（`registry.py:84`）纳入 `capabilities / cost_class / page_select`：同名插件重注册时这三项变了要拒绝（防元数据静默漂移）。
- `probe` 不参与 `_identity()`，也不影响 `available()`——它是可选能力，缺了不拒载。
- 不声明自评准确率 / 质量分（research/00 §六「厂商自测」）；排序偏好属于策略表（ADR-017），不属于插件自报。

### `describe_engines()` 透出形状

每个 tier member 在既有字段基础上新增（既有字段一个不改）：

```jsonc
{
  "name": "pdf-inspector",
  "available": true, "supported": true, "licenseId": "MIT",
  "requiresGpu": false, "installHint": "…", "rejectedReason": null,
  "capabilities": ["bbox", "image_region", "layout", "reading_order", "table_structure", "text_layer"],
  "costClass": "fast",
  "pageSelect": "exact",
  "protocol": ""
}
```

未加载/被拒的插件（`plugin is None`）也输出这组键，值为 `[]` / `""`，保持形状稳定；`/v1/ready` 与 `/ui/api/engines` 因为共用 `describe_engines()` 自动同口径。

### 内置插件声明清单

| 插件 | capabilities | cost_class | page_select | protocol |
|---|---|---|---|---|
| `pdf-inspector` | text_layer, layout, table_structure, reading_order, bbox, image_region | fast | exact | |
| `pdf-text` / `pdftotext` | text_layer | fast | exact | |
| `mineru` | layout, table_structure, reading_order, bbox, ocr | heavy | span | `mineru-file_parse/3.2` |
| `tesseract-pdf` / `rapidocr-pdf` | ocr | standard | span | |
| `tesseract` / `rapidocr`（图片） | ocr | standard | none | |
| `office-docx` / `office-pptx` | native_structure | fast | none | |
| `office-xlsx` | native_structure | fast | exact | |
| `markdown` | text_layer, table_structure | fast | none | |
| `html` / `mhtml` / `plain-text` | text_layer | fast | none | |
| `soffice-pdf`（转换器） | （空） | standard | none | |

依据：`pdf-inspector` 产出 `TableBlock` / `ImageBlock` / `bbox`（`pdf_inspector.py:459-500`、`pdf_blocks.py`）；`mineru` 产出 text/table + bbox，页参数为连续区间（`mineru.py:453-467`）；OCR 的 PDF 档用 `pdftoppm -f/-l` 只支持连续区间（`ocr.py:71-75`、`rapidocr.py:234-237`）；`office-xlsx` 按 `ctx.pages` 过滤（`office_xlsx.py:176`）；`office-docx`/`office-pptx` 不读 `ctx.pages`。

## 改动清单（P1，零行为变化）

| 文件 | 改动 | 位置锚点 |
|---|---|---|
| `src/pumice/plugins/signals.py`（新） | `CAPABILITIES / COST_CLASSES / PAGE_SELECT_MODES / PageSignal / DocumentSignals / validate_capability_declaration()` | 新文件 |
| `src/pumice/plugins/base.py` | `PluginSpec` 增 5 个字段；导出 `ProbeFn` | `base.py:60-87` |
| `src/pumice/plugins/registry.py` | `register()` 调校验；`_identity()` 纳入三项指纹；`describe_engines()` 每个 member 透出 `capabilities/costClass/pageSelect/protocol` | `registry.py:71-89, 234-300` |
| 内置插件（只加声明，不改逻辑） | 按上表给 `register()` 补参数 | 各插件文件 `register(...)` |
| `tests/test_plugin_pluggability.py` | 新增：非法 capability / cost_class / page_select 被拒；旧插件（不声明）仍可加载；`describe_engines` 带能力字段；`_identity` 漂移拒绝 | 追加 |
| `tests/test_ui_manage.py` | 新增：`/v1/ready` 与 `/ui/api/engines` 的能力字段同口径；既有 `defaultEngine == engines[0]` 断言不动 | 追加 |
| `frontend/src/api.ts`、`EnginePicker.tsx` | （可选，后置）`EngineMember` 增可选字段与徽标；不影响后端交付 | `api.ts:203-215` |

**明确不做**：不改路由/选择逻辑（属 ADR-017）；不改 `ParsedFile` / `Diagnostics`；不改 `plugin_hint` 语义；不声明自评质量分；不引入外部 manifest 文件；不检测「能力声明与实际是否一致」的运行时校验（靠契约测试）。

## 后果

### 正面

- NFR-EXT-2 的「能力」部分有唯一挂载点；`/v1/ready` 与 UI 能回答「能干什么、代价多重、按页能力」。
- ADR-017 的预路由可以直接消费声明，不硬编码引擎名；第三方插件走 entry points 进来也自动获得能力语义。
- `register()` 校验让非法声明在加载期就失败，而不是在路由时留下静默错误。
- 旧插件零改动（全默认值），向后兼容两个次版本的约束成立。

### 负面 / 代价

- 能力是自报，可能与实现不符（例如声明了 `bbox` 实际缺）；只能靠插件测试钉住（与 ADR-002 Office 直读约束同法）。
- `PluginSpec` 字段继续增长，插件作者要理解 5 个新字段；词表与枚举的语义变更要走兼容流程。
- `_identity` 变严后，同名插件重注册且能力不同会从「静默覆盖」变成抛错——这是行为变更（属缺陷修复）。
- 多一份词表要维护；`capabilities` 的值必须在策略表与测试中同步，否则悬空。

### 需要后续处理

- 能力声明与实际输出的一致性测试（尤其 `bbox`/`table_structure`/`image_region` 对每个引擎）。
- 词表边界：`layout` 与 `reading_order` 的区分是否足够；`formula` 当前没有引擎声明，等公式能力落地再定。
- 前端展示（徽标/筛选）后置。
- 是否允许第三方插件用 `protocol` 做版本协商，留给外部服务适配 ADR。

## 验收

| NFR / 约束 | 验证手段 |
|---|---|
| NFR-EXT-2 / 能力描述 | 单元测试：词表外 capability、非法 `cost_class`、非法 `page_select` 在 `register()` 被 `ValueError` 拒绝 |
| NFR-EXT-4 / 向后兼容 | 不声明任何新字段的最小插件可注册、可加载；既有 pluggability/router/circuit 测试全绿；`ParsedFile` 与 `schema_version` 不变 |
| 能力透出 | `describe_engines()` 每个 member 含 `capabilities/costClass/pageSelect/protocol`；被拒/未加载插件输出稳定默认值 |
| 口径一致 | `/v1/ready` 与 `/ui/api/engines` 的 `capabilities/costClass/pageSelect` 逐项相等 |
| 指纹 | 同名插件仅能力不同重注册时抛 `ValueError`；完全相同重注册仍通过 |
| 零行为变化 | 改动前后 `route()` 输出一致；既有 35 条 router/circuit/pluggability 测试通过 |
