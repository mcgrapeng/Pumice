# ADR-017: 页级预路由（策略表 + 候选计划）

- 状态：提议
- 日期：2026-12-25
- 决策者：架构组
- 关联：ADR-005（降级链与熔断，本 ADR 保持其单一路径执行）、ADR-016（能力描述层，依赖其 `capabilities/cost_class/page_select/probe`）、ADR-002（插件注册表）、ADR-010（可观测性）、ADR-011（API 契约）；前置调研同 ADR-016

## 背景

ADR-016 补上了「引擎能干什么」的静态声明，但**谁在什么时候被选中**仍是隐式顺序：

1. `route()`（`router.py:41`）从 tier0 的 `plugins` 按声明顺序逐个尝试，一页被某个引擎填上就再也不会问后面的引擎（`router.py:236-263`）。PDF 首档把 MinerU 排第一（`formats.py:34`）：只要 MinerU 可用且返回了块，即使这页是干净文本页、`pdf-inspector` 几毫秒能读完，也会全部交给 MinerU。
2. 现成的页级信号没被用起来：`pdf-inspector` 的 `extract_pages_markdown_bytes` 给出 `pages_needing_ocr / pages_with_tables / pages_with_columns / is_complex / ocr_reasons_by_page`（`pdf_inspector.py:431`），当前只在 `:477-478` 用 `needs_ocr` 把该页 `escalate`；`classify_pdf_bytes` 能轻量给出 `pdf_type / page_count / pages_needing_ocr / confidence`（实测 30 页文本 PDF 平均 3.63 ms，`extract_pages_markdown_bytes` 同文档 6.9 ms）。
3. `register_tier()`（`formats.py:379`）、entry points（`registry.py:51,137`）、`PUMICE_PDF_ENGINES`（`formats.py:41`）都能挂更多引擎，但挂进来之后只能人工调**全局**顺序，无法表达「表格页走 TSR / 扫描页走 OCR / 干净页走文本层」。

目标：在不破坏 ADR-005 单一路径执行、逐页降级、熔断的前提下，让**每页的候选引擎顺序**由「页信号 + 策略表 + 能力声明」决定，并把决策原因结构化暴露。

约束：

- **ADR-005**：只允许一条选择路径，选择逻辑与执行逻辑分离；降级逐页判定；熔断按引擎×格式。不能新增第二条 `select_engine` 通道（ADR-005 背景记录 baseline §3.3 双路径回归）。
- **NFR-OFF-3**：同一输入 + 同一镜像产出同一份内容。决策记录不得写入耗时，必须确定性。
- **NFR-PERF-1/6**：文本层 PDF P95 < 3 s、8 worker 吞吐 ≥ 50 页/s；预路由不能成为新的固定开销；干净页不能被误判进重引擎。
- **NFR-AVL-2 / NFR-CMP-5**：为什么选这个引擎、为什么换引擎，必须结构化暴露，不能只进日志。
- **NFR-SEC-12 / ADR-008/009**：不允许云端分类器或外呼路由服务；离线、气隙、无权重仍可用。
- **ADR-011**：`/v1/*` 冻结，新增字段只能是可选字段；`/v1/ready` 响应 schema 为 `additionalProperties: true`（`config/openapi-baseline.json:2313`）。

## 备选方案

### 方案 A：维持现状 / 什么都不做 —— 继续按档位顺序先到先得

- **做法**：不预路由；换引擎靠 `PUMICE_PDF_ENGINES`、`plugin` 锁定或等失败/空页升档。
- **优点**：零改动；行为完全可预测。
- **缺点**：「根据决策切换到最适合的引擎」落不了地；ADR-016 的能力声明没有消费者；多引擎共存退化成全局排队。
- **代价**：每加一个引擎都要重排全局顺序，且只能排一次。

### 方案 B：文件级重排（整份文档选一个引擎）

- **做法**：整份文档按分类结果选一个首选引擎，失败再走原降级链。
- **优点**：实现简单，不需要逐页计划结构。
- **缺点**：与 ADR-005「降级是逐页判定不是逐文件」冲突；一份混合文档（干净页 + 扫描页）只能二选一；2000 页里一页难表会让整份文档升档或重跑。
- **代价**：成本放大（撞 NFR-LIM-10），且把 ADR-005 已推翻的文件级模型又请回来。

### 方案 C：同页多引擎自评 + 仲裁（verify-and-rollback）

