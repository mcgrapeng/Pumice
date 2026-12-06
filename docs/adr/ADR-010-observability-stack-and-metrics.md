# ADR-010: 可观测性栈与指标口径

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

可观测性域 NFR-OBS-1..9 全部是硬需求，其中 NFR-OBS-6（空结果率是一等指标）列入 P0。要解决的问题分两层：

1. **栈选型**：需要每文件一条 trace、结构化日志、可抓取的指标端点，且 OTLP 导出 + Prometheus 抓取是 NFR-OBS-5 的明文要求。
2. **指标口径**——这才是真正的差异点。交叉结论 X4 与 [../research/06-failure-modes.md](../research/06-failure-modes.md) §三证明「成功但无内容」是跨引擎通病：MinerU 空 md 仍 HTTP 200（PR#5118）、docling 空 markdown exit 0（#2311/#2846）、Unstructured 空 elements + exit 0（#4054）、marker 219 页只渲染前 ~57 页且 exit 0（#1069）。这类失败在 RED（rate/errors/duration）口径里是 **success**——状态位撒谎是静默失败的四种根因模式之一（06 §七）。同理，缺 ToUnicode CMap 导出 `(cid:N)` / U+FFFD 乱码（06 §五），跨页表被切成两张、页末句子断成两段（docling #5286、MinerU #4131），这些质量塌陷在上游没有任何一家做成指标。

[../research/03-service-architecture.md](../research/03-service-architecture.md) §六给出佐证：docling-serve 有最完整的 OTel 设计（FastAPIInstrumentor + BatchSpanProcessor + Prometheus + RQ 队列 collector），但 §6.3 明确「解析质量指标（上游空白，Pumice 需自建）」——四家上游的「质量指标」列要么是「无」，要么只记调用元数据（unstructured 记 `strategy_requested` / `strategy_used` / `ocr_used` / `table_extraction`），MinerU 只有 `/v1/usage` 的累计 pages/files/jobs。

file-parser-api 的教训（NFR-AVL-5 注记）：引擎成功但零内容直接导致下游 LLM 拿到空上下文却以为解析成功。空结果在 RAG 场景下是最危险的失败模式（NFR-OBS-6）。

## 备选方案

### 方案 A：维持现状 / 什么都不做

- **做法**：只写结构化日志，指标和 trace 等有需要再补；对齐上游现状（03 §6.1：unstructured 无 OTel、MinerU 只有进程内累计计数、Tika 无内置）。
- **优点**：零新增组件，零采集开销，开发最快。
- **缺点**：日志无法聚合、无法告警，NFR-OBS-1..5 直接不满足；空结果率只能靠人肉 grep 日志，NFR-OBS-6 要求的「面板与告警规则中同等地位」无从谈起。
- **代价**：质量塌陷在生产不可见——「成功但无内容」正是靠监控缺位才能静默扩散（X4），复刻 file-parser-api 的教训。

### 方案 B：只上 OTel 标准 RED 指标，质量指标后置

- **做法**：接入 OpenTelemetry 采集标准请求指标（QPS、错误率、延迟分位）与 trace，解析质量指标留待以后。
- **优点**：标准组件与面板模板现成，接入快；与 docling-serve 的 OTel 设计（03 §6.2）对齐。
- **缺点**：RED 口径看不到本项目最危险的失败——exit 0 + 空输出在错误率里是 0 错误；NFR-OBS-6/8/9 全部落空；「后置」在实践中通常等于永不发生，因为上游没有可抄的实现（03 §6.3）。
- **代价**：花了接入成本却仍不满足 P0 条目 NFR-OBS-6，等于方案 A 换了个更贵的外壳。

### 方案 C：OTel + Prometheus，解析质量指标作一等指标（本决策）

- **做法**：见「决策」。
- **优点**：栈选型满足 NFR-OBS-5 的明文要求且是业界标配（03 §6.2 的 docling-serve 参考实现可直接借鉴）；质量指标进面板、进告警规则，把 X4 的通病变成可聚合、可告警的信号；出口断言（NFR-AVL-5/7）与指标同源，一套判定两处使用。
- **缺点**：自定义口径没有现成模板；质量指标的阈值需要注入样本才能标定；多一个 OTel collector 要运维（详见「后果」）。
- **代价**：面板、告警规则、录制规则、语料注入全部自建自维护（详见「后果」）。

### 方案 D：商业 APM SaaS（Datadog / 云 APM 一类）

- **做法**：接入商业 APM，用它的仪表盘与告警。
- **优点**：面板与告警开箱即用，告警渠道成熟。
- **缺点**：私有化客户环境无外网（NFR-SEC-4 默认禁止出网、NFR-OFF-6 默认无遥测），数据出不了内网，方案直接不可行；即便有内网版本也引入商业许可与供应商绑定。
- **代价**：与部署前提冲突，列此方案仅作对比，不进入实质评估。

## 决策