- **做法**：所有候选引擎都跑一遍同页，各自返回质量分/置信度，路由器比较后取最高。
- **优点**：无需静态策略；运行期事实决定。
- **缺点**：**必须先跑完同页所有引擎**——干净文本页也付 MinerU/OCR 成本，直接撞 NFR-PERF-1/6；分数来源量纲不可比（OCR 置信度 vs 版面模型伪置信 vs 文本层无分数）；research/18 §八记录全生态没有同机同语料质量对比，分数无标定依据；确定性难保证。
- **代价**：成本翻倍、结果不稳定、阈值持续校准的人力投入。作为 v2 备选保留，不作为 v1 机制。

### 方案 D：声明式策略表 + 逐页候选计划（选定）

- **做法**：
  1. `pre_route()` 读轻量探针信号，派生页标签；
  2. 按策略表（纯数据）为每页产出**有序候选列表** `PreRoutePlan`；
  3. `router.route()` 仍走唯一执行路径，按候选顺序尝试；候选耗尽回落到原档位链；
  4. 决策原因写入 `extra["engine__decision"]`（确定性、无耗时）。
- **优点**：把「选谁」从隐式顺序变成显式、可审、可测的声明；不改 ADR-005 的单一执行路径；候选只重排不新增；策略表纯数据，可 A/B 与回滚；无信号时退回现状；干净页仍可走轻量分类。
- **缺点**：两类误判（干净页送重引擎 → 慢；难页留文本层 → 质量差），需要基准语料标定；探针信号本身不全（见后果）；`page_select=span` 的引擎无法精确接离散页集合。
- **代价**：新增 `routing/` 包与 `route()` 一个入参/分支；一次语料标定；测试面新增预路由单测与不回归断言。

### 方案 E：学习型路由器（RouteLLM 式 / 小分类模型）

- **做法**：训练或调用分类器/LLM 读文档/页特征后决定引擎。
- **优点**：可能学到人工写不出的信号组合；开源可参考机制（2026-12-25 核查：RouteLLM、semantic-router 都是 LLM 路由，不是文档解析路由，不能直接依赖）。
- **缺点**：没有标注语料可训（research/18 §八）；引入权重撞 ADR-008/009（体积、许可、气隙）；推理延迟撞 NFR-PERF-1，非确定性撞 NFR-OFF-3；客户现场无法解释决策。
- **代价**：与私有化 + 气隙 + 可审计定位正面冲突。**不采用**；待策略表跑出足够带标签样本后再评估是否替换某一行规则。

## 决策

采用**方案 D**。三条边界：

1. **预路由只决定顺序，不执行、不产出内容。** 执行路径仍是 `route()`；`plugin_hint`（单引擎锁定，`router.py:448-455`）存在时不做预路由。
2. **候选只能来自当前格式已注册的档位集合**（含 entry points / `register_tier` 挂进来的），不能凭策略引入未注册或准入被拒的引擎；策略是「重排」不是「新增」。熔断 skip 与准入可用性仍由 `router.py` 检查。
3. **信号缺失或未知 ⇒ 不猜。** probe 不存在、返回 None、格式无信号支持、分类异常时，`PreRoutePlan` 为 None，整条链退回现状。

### 3.1 接口（`src/pumice/routing/`，新包）

```python
# policy.py
@dataclass(frozen=True)
class PolicyRule:
    when: frozenset[str]                   # 页标签集合，全部满足才命中（空 = 兜底）
    require: frozenset[str] = frozenset()  # 候选引擎必须声明的 capabilities；空 = 不过滤
    prefer: tuple[str, ...] = ()           # 命中后的候选顺序；() = 保持档位原顺序
    reason: str = ""                       # 写进决策记录

@dataclass(frozen=True)
class RoutingPolicy:
    version: str = "2026-12-25.1"
    rules: tuple[PolicyRule, ...] = DEFAULT_RULES

# preroute.py
@dataclass(frozen=True)
class PagePlan:
    page: int                              # 0-based
    labels: tuple[str, ...]                # 派生的页标签
    candidates: tuple[str, ...]            # 有序候选引擎；只含已注册且格式匹配的
    reason: str                            # "policy:<version>:<rule>" | "tier_default"

@dataclass(frozen=True)
class PreRoutePlan:
    policy_version: str
    source: str                            # 信号来源；空 = 无 probe
    pages: tuple[PagePlan, ...]            # 未覆盖的页走原档位链
    signals: tuple[PageSignal, ...] = ()

def pre_route(
    data: bytes,
    format_id: str,
    spec: FormatSpec,
    plugin_hint: str = "",
    skip: Sequence[str] = (),
    options: Mapping[str, Any] | None = None,
    policy: RoutingPolicy | None = None,
) -> PreRoutePlan | None: ...
```

信号→标签派生：`needs_ocr → "ocr"`；`has_table → "table"`；`has_columns` 或 `is_complex → "layout"`；`blank → "blank"`；否则 `"text"`。规则按声明顺序匹配第一条命中。

**决策算法（确定性，无耗时、无随机）：**

1. `plugin_hint` 非空 → `None`。
2. 收集当前格式首档可用引擎（`PLUGINS` 中 `available()`、格式匹配、未被 `skip`）+ 后续档位作为回落——只用于排序，不剔除档位。
3. 调已登记引擎的 `probe`（按首档顺序，成功即止）；无 probe 或返回 None → `None`。
4. 逐页派生标签并匹配规则：
   - `require` 过滤掉未声明对应 capability 的引擎；过滤后为空则该页回原档位顺序。
   - `prefer` 中的引擎排前，其余按原档位顺序接在后面（保证候选集合不变，只变顺序）。
5. 若最终顺序与当前档位顺序相同，该页不写 `PagePlan`（视为 `tier_default`）。
6. `skip`/熔断/准入在**执行时**检查：预路由只排序，不保证可用。

默认策略表 v1（只表达能由现有信号直接判定的粗规则，阈值后续按语料标定）：

| when（页标签） | require | prefer | reason |
|---|---|---|---|
| `has_ocr` | `{"ocr"}` | 首档中声明 `ocr` 的引擎（当前无 → 原链走 OCR 档） | `signal:ocr` |
| `has_table` | `{"table_structure"}` | 首档中声明该能力的引擎排前（当前 = MinerU） | `signal:table` |
| `layout`（分栏/复杂版面） | `{"layout"}` | 首档中声明该能力的引擎排前（当前 = MinerU） | `signal:layout` |
| `blank` | `{}` | 保持档位顺序（不花钱送重引擎） | `signal:blank` |
| `text` | `{}` | 声明 `text_layer` 且 `cost_class=fast` 者排前（当前 = pdf-inspector） | `signal:text` |

> 该表是起点不是结论。表格页是否跳过本地 fast 路径直上 MinerU 要看同语料基准（NFR-PERF-1 与质量门的取舍），v1 只做「能确定的不选重引擎」与「难页明确把能力引擎排前」。

### 3.2 执行层（唯一路径）

`router.route()`（`router.py:41`）只增加一个入参与一个分支：

```python
def route(..., plan: PreRoutePlan | None = None) -> RouteOutcome
```

- 传了 `plan`：每页候选顺序从 `plan.pages` 取；未列页仍按 `spec.tiers`；候选失败/空页 → 继续该页候选下一个；候选耗尽 → 回落原档位链（现有 `_gaps` 驱动）。
- **降级语义**：策略主动选中的引擎**不算 degraded**；只有「plan 候选失败后回落到档位链」「逐页升档」「渲染重建」才写 degraded。沿用 `page_escalated` / `render_ocr`，新增 `preroute_fallback`。这保证「预路由选 MinerU」不被误标降级，而「MinerU 挂了回落到文本层」会被标出（NFR-AVL-2）。
- 决策记录（确定性、无耗时）进 `extra["engine__decision"]`：

```jsonc
{
  "policy": "2026-12-25.1",
  "source": "pdf-inspector:classify",
  "pages": [
    {"page": 0, "labels": ["text"], "candidates": ["pdf-inspector", "mineru"], "reason": "policy:signal:text"},
    {"page": 3, "labels": ["table"], "candidates": ["mineru", "pdf-inspector"], "reason": "policy:signal:table"}
  ]
}
```

- 预路由信号通过 `ProgressEmitter` 发新 kind：`{"kind":"route","policy":"…","pages":[…]}`；`/timings` 的 `pages[].reason` 增加 `policy:<…>`；不改内核协议（`kernel/protocol.py` 不动）。
- 所有候选失败时的错误/事件语义保持现状（`events` 供宿主喂熔断，`router.py:341-343`）。
- **`page_select=span` 的合并约束**：MinerU 只接受连续区间（`mineru.py:453-467`）、OCR PDF 用 `pdftoppm -f/-l`（`ocr.py:71-75`）。当同一引擎的候选页离散时，实现必须按连续段合并请求（或只对连续页组排序），且不能把中间页结果混回；否则成本无界放大。此约束进 P2 的实现与测试。