采纳**方案 C**，与决策清单中 ADR-010 的结论一致：**OpenTelemetry + Prometheus；解析质量指标（空结果率、乱码率、跨页连续性、降级率）是一等指标，不埋在日志里。** 具体口径：

1. **Traces**：每个文件解析一条 trace，span 覆盖内容嗅探 → 引擎选择 → 解析各阶段 → 输出组装 → 持久化（NFR-OBS-1）。导出走 OTLP（NFR-OBS-5）。采集形态借鉴 docling-serve（03 §6.2）：框架自动埋点 + BatchSpanProcessor，health/metrics 端点 span 过滤掉避免噪音。
2. **Metrics**：Prometheus 抓取 `/metrics` 端点（NFR-OBS-5）。解析耗时直方图按 `format × engine × 是否降级` 打标签（NFR-OBS-3）。计数器覆盖空结果、截断、降级、告警、熔断状态、各格式错误率（NFR-OBS-4）。
3. **质量指标是一等指标**——定义后直接进面板与告警规则，不是日志字段：
   - **空结果率** `parse_empty_ratio`（命名沿用 06 §七）：终态成功但零内容的任务占比。告警条件取 06 §七 建议的「连续窗口 > 1%」。与错误率同等对待（NFR-OBS-6），且列入 P0。
   - **乱码率** `text_cjk_garble_ratio`：按页统计 `(cid:` 标记与 U+FFFD 替换字符占输出字符数的比例（NFR-OBS-8 的定义），超阈值即判该页失败并打标。
   - **跨页连续性**：表格被跨页切断、段落被截断的次数单独计数（NFR-OBS-9），计数器名建议 `page_continuity_break_total`，按 `break_type`（table / paragraph）分标签。
   - **降级率** `parse_degraded_ratio`（06 §七）+ 熔断状态 + 错误分类计数，与 NFR-AVL-2/4/8 的响应字段同源。
4. **出口断言与指标同源**：NFR-AVL-5「引擎成功但零内容判失败」与 NFR-AVL-7 出口四件套（非空 / 乱码率上限 / 未被截断 / 耗时在预算内）的判定结果直接喂给上述指标，避免判定逻辑和指标口径两套实现漂移。06 §三 的防御模式明确要求「空内容率、`(cid:`/U+FFFD 占比进 Prometheus」。
5. **告警可被程序消费**（NFR-OBS-7）：告警体为结构化 payload，不做日志文本匹配。
6. **OTel collector**：作为独立组件收 OTLP 后写入 Prometheus / trace 后端；采集失败时不把部分数据当真实下降（03 §6.2 的 all-or-nothing 快照原则），空队列/空窗口也上报零值避免指标消失。collector 本身必须进 ADR-008 的离线交付物——它也是运行组件，气隙里不能联网拉取。
7. **`tenant_id` 不作为指标标签**（裁决 ADR-007 与本 ADR 的接口）：租户维度不进时序标签，避免时序数随租户数线性膨胀（见「负面 / 代价」的基数风险条）。租户归属改由两处承载：① Prometheus **exemplar** 在样本上挂 `tenant_id`，不增加时序数量；② 结构化日志字段（NFR-OBS-2 已含 request_id / file_id，tenant 同级）。需要租户级告警时走**受控的 recording rule**（租户清单由配置显式枚举，设数量上限），而不是把 tenant_id 铺成标签维度。

### 指标清单（首批进面板与告警）

| 指标名 | 类型 | 标签 | 告警条件 | 依据 |
|---|---|---|---|---|
| `parse_empty_ratio` | Gauge / 比率 | format, engine | 连续窗口 > 1% | NFR-OBS-6、06 §七 |
| `text_cjk_garble_ratio` | Gauge / 页级比率 | format, engine, page_class | 页级超阈值即判该页失败 | NFR-OBS-8 |
| `page_continuity_break_total` | Counter | break_type(table/paragraph), format | 环比突增 | NFR-OBS-9 |
| `parse_degraded_ratio` | Gauge / 比率 | format, engine, reason | 环比上升 | NFR-OBS-4、06 §七 |
| `parse_duration_seconds` | Histogram | format, engine, degraded | P95 超 SLA | NFR-OBS-3 |
| `parse_error_total` | Counter | format, error_class(encrypted/corrupt/unsupported/empty) | 趋势突变 | NFR-OBS-4、NFR-AVL-8 |
| `circuit_breaker_state` | Gauge | engine, format | 状态转 open | NFR-OBS-4、NFR-AVL-4 |
| `truncated_total` | Counter | format, limit_id | 突增 | NFR-OBS-4、NFR-LIM-* |

表内 `page_continuity_break_total` 是本 ADR 提出的建议命名，上游无先例可抄；其余命名沿用 06 §七 的「可观测最小指标集」。告警规则与 dashboard JSON 入仓，作为 CI 可检查产物。

## 后果

### 正面

- X4 的「成功但无内容」从日志里的人肉排查项变成可告警的一等指标；NFR-OBS-6 这条 P0 需求有明确落点。
- 栈选型是业界标配：OTLP + Prometheus 都是开放标准，不绑定供应商，docling-serve 的实现（03 §6.2）可作参考实现对照。
- 出口断言与指标同源，一套判定同时满足 NFR-AVL-5/7 与 NFR-OBS-4/6/8/9，减少口径漂移。
- 乱码率与跨页连续性给了「结构保真」一个可自动化的线上信号（06 §五：乱码率是唯一可自动化的质量信号）。

### 负面 / 代价

- **指标口径自定义后没有现成 dashboard 模板**：空结果率、乱码率、跨页连续性在 Grafana 社区没有标准 panel，面板 JSON、告警规则、录制规则（长期趋势需要 recording rules）全部自写自维护，且随指标定义变更而失效。
- **质量指标需要注入样本才能验证**：乱码率必须用无 ToUnicode 的 PDF 才能拉高，跨页连续性必须用跨页表语料才有非零计数——阈值标定依赖基准语料集，而语料集构成与许可来源尚在 NFR §12「待补」清单里。指标上线初期没有真实分布可比对，阈值只能先拍后调。
- **OTel collector 本身是额外运维组件**：多一个进程要部署、监控、升级、配额；collector 挂掉时 trace 静默丢失而服务照跑，需要对「采集失败」单独告警；气隙环境里它必须随镜像离线交付（与 ADR-008 交叉），不能靠联网拉镜像升级。
- **指标基数风险**：`format × engine × 降级` 已是多维标签，若再叠加 `tenant_id`（NFR-SEC-1 多租户）或错误子类，时序数会放大；需要标签白名单与租户维度上限策略，否则 Prometheus 内存先于业务出问题。
- **出口检测有热路径开销**：乱码扫描（全字符扫描 `(cid:` / U+FFFD）、跨页对账（parse 层 vs 序列化层差集）落在每次解析的出口路径上，与 NFR-PERF 目标冲突时需要抽样或异步化——抽样又会削弱 NFR-OBS-8 的逐页判定。

### 需要后续处理

- 标定三组阈值：空结果率（06 §七 建议 >1% 连续窗口）、乱码率页级阈值、跨页连续性基线——全部依赖基准语料集，与 NFR §12 待补项联动。
- Grafana dashboard JSON 与告警规则入仓，作为 CI 可检查的产物（NFR-OBS-6 的验收要断言「面板与告警规则中同等地位」，规则必须是文件而不是点击出来的配置）。
- collector 部署形态（sidecar vs 独立 Deployment）随 ADR-004 与部署拓扑（03 §对 Pumice 的含义：三段式 API / 队列 / Worker）一起定。
- 质量指标是否进响应体：ADR-003 已定字段面在 `1.0.0` 冻结，响应体只放跨格式通用的质量信号，格式特有指标走观测端点（metrics）不进契约面——两者的分工随 ADR-003 的字段面一并落定。
- 06 §七 列的其余最小指标（`xref_repair_count`、`stage_p95_seconds`、`worker_oom_restart_total` 等）按同一套 OTel → Prometheus 通道逐步补齐，不另起炉灶。

## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md)：

| 条目 | 验证手段 |
|---|---|
| NFR-OBS-1 | 解析一个文件，断言 trace 存在且 span 覆盖五个阶段、层级完整 |
| NFR-OBS-2 | 断言日志为结构化格式，且含 request_id / file_id / format / engine / warnings / duration 全部字段 |
| NFR-OBS-3 | 抓取 `/metrics`，断言耗时直方图标签维度含 format × engine × degraded |
| NFR-OBS-4 | 注入空结果 / 截断 / 降级 / 熔断场景，断言对应计数器变化 |
| NFR-OBS-5 | 起 OTLP collector，断言收到 span 与 metric；Prometheus 抓到 `/metrics` |
| NFR-OBS-6 | 断言空结果率指标在仓库内的 dashboard JSON 与告警规则文件中均存在（与错误率同等地位），非仅日志字段 |
| NFR-OBS-7 | 触发告警，断言告警体为可解析的结构化 payload |
| NFR-OBS-8 | 对无 ToUnicode 的 PDF 注入，断言乱码率指标升高且该页被标记为失败 |
| NFR-OBS-9 | 注入跨页表 PDF，断言 `page_continuity_break_total`（table 类型）计数 > 0 |
| 联动 NFR-AVL-5 | 构造空结果引擎，断言不返回 success，且空结果计数器 +1（同一次判定的两个出口） |
| 联动 NFR-OBS-7 / X4 | 断言告警可程序消费：测试直接反序列化告警 payload 取到指标名与阈值，不解析文本 |

注入语料最小集：无 ToUnicode PDF、跨页表 PDF、页末截断段落 PDF、扫描版（无文本层）PDF、加密 PDF 各一份，进 CI 作为质量指标的回归用例——这些用例同时服务出口四件套（NFR-AVL-7）与本 ADR 的指标验收。