## 改动清单

### P2 预路由模块（新模块 + 策略表，不接入 route）

| 文件 | 改动 | 位置锚点 |
|---|---|---|
| `src/pumice/routing/__init__.py`（新） | 导出 `pre_route / PreRoutePlan / RoutingPolicy` | 新文件 |
| `src/pumice/routing/signals.py`（新） | 信号→标签派生（纯函数，阈值集中一处）与信号校验（0 基归一、1 基输入转换） | 新文件 |
| `src/pumice/routing/policy.py`（新） | `PolicyRule / RoutingPolicy / DEFAULT_RULES`；可选读取 `PUMICE_ROUTING_POLICY` 指向 JSON；文件缺/坏 → 记录 warning 并退回默认（不静默吞） | 新文件 |
| `src/pumice/routing/preroute.py`（新） | `pre_route()` 算法 1–6；调用 probe；候选只来自已注册档位；span 合并 | 新文件 |
| `src/pumice/plugins/pdf_inspector.py` | 新增 `probe_pdf_inspector(data, ctx) -> DocumentSignals`：包装 `classify_pdf_bytes`（仅分类，不抽全文），映射 `pdf_type / pages_needing_ocr(0-based) / confidence`；`register(..., probe=probe_pdf_inspector)` | `pdf_inspector.py:536-547` |
| `tests/test_preroute.py`（新） | 确定性（同输入两次同 plan）、plugin_hint → None、无 probe → None、未知能力过滤、prefer 只重排不新增、skip 在 route 侧生效、受控词表、span 合并 | 新文件 |

### P3 接入 route + 决策遥测（行为变化的唯一入口）

| 文件 | 改动 | 位置锚点 |
|---|---|---|
| `src/pumice/router.py` | `route(..., plan=None)`；`pre_route()` 在 `route()` 开头调用（可注入便于测试）；按 plan 的候选执行与回落；新增 `degraded_reason="preroute_fallback"`；`extra["engine__decision"]`；`page_reason` 新增 `policy:*`；telemetry 的 pages/tiers 记录决策 reason | `router.py:41, 87-140, 236-263, 321-341, 395-420` |
| `src/pumice/kernel/worker.py` | 不改协议；plan 在 `route()` 内取，这里零改动 | `kernel/worker.py:70-80` |
| `src/pumice/kernel/progress.py` | 文档补充 `route` kind；无需新字段 | `progress.py:60-85` |
| `src/pumice/observability.py` | 新增 `engine_decision_total{format,engine,reason}`（纯增量；NFR-OBS-4） | `observability.py:70` 附近 |
| `src/pumice/worker.py` | 视需要把 `engine__decision` 摘要进日志/指标（不改出口结果形状） | `worker.py:507` |
| `tests/test_router.py` | 新增：plan 生效页走首个候选、候选失败回落并标 `preroute_fallback`、不提前升档、空内容出口断言不变、`engine__decision` 确定性、telemetry 守恒式仍成立 | 追加 |
| `tests/test_bench.py` | 复核 `test_corpus_parses_to_identical_results_across_builds` 仍绿，结果内容逐字节同前 | 复核 |

### P4 基准标定与策略收紧（数据驱动，不是代码重写）

| 文件 | 改动 |
|---|---|
| `tests/test_formats.py` / `tests/test_router.py` 既有断言 | 逐条核对不回归（tier 顺序不变、skip 语义不变） |
| `src/pumice/bench/runner.py` / `mineru_bench.py` | 报告增 `engine__decision` 汇总（按页标签 × 选中引擎），供阈值标定 |
| `docs/research/`（后续记录，不在本 ADR 交付） | 同语料对齐表：干净页文本层 vs MinerU 的耗时/乱码率/空页率；表格页 TEDS；据此改 `DEFAULT_RULES` 与 `PUMICE_PDF_ENGINES` 默认序 |

**明确不做**：不改 `ParsedFile` 核心字段与 `Diagnostics`；不改 `/v1/*` 必填字段或既有响应字段语义；不改 `plugin_hint` 语义；不引入模型路由/云端分类器；不把选择逻辑复制到 worker 或宿主（单一选择路径）。

## 后果

### 正面

- 每页的引擎顺序第一次由「页信号 + 能力声明 + 策略表」决定，有可审可测的落点。
- 干净文本页/空白页可不再付重引擎代价（NFR-PERF-1/6），难页与扫描页能把对应能力引擎排前。
- 决策记录确定性进 `extra`，不破坏 NFR-OFF-3；结构化暴露满足 NFR-AVL-2/5。
- 不改执行路径，ADR-005 的逐页降级、熔断、出口断言、守恒式原样保留；无信号时自动退回现状。

### 负面 / 代价

- **误判双向**：难页判成 text 留文本层 → 质量阴跌且单次不报错；干净页判成 table/layout 送重引擎 → 延迟与吞吐下降。阈值必须用语料标定。
- **轻量分类信号不可靠**：实测 30 页文本 PDF `classify_pdf_bytes` 3.63 ms、`extract_pages_markdown_bytes` 6.9 ms；但空白页场景 classify 的 `pages_needing_ocr` 返回 `[]` 而 extract 返回 `[2]`（且索引基不同：classify 0 基、extract 文档写 1 基）。v1 的 probe 只能做粗标签，真正的 `needs_ocr` 仍靠现有抽取 + `escalate` 兜底；索引基差异必须在适配器归一并有测试。
- **能力声明可能与实现不符**：声明的 `bbox`/`table_structure` 实际可能缺，靠契约测试与基准核对。
- **`page_select=span` 语义**：离散候选会连带解析中间页并被过滤，必须按 span 合并或只排连续页组，否则省下的成本又花回去。
- **策略表膨胀风险**：规则一多可审计性下降；约束默认规则 ≤ 8 条、只用词表标签与声明能力，不写文档名/客户名特例。
- **测试面变宽**：需假 probe/信号/plan，覆盖确定性、只重排不新增、plugin_hint 旁路、候选耗尽回落、skip 不被绕过。

### 需要后续处理

- 用自建基准语料做 `classify` vs `extract` 的信号一致率统计（按页型矩阵），决定 probe 是否只读 classify 还是复用已抽取结果缓存（避免同一文档被 pdf-inspector 抽两遍）。**本 ADR 不把缓存作为前提**。
- 同语料质量对比：干净页/表格页/扫描页分别跑文本层 vs MinerU 的耗时、乱码率、空页率、TEDS，回填 `DEFAULT_RULES` 阈值与 `PUMICE_PDF_ENGINES` 默认序。
- 候选集提前熔断过滤：当前只排序、执行时查 skip；下一轮把 skip 传入预路由需先解决熔断状态跨进程同源（`circuit.py:29`、`worker.py:93`）。
- 同页多引擎仲裁（方案 C）：等基准有同尺度分数后再评估。

## 验收

| NFR / 约束 | 验证手段 |
|---|---|
| ADR-005 单一选择路径 | `pre_route` 不执行插件、不写结果；执行只经 `route()`；`plugin_hint` 设置时 `pre_route` 返回 None 且行为与改动前一致（对比测试） |
| NFR-AVL-1/2 | 注入：plan 首候选抛错 → 断言走下一候选或回落档位链、`degraded=true`、`degraded_reason=preroute_fallback`；策略主动选中非首档引擎 → `degraded=false` |
| NFR-AVL-5 | 预路由后空内容页仍被拦下，既有空结果/降级断言不变 |
| NFR-OFF-3 | 同一输入两次 `route()`：`engine__decision` 逐字节相同且不含耗时字段；`test_bench.py::test_corpus_parses_to_identical_results_across_builds` 通过；结果内容与改动前一致 |
| NFR-PERF-1/6 | 基准：文本层 10 页 PDF P95 仍 < 3 s；8 worker 吞吐不降；预路由分类开销 ≤ 5 ms/文档（实测 classify 30 页 3.63 ms）；空白页不被送入重引擎 |
| NFR-OBS-4 / NFR-CMP-5 | `/metrics` 新增 `engine_decision_total` 随注入变化；`extra.engine__decision` 与 `/timings` 的 `reason` 结构化可读；无耗时混入 |
| 信号口径 | `PageSignal.page` 始终 0-based；用实测样本断言「classify 与 extract 信号不一致时走兜底」 |
| 候选集不扩权 | 策略 `prefer` 写入未注册/准入被拒/skip 的引擎名不生效；候选只来自当前格式档位的可用集合 |
| 页面子集语义 | `page_select=span` 的 MinerU 在离散页候选下不丢页、不把中间页结果混回（按 span 合并或只排连续组），耗时不因离散候选无界放大 |
