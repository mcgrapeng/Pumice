# 06 · 失败模式与生产教训：上线前必须防的坑清单

盘点日期：2026-12-05。方法：GitHub REST issue/PR、OSV/GitHub Advisory CVE、上游源码 raw 与官方文档。只采信一手来源；每条附 URL。对照基线是 file-parser-api 的生产事故清单（见 [baseline-file-parser-api.md](../baseline-file-parser-api.md)）。许可细节见 [licenses.md](licenses.md)，本文不重复。

## 结论要点

1. **上游没有统一安全基线**。docling 已做 ZIP 解压预算 + defusedxml；markitdown 的 zip 预算刚合不久；MinerU 的 OOXML defusedxml 修复 PR #5405 **关闭未合入**，现树 `defusedxml`=0；python-pptx Zip Slip 至今未修。**引擎外的防御必须由 Pumice 自建，不能假设引擎防了**。
2. **"成功但无内容"是跨引擎的通病**，且形态高度一致：HTTP 200 / exit 0 + 空字符串/空列表。MinerU 曾直接写 0 字节 .md（PR #5118 才 fail loudly）；Unstructured fast 路径把加密 PDF 吞成空元素（PR #4812）；marker 对畸形 HTML **静默丢掉后 ~150 页且 exit 0**（#1069）。file-parser-api 的同类 bug 不是孤例。
3. **Excel 幽灵宽 Cell 有独立旁证**：RAGFlow 用真实 PR #21691 修了"inflated dimension → phantom columns"；pandas #40569 记录 openpyxl 引擎读爆内存。openpyxl `read_only` 防 `_cells` 累积，**防不住伪造 dimension 的 O(rows×cols) 填充与 sharedStrings 全表载入**，官方逃生口是 `reset_dimensions()`。
4. **恶意 PDF 的算法复杂度 DoS 是 CVE 级问题**：pypdf 循环 `/Prev`、EOF 卡 xref、outline 爆内存、数组深嵌套 RecursionError 连续多年出 GHSA；pdfminer 矢量图页无上界（20 万 path ≈ 12.5s / 265MB）；pdfminer.six 还有 pickle RCE（CVE-2025-64512）。
5. **加密文档各引擎策略分裂**：docling 加密 PDF ≈ 损坏 PDF 无法区分（#4829）；markitdown 把 IRM/密码 Office 报成 `File is not a zip file`（PR #2754）；Unstructured fast 曾把 `PDFPasswordIncorrect` 吞成空成功；python-pptx/docx 干脆不支持密码。**Pumice 必须在网关层统一分类错误码：encrypted / corrupt / unsupported / empty**。
6. **文本层质量坑集中在 CID/ToUnicode**：pdfminer `(cid:N)` 与单字节 ToUnicode 吞文本（#746/#1306）；marker 无 ToUnicode 的"说谎 glyph"产出貌似合理的乱码并绕过 bad-block 检测（#1105）；PyMuPDF 中文整页乱码（#3945）；MinerU hybrid 对无 ToUnicode 方正字体乱码而 VLM 正常（#4742）。**`(cid:`/U+FFFD 占比是可观测的金指标**。
7. **静默失败的根因模式只有四种**：裸 `except`/logger-only（pypdf 默认 `strict=False` 只 warning；pdfminer 坏 xref 走 fallback 只 `log.debug`）；状态位撒谎（docling VLM 失败报 SUCCESS，#4010/#5592）；启发式提前截断（pdfminer ASCII85 `~>EI` 吞掉页尾，#1316；markitdown 同类 #1870）；渲染器吞数据（marker #1069）。
8. **性能悬崖集中在四类输入**：CAD 矢量页（pdfminer #1311）、共享 /Resources 的大扫描件（PyMuPDF #5260 O(列表×页)）、大 pptx（python-pptx #644 递增变慢）、大 xlsx（113MB → 17GB，amd/ai-pc-evals #150）。**PyMuPDF/pdfminer/pypdf/python-pptx 均无内置 timeout，必须进程级掐死**；docling `document_timeout` 也不覆盖 enrichment（#5547）。
9. **跨页切断是确定性 bug 不是玄学**：docling PR #5591（页末数字后 join）、#5286（续页 bbox 用错页高）；MinerU #4131 References 拆散、#5345 跨页嵌套表拆两张。下游按句/按表消费时句子不完整、表翻倍。
10. **对 Pumice 的一句话**：把引擎当不可信组件——入口做 ZIP/XML/大小/深度预算与加密分类，出口做「空内容 / 乱码率 / 截断 / 耗时」四件套断言与结构化降级标记（继承 ParserContext 的 `warn`/`mark_truncated`），解析放带 cgroup 的 worker 并强制 wall-clock timeout。

---

## 〇、file-parser-api 生产事故 ↔ 上游证据对照

下表把既有生产教训逐条钉到上游 issue/CVE/源码上，证明这些坑不是调用姿势问题，而是生态级缺口。Pumice 迁移时每一条都要变成回归用例。

| file-parser-api 生产教训 | 上游同类证据 | 上游是否已修 | Pumice 动作 |
|---|---|---|---|
| XLSX 幽灵宽 Cell 洪泛（openpyxl 按 max_row×max_column 铺开） | openpyxl `bind_cells` 逐 `<c>` 物化；RAGFlow PR #21691 实测 4 真实列→16384；pandas #40569 读爆内存 | 部分（下游各修各的，openpyxl 默认不变） | 入口预检 dimension + `read_only`+`reset_dimensions` + 硬 cap |
| 采集器 `iter_rows` 漏传 `max_col` 直接触发洪泛 | 同上：openpyxl 默认不限列（tutorial 明确警告滚动访问会全进内存） | 否（默认行为） | 采集层签名强制 `max_col`；测试用伪造宽 sheet 卡死 |
| `dimension` 引用需按范围解析，否则流式快路径失效 | RAGFlow PR #21691「inflated XLSX dimensions → phantom columns」 | 下游已修 | 解析 dimension 时截断到真实数据范围 |
| 迭代器合并区间提取时 `iterparse` events 必须是元组 | 未找到上游同构 issue（属调用约定）；defusedxml/lxml 侧是实体解析面 | 不适用 | 单测锁死 events 类型；类型错时抛而非静默 |
| 陈旧 `.so` 遮蔽 `.py`（本地改动不生效） | 构建/部署问题，非解析引擎问题 | 不适用 | CI 校验 import 来源路径；镜像构建后跑指纹测试 |
| PPTX image_index wiring（漏调 injector、别名不匹配、fallback 缺 PICTURE walk）→ 图片索引 0 变 19 | python-pptx 静默跳过/丢媒体类 issue 多发（#1142、PR#1163） | 部分 | 与 OOXML 原始关系文件对账图片数量与索引 |
| `strip_local_paths` 未生效，OCR 回显本地路径 → LLM 截断 presigned URL | 属本服务出口净化问题；上游无对应 | 不适用 | 出口统一路径净化 + 测试断言正则 |
| PPTX `shape_type` 判断错误导致生产事故 | python-pptx 枚举/属性演化无强类型保证 | 不适用 | shape 分支用显式枚举表 + 未知类型告警不吞 |
| （对应）加密 PDF 分类不清 | docling #4829、Unstructured PR#4812、markitdown PR#2754 | 上游修复多未合 | Pumice 网关层预检分类，不依赖引擎错误文案 |
| （对应）成功但零内容 | MinerU PR#5118、marker #1069、docling #2311 | 逐个修复中 | 网关出口断言，不信引擎状态位 |

---

## 一、恶意与畸形文件

**上游防护总览**（截至 2026-12-05）：docling 是防护最完整的（ZIP 预算 + defusedxml + `ArchiveLimitError`）；markitdown 补上了 ZIP 分块与配额；pypdf 连年出 GHSA 并开始加递归/深度护栏；**MinerU 的 defusedxml PR #5405 关闭未合入、python-pptx Zip Slip 未修、pdfminer pickle RCE 需升级**——三家都指望不上。字体炸弹、超深表格无专项上游 issue。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| OOXML 内嵌嵌套实体 DTD，类型探测阶段指数展开 OOM/CPU 打满 | stdlib 默认 XML 解析，且在 suffix 白名单检查**之前**解析 `_rels/.rels`（CWE-776） | MinerU | 换 defusedxml；**PR #5405 关闭未合入**，现树无 defusedxml——Pumice 必须自挡 | [MinerU#5405](https://github.com/opendatalab/MinerU/pull/5405) |
| 小 ZIP 解压占满内存（61KB→60MiB，多层嵌套全展开） | `ZipConverter` 整成员 `read()` 进内存，无 member/total/depth/ratio 上限 | markitdown | main 已加 `ArchiveLimits`（分块读 + 实测解压字节）；#2849/#1661/#2797 | [markitdown#1514](https://github.com/microsoft/markitdown/issues/1514) · [PR#2849](https://github.com/microsoft/markitdown/pull/2849) · [issue#1661](https://github.com/microsoft/markitdown/issues/1661) · [PR#2797](https://github.com/microsoft/markitdown/pull/2797) |
| OOXML/EPUB ZIP 炸弹 | 成员解压无预算（上游已修） | docling | `docling/backend/utils/archive_limits.py` 读 central directory 声明大小即拒；epub 用 defusedxml + `ArchiveLimitError` | [archive_limits.py](https://github.com/docling-project/docling/blob/main/docling/backend/utils/archive_limits.py) · [epub_backend.py](https://github.com/docling-project/docling/blob/main/docling/backend/epub_backend.py) |
| 恶意 `.pptx` 的 `../` 导致包外读写（Zip Slip / CWE-22） | `PackURI` 不拒 `../`，`_DirPkgReader`/`_ZipPkgWriter` 越界 | python-pptx ≤1.0.2 | **上游未修**（issue open，CVE 申请中）；Pumice 解包时自行校验成员路径 | [python-pptx#1137](https://github.com/scanny/python-pptx/issues/1137) |
| 恶意/截断/加密 DOCX 触发 `zlib.error`/`EOFError`/`RuntimeError` 未捕获崩溃 | `PackageReader` 不包装 zipfile/zlib 原生错误 | python-docx | #1562 拟统一包成 `PackageNotFoundError`（仍 open）；网关层兜底捕获 | [python-docx#1561](https://github.com/python-openxml/python-docx/issues/1561) · [#1562](https://github.com/python-openxml/python-docx/issues/1562) |
| crafted `.xlsx` XXE 读本地/远程实体 | 默认解析外部实体 | openpyxl 2.4.1（CVE-2017-5992） | 确认现代版已修；入口统一走 defusedxml/禁实体 | [GHSA-chqf-hx79-gxc6](https://github.com/advisories/GHSA-chqf-hx79-gxc6) |
| `iterparse()`/`ETCompatXMLParser()` 默认可 XXE 读本地文件 | 5.0 只改主解析器默认，漏了这两个入口；`no_network=True` 默认开但不防 `file://` | lxml（CVE-2026-41066） | 6.1.0 起默认 `resolve_entities='internal'`；旧版显式关 | [GHSA-vfmq-68hx-4jfw](https://github.com/advisories/GHSA-vfmq-68hx-4jfw) |
| crafted DOCX XXE | 默认实体解析 | python-docx <0.8.6（CVE-2016-5851） | 现版 `docx/oxml/parser.py` 用 `resolve_entities=False` | [GHSA-34wj-p5jm-2p96](https://github.com/advisories/GHSA-34wj-p5jm-2p96) · [parser.py](https://github.com/python-openxml/python-docx/blob/master/src/docx/oxml/parser.py) |
| PDF 循环 `/Prev` xref、EOF 卡 xref → 无限循环 | 缺 visited 集/递归护栏 | pypdf（CVE-2026-27628、CVE-2026-113794） | 升级 ≥6.7.2 / ≥6.20.0；进程级 timeout + ulimit | [GHSA-2rw7-x74f-jg35](https://github.com/advisories/GHSA-2rw7-x74f-jg35) · [GHSA-39mj-jf6j-2qj3](https://github.com/advisories/GHSA-39mj-jf6j-2qj3) |
| outline 海量/深嵌套 → 长耗时 + 大内存 | 无配额地展开书签树 | pypdf（CVE-2026-84310） | 升级 ≥6.16.1；不读 outline 或设上限 | [GHSA-23w6-3w8w-8484](https://github.com/advisories/GHSA-23w6-3w8w-8484) |
| 嵌套 object stream / 数组深递归 → `RecursionError` | 解析无深度上限 | pypdf #4582/#4427 | PR #4592 引入 `object_stream_maximum_depth`（默认 100） | [pypdf#4582](https://github.com/py-pdf/pypdf/issues/4582) · [PR#4592](https://github.com/py-pdf/pypdf/pull/4592) · [#4427](https://github.com/py-pdf/pypdf/issues/4427) |
| Form XObject 环 / 间接对象环 → RecursionError 崩溃 | `do_Do`/`getobj` 无环检测 | pdfminer.six #1113（closed）、#1328（open） | 升级/打补丁；worker 隔离防拖垮进程 | [#1113](https://github.com/pdfminer/pdfminer.six/issues/1113) · [#1328](https://github.com/pdfminer/pdfminer.six/issues/1328) |
| 恶意 PDF 指定 `.pickle.gz` CMap 路径 → 任意代码执行 | CMap 加载器 `pickle.loads` | pdfminer.six（CVE-2025-64512 / CVE-2025-70559） | **必须升级**；属解析链高危，优先于功能补丁 | [GHSA-wf5f-4jwr-ppcp](https://github.com/advisories/GHSA-wf5f-4jwr-ppcp) · [GHSA-f83h-ghpp-7wcc](https://github.com/advisories/GHSA-f83h-ghpp-7wcc) |
| CAD/工程图单页数十万 path → 时间与内存无上界 | 每 path 物化 `LTLine/LTRect/LTCurve` 全留 layout 树，`LAParams` 无法限流（20 万 path ≈ 12.5s / 265MB） | pdfminer.six | 页级 path 计数/时间上限；超限丢 vector 或走 OCR | [#1311](https://github.com/pdfminer/pdfminer.six/issues/1311) |
| 15.8 万 PDF 对象页直接顶爆内存 | 对象全量物化 | pdfminer.six | 对象数/页预算；换有配额的引擎 | [#859](https://github.com/pdfminer/pdfminer.six/issues/859) |
| 大量 MCID 的 tagged PDF 上 `get_pixmap()` 永不返回；长不可断 CJK 文本 Story 死循环 | 线性扫描/排版循环无预算 | PyMuPDF/MuPDF | 版本升级；渲染 wall-clock timeout | [#5125](https://github.com/pymupdf/PyMuPDF/issues/5125) · [#5119](https://github.com/pymupdf/PyMuPDF/issues/5119) |
| PyMuPDF 1.26.5 `_main_.py` get 路径穿越任意写 | 缺路径规范化 | PyMuPDF（CVE-2026-3029） | 升级 ≥1.26.6 | [GHSA-cxqh-p2w9-fmr7](https://github.com/advisories/GHSA-cxqh-p2w9-fmr7) |
| defusedxml 只防 XML 向量，不防 zip bomb/字体/深表格 | 文档明列攻击面；`forbid_dtd` 默认 False | defusedxml | 当作 XML 层专用件，ZIP/字体/递归另设预算 | [defusedxml attack-vectors](https://github.com/tiran/defusedxml#attack-vectors) |

**上游明确不防 / 缺口（属推断，无专项 issue）**：字体炸弹（仅 MuPDF 近邻 TTF cmap OOB 修复 [mupdf#93](https://github.com/ArtifexSoftware/mupdf/pull/93)）、超深嵌套表格专项、openpyxl zip-slip 专项。Pumice 须自建这三类预算。

**补充说明（为什么"类型探测"是最危险的阶段）**：MinerU 的 billion laughs 之所以在上传瞬间就 OOM，是因为后缀识别要读 `_rels/.rels`，而这一步发生在任何格式白名单校验之前——**内容嗅探本身就是一个解析动作**。Pumice 的入口必须做到"先按魔数/后缀分流，再按容器类型选择受限解析器"，不能先解 ZIP 再看内容。

**补充说明（解包 vs 解析的边界）**：ZIP 炸弹的防御必须在"解包"层而不是"解析"层——docling 的 `archive_limits.py` 是典型做法：读 central directory 里声明的解压大小，超限即拒；markitdown PR #2849 进一步在解压过程中按真实字节计数（因为 header 大小可以撒谎）。Pumice 若自己解 OOXML，两个都要做：声明值预检 + 实测值熔断。

## 二、加密与受保护文档

**策略分裂图**（同一份加密 PDF 喂不同引擎）：

| 引擎 | 检测 | 处理策略 | 可区分错误？ |
|---|---|---|---|
| pypdf | `PdfReader(password=)` / `WrongPasswordError` | 显式解密 API | 是（代码级） |
| PyMuPDF | `needs_pass` / `is_encrypted` / `authenticate()` | 尝试解密；权限位另有坑 | 大体是 |
| docling | 笼统 `DocumentLoadError` | 拒收；可传 password 选项 | **否**（#4829 加密≈损坏） |
| markitdown | 直接 `ZipFile` 打开失败 | 报 `File is not a zip file` | **否**（PR#2754 修复未合） |
| Unstructured | fast 路径 catch `PDFPasswordIncorrect` | 吞成空元素（PR#4812 修复） | **曾否，修复后是** |
| python-pptx / python-docx | 无 password API | 打不开 | 无分类 |
| MinerU | pypdfium2 `Data format error` | 与损坏难分 | **否**（#3444 间接证据） |

**结论**：没有一家默认"尝试解密 → 失败则 OCR 兜底 → 最后才拒收"的完整流水线。Pumice 必须在引擎前做统一预检（`encrypted` / `corrupt` / `ok`），错误码进入 `ParsedFileMetadata` 而不是散落在日志。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| 加密 PDF 与损坏 PDF 报同一类 `DocumentLoadError`，调用方无法区分 needs-password | #1920 只在 pypdfium2 路径保留 cause（#3757）；docling-parse 路径仍是笼统 RuntimeError | docling | 传 `options.password`（SecretStr）；#4829 open、#4833 fix open——**拒收但不分类** | [docling#4829](https://github.com/docling-project/docling/issues/4829) · [#1920](https://github.com/docling-project/docling/issues/1920) · [PR#4833](https://github.com/docling-project/docling/pull/4833) |
| IRM/密码 Office 被报成 `File is not a zip file` | 加密 OOXML 是 OLE+EncryptedPackage，不是 ZIP；直接 `ZipFile` 打开 | markitdown Docx/Xlsx/Pptx | PR #2754 `_raise_if_encrypted()` 检 OLE 签名（open）；PDF 密码参数 PR #1629（open） | [markitdown PR#2754](https://github.com/microsoft/markitdown/pull/2754) · [PR#1629](https://github.com/microsoft/markitdown/pull/1629) |
| 无密码的加密 PDF 在 fast 路径返回**空元素列表且 exit 0**（`PDFPasswordIncorrect` 被吞） | fast 策略 catch 文本层错误后不抛 | Unstructured `partition_pdf` | PR #4812 让 fast 抛出；hi_res/auto 可走 OCR。**Pumice 不能信 exit 0** | [PR#4812](https://github.com/Unstructured-IO/unstructured/pull/4812) |
| 加密 pptx/docx 打不开 | 库无 password API | python-pptx #668 open；python-docx #591 closed「不支持」 | 只能上游解密后再喂，或显式返回 `unsupported_encrypted` | [pptx#668](https://github.com/scanny/python-pptx/issues/668) · [docx#591](https://github.com/python-openxml/python-docx/issues/591) |
| `needs_pass`/`is_encrypted` 可判；仅权限限制（user password 空）的 PDF 可能被当成未加密 | MuPDF 在空口令时不置 encrypted 标志 | PyMuPDF | `authenticate(password)` 显式尝试；权限检测单独做 | [#3865](https://github.com/pymupdf/PyMuPDF/issues/3865) · [PyMuPDF Encryption docs](https://pymupdf.readthedocs.io) |
| `PdfReader(password=...)` 显式解密，失败 `WrongPasswordError` | 有完整 API | pypdf `_handle_encryption` | 作为统一解密尝试层之一 | [pypdf/_reader.py](https://github.com/py-pdf/pypdf/blob/main/pypdf/_reader.py) |
| PDF 走 pypdfium2，加密与格式损坏都可能报 `Data format error`，难分类 | 错误信息不区分 | MinerU #3444 | 网关层在喂引擎前用 pypdf/PyMuPDF 预检加密位 | [MinerU#3444](https://github.com/opendatalab/MinerU/issues/3444) |

**策略结论**：上游主流是「能传密码就传，否则拒收」，**没有一家默认尝试解密或自动走 OCR 兜底并给出可区分错误码**。Pumice 必须在引擎前做统一预检（`encrypted` / `corrupt` / `ok`），错误码进入 `ParsedFileMetadata` 而不是散落在日志。

## 三、解析结果为空或截断（成功但无内容）

**为什么这是最危险的一类**：file-parser-api 已知 bug 类型里，"引擎返回零内容但状态是成功"直接导致下游 LLM 拿到空上下文却以为解析成功——静默的质量塌陷比显式报错更难发现。上游对"空"的定义并不一致，下表是扫描版 PDF（无文本层）与真失败两类输入在各引擎的默认行为：

| 引擎 | 扫描版 PDF（无文本层） | 解析失败 | 是否给出"需 OCR"信号 |
|---|---|---|---|
| PyMuPDF `get_text()` | 返回 `""` | 抛异常或空页 | 否（#5017 抱怨没有可靠检测 API） |
| pdfminer `extract_text()` | 返回 `""` | 多数吞成空/降级 | 否 |
| pypdf `extract_text()` | 返回 `""` | `strict=False` 下 warning+空 | 否 |
| docling 默认 | 空 markdown 或触发 OCR 配置 | 部分报错（#4829 加密不可分） | 部分（取决于 pipeline 配置） |
| Unstructured fast | 空 elements + exit 0（#4054） | 曾吞加密（#4812 修复） | 曾否 |
| MinerU | 走 OCR 路径（视配置） | 空 md + 200（PR#5118 修复） | 曾否 |
| marker | 视 mode | 渲染层可静默截断（#1069） | 否 |

**共同模式**：没有一家在默认路径上把"零内容"当成需要显式上报的事件。Pumice 的出口断言必须与引擎状态位解耦。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| `/file_parse` HTTP 200 + `md_content:""`，落盘 0 字节 .md，无异常无警告 | `cli/common.py` `_process_output` 直接落盘 `union_make()` 返回值 | MinerU | PR #5118 改为"有页却空内容则 fail loudly"（**必须带上这个部署**）；网关再加空内容率 metrics | [PR#5118](https://github.com/opendatalab/MinerU/pull/5118) · [issue#5113](https://github.com/opendatalab/MinerU/issues/5113) |
| 默认配置对某 PDF 返回空 markdown（exit 正常） | 文本层/布局路径静默失败 | docling #2311；另 #2846 全布局模型空 md | 转换后断言 doc 非空；空 md 强制 degraded | [#2311](https://github.com/docling-project/docling/issues/2311) · [#2846](https://github.com/docling-project/docling/issues/2846) |
| RapidOCR 失败只打 `WARNING \| RapidOCR returned empty result!` 继续"成功" | OCR 空结果未升级为错误 | docling #2879 | OCR 空结果 → 错误或触发二次引擎 | [#2879](https://github.com/docling-project/docling/issues/2879) |
| 219 页 PDF 只输出前 ~57 页 markdown，**exit 0**，无 warning | `renderers/markdown.py` 整文档 HTML 过 BeautifulSoup `html.parser`，畸形标记后静默停止发射 | marker #1069 | 渲染后页数/字节数与输入对账；非零退出 | [#1069](https://github.com/datalab-to/marker/issues/1069) |
| 无 layout blocks 的页 `page.children=None`，后续 proc 崩或跳过 | fast 模式未初始化空页 | marker #1150 | 空页显式建空列表并计数 | [#1150](https://github.com/datalab-to/marker/issues/1150) |
| VLM API timeout/网关错误 → 空页却报 SUCCESS，`errors` 为空 | 空结果被当成成功 | docling PR#4010（UNSPECIFIED→PARTIAL_SUCCESS）；#5592 vLLM repetition stop 报满成功 | 升级相关 PR；服务层对"页全空"单独计数 | [PR#4010](https://github.com/docling-project/docling/pull/4010) · [#5592](https://github.com/docling-project/docling/issues/5592) |
| 含图 PDF `partition()` 返回空 elements 且 exit 0 | 无文本层时 fast 不产元素 | Unstructured #4054 | 空结果显式报错或强制 OCR 路径 | [#4054](https://github.com/Unstructured-IO/unstructured/issues/4054) |
| 旋转 90/180/270 页 `to_markdown()` 返回空；无文本层 `get_text()==""` 且无可靠检测 API | 启发式失效；空字符串无信号 | PyMuPDF #5322、#5017 | `len(get_text())==0` + 页图像密度 → 提示需 OCR | [#5322](https://github.com/pymupdf/PyMuPDF/issues/5322) · [#5017](https://github.com/pymupdf/PyMuPDF/issues/5017) |
| XLSX 公式无 cached value → 公式格与空格不可分，整行脱落无信号 | cached-value 模式读取 | Unstructured #4637 / PR#4646 | 按 sheet 发告警；公式格单独标记 | [#4637](https://github.com/Unstructured-IO/unstructured/issues/4637) · [PR#4646](https://github.com/Unstructured-IO/unstructured/pull/4646) |
| PDF 内联图 `BI…EI` 后文本被静默丢弃 | 解析器把图后内容当图像数据 | markitdown #1870 / PR#2556；pdfminer #1316（`~>EI` 无空格回归） | 逐页字节数对账；升级 | [markitdown#1870](https://github.com/microsoft/markitdown/issues/1870) · [pdfminer#1316](https://github.com/pdfminer/pdfminer.six/issues/1316) |
| 页内截图文字因 OCR 对比度门 <0.17 被静默丢弃；born-digital 文本层被模型输出静默替换 | 门控与替换无分歧标记 | MinerU #5800、#5705 | 对比度阈值可观测；替换 diff 告警 | [#5800](https://github.com/opendatalab/MinerU/issues/5800) · [#5705](https://github.com/opendatalab/MinerU/issues/5705) |
| 布局标签吞掉整行（parse 有字、md 无字） | `page_header`/`key_value_region` 被丢弃 | docling #4917、#2846 | parse 与 md 行差集告警 | [#4917](https://github.com/docling-project/docling/issues/4917) |
| 长表格字段被截断 | 表序列化截断 | docling #278 | 截断必须打 `mark_truncated`，不可静默 | [#278](https://github.com/docling-project/docling/issues/278) |

**防御模式（可直接落地）**：① 出口断言——`页数>0 ∧ 字符数==0` 或 `文件>阈值 ∧ 内容<阈值` → `degraded`；② 与引擎状态位解耦，网关不信 200/exit 0；③ 继承 ParserContext `warn`/`mark_truncated`；④ 空内容率、`(cid:`/U+FFFD 占比进 Prometheus。

## 四、表格与 Excel 的资源爆炸

**openpyxl `read_only` 能力边界**（源码级，3.1.x）：

| 行为 | 普通模式 | read_only 模式 | read_only + reset_dimensions |
|---|---|---|---|
| `_cells` 字典累积 | 全量物化每个 `<c>` | 每行生成后即弃 | 同 read_only |
| 伪造 dimension 按列铺 EMPTY_CELL | 是（幽灵宽） | **仍是 O(rows×cols) CPU** | 由调用方自设 cap 后可控 |
| 按 max_row 补空行 | 是 | **是** | 由调用方自设 cap 后可控 |
| sharedStrings 全表载入 | 是 | **是**（`read_string_table` 注释明说） | 仍是——需另设条数上限 |
| style 表全量 | 是 | 是 | 是 |
| 与 cell 对象级访问兼容 | 是 | 否（只顺序） | 否 |

结论：`read_only` 只解决"内存被 cell 对象吃光"，不解决"CPU 被伪造维度吃光"，也不解决"共享字符串/样式吃光"。三者都要单独设限。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| 伪造/撑大的 `<dimension>` → 幽灵列洪泛（4 真实列变 16384） | 按 dimension 铺开网格；样式刷出来的空 `<c>` 也被物化 | openpyxl + 下游（RAGFlow 实测） | 解析前校验/截断 dimension；只读有值坐标 | [RAGFlow PR#21691](https://github.com/infiniflow/ragflow/pull/21691) |
| `bind_cells()` 对 sheet XML 每个 `<c>` 建 `Cell` 进 `_cells`——一行可物化 16384 个 | 普通模式全量物化 | openpyxl `worksheet/_reader.py` | **绝不按 max_row×max_col 网格遍历**；对照 file-parser-api：`iter_rows` 漏 `max_col` 同根 | [openpyxl tutorial: Accessing a cell](https://openpyxl.readthedocs.io/en/stable/tutorial.html#accessing-a-cell) |
| `read_only` 能防 `_cells` 累积，**防不住**：① 按伪造 dimension 每行填 `EMPTY_CELL`/补空行（仍 O(rows×cols) CPU）；② sharedStrings `read_string_table` 全表载入；③ style 表 | 流式只对单元格 XML，不对维度假设与共享表设限 | openpyxl `_read_only.py`、`reader/strings.py` | 打开后立刻 `reset_dimensions()`，自行设 `max_row/max_col` 硬上限；sharedStrings 条数上限 | [reset_dimensions 文档](https://openpyxl.readthedocs.io/en/stable/optimization.html) · 源码 `openpyxl/worksheet/_read_only.py` |
| `pd.read_excel` 卡死/内存爆 | openpyxl 引擎全量物化 | pandas #40569；改进 PR #41767 | 大文件走 calamine/流式；Pumice 不要用 pandas 读大 xlsx | [pandas#40569](https://github.com/pandas-dev/pandas/issues/40569) · [PR#41767](https://github.com/pandas-dev/pandas/pull/41767) |
| 30–35MB xlsx 读+写回内存高企，read_only/write_only 不能同时用 | 读写一体必须物化 | openpyxl（fork tracker #49） | 拆读/写管道；或换 Rust 引擎 | [felipe-prenholato/openpyxl#49](https://github.com/felipe-prenholato/openpyxl/issues/49) |
| 113MB xlsx 单进程吃 17GB（1–60MB 正常，非线性） | 样式/共享表/维度放大 | amd/ai-pc-evals #150 | 文件大小分级路由；超限走专用引擎 | [#150](https://github.com/amd/ai-pc-evals/issues/150) |
| openpyxl `read_only` 读 30 万×7 行 34.2s / 72.6MB，Rust 同路径 4.4s | Python 逐格开销 | onyx #16686（wolfxl） | 热路径考虑 calamine/Rust；至少设行数上限与超时 | [onyx#16686](https://github.com/onyx-dot-app/onyx/issues/16686) |
| calamine 读 styles 内存远超文件；恶意 .xls/.xlsb/.ods panic/OOM | 二进制解析器无预算 | tafia/calamine #782、#818 | **换 Rust 引擎不等于免疫**；ZIP/文件大小先压 | [#782](https://github.com/tafia/calamine/issues/782) · [#818](https://github.com/tafia/calamine/issues/818) |
| 共享字符串膨胀、百万行工作簿 | sharedStrings 全载 + 无行配额 | openpyxl / 任意 xlsx 解析 | `sharedStrings` 条数与字节上限；行/列硬上限；超限降级采样或拒绝 | 综合上游；无单独 CVE |

**读法**：file-parser-api 的三条教训（幽灵宽 Cell、`iter_rows` 漏 `max_col`、dimension 需按范围解析）在上游与下游（RAGFlow、pandas、openpyxl 官方文档）都有独立印证——**不是调用姿势问题，是库的默认不设防**。Pumice 的 xlsx 路径必须：预检 dimension → `read_only`+`reset_dimensions` → 硬 cap → 超时。

## 五、编码与文本层问题

**PDF 文本层质量的三个失效面**（按出现频率与危害排序）：

1. **缺 ToUnicode CMap** → `(cid:N)` 或空串（pdfminer）、貌似合理的乱码（marker #1105 更危险，因为它"看起来像英文"）。
2. **ToUnicode 存在但格式边缘**（单字节目标、内嵌 CMap Encoding 流）→ 文本整段消失或错映射（pdfminer #1306/#1310/#1327）。
3. **有文本层但布局/方向启发式错** → 跨页切断、RTL 反序、竖排空格全乱、页眉被当 header 丢弃。

对 Pumice 的意义：乱码率（`(cid:`、U+FFFD、控制字节占比）是唯一可自动化的质量信号；方向与跨页问题只能靠结构化对账（parse 层 vs 序列化层）和语料 eval。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| 提取出 `(cid:20)(cid:21)…`；单字节 ToUnicode 目标解码成 `''` 文本整段消失 | `FileUnicodeMap` 假定 UTF-16BE；无 ToUnicode 回退 cid 显示 | pdfminer.six | `(cid:` 占比>阈值 → OCR/换引擎；装全量 CMap | [#746](https://github.com/pdfminer/pdfminer.six/issues/746) · [#1306](https://github.com/pdfminer/pdfminer.six/issues/1306) · [#1072](https://github.com/pdfminer/pdfminer.six/issues/1072) |
| 中文 PDF 整页乱码 | CID 字体 + 缺/坏 ToUnicode | PyMuPDF #3945、#4734 | 乱码率超阈值走 OCR | [#3945](https://github.com/pymupdf/PyMuPDF/issues/3945) |
| 无 ToUnicode + glyph 名"说谎" → `7HAT IS THE PURPOSE` 类貌似合理的乱码 + 控制字节，**绕过 flag_bad_blocks** | Type0/Identity-H 无 ToUnicode，GID 与名字错位 | marker #1105（PR#1106 确定性重 OCR） | 升级；对 markdown 扫 C0 控制字节 | [#1105](https://github.com/datalab-to/marker/issues/1105) |
| 方正/Custom 字体 hybrid 文本层乱码（`GB/T`→`犌犅／犜…`），VLM 正常 | pypdfium2 文本层 + 不可打印字符 | MinerU #4742；PR#4555 清洗 | auto 模式对乱码率高文件强制 vlm/OCR | [#4742](https://github.com/opendatalab/MinerU/issues/4742) · [PR#4555](https://github.com/opendatalab/MinerU/pull/4555) |
| 中文 PDF 用 EasyOCR 仍乱码 / docling 布局吞行 | 语言配置与布局标签 | docling #748、#4917 | 中文语料专项 eval；parse/md 差集 | [#748](https://github.com/docling-project/docling/issues/748) |
| 阿拉伯-印度数字、lam-alef 连字提取反序；RTL/LTR 混排断词错 | UAX#9 与 shaping 未进词边界 | PyMuPDF #5296、#5319；pdfminer #515/#850 | bidi 重排或标 `dir`；同页拉丁/阿拉伯数字对账 | [#5296](https://github.com/pymupdf/PyMuPDF/issues/5296) · [pdfminer#515](https://github.com/pdfminer/pdfminer.six/issues/515) |
| CJK 竖排取不到或空格全乱 | WMode=1 与行切分启发式不匹配 | PyMuPDF #933/#3148；pdfminer #898 | 竖排页走 VLM/OCR；表格竖排单独分支 | [pdfminer#898](https://github.com/pdfminer/pdfminer.six/issues/898) · [PyMuPDF#933](https://github.com/pymupdf/PyMuPDF/issues/933) |
| 页末数字/括号后句子断成两段；References 拆散；跨页嵌套表拆两张 | join 规则只认小写/逗号/连字符；表按页切 | docling PR#5591/#5286；MinerU #4131/#5345 | join 扩展到数字/括号/引用标记；跨页表 bbox 相邻合并 | [docling PR#5591](https://github.com/docling-project/docling/pull/5591) · [#5286](https://github.com/docling-project/docling/issues/5286) · [MinerU#4131](https://github.com/opendatalab/MinerU/issues/4131) · [#5345](https://github.com/opendatalab/MinerU/issues/5345) |
| Type0 复合字体丢空格；glyph 名原样输出 | 宽度估计/编码问题 | pypdf #3978 等 | extract 后规范化；非 strict 修复路径记 warning | [#3978](https://github.com/py-pdf/pypdf/issues/3978) |
| 繁体「閨」被 VLM 认成「閏/閩」整批错 | OCR/VLM 字形混淆 | MinerU #5767 | 繁体语料 eval；与 basic 档结果交叉验证 | [#5767](https://github.com/opendatalab/MinerU/issues/5767) |

## 六、性能悬崖

**上游超时/配额能力矩阵**：

| 引擎 | 内置 timeout | 内存配额 | 对象/路径上限 | 结论 |
|---|---|---|---|---|
| docling | `document_timeout`（**不覆盖 enrichment**，#5547） | 无 | ZIP 有 ArchiveLimits | 半成品，需自补 |
| MinerU | router timeout（曾静默，#4981） | 无（RSS 无界，#5313） | 无 | 必须 worker 重启 |
| PyMuPDF | 无 | 无 | 无（#5260 无界解码） | 进程级掐 |
| pdfminer.six | 无 | 无（#1311 无界 path） | 无 | 进程级掐 |
| pypdf | 无 | 无（outline/对象流有部分 GHSA 护栏） | 深度护栏陆续加（#4592） | 进程级掐 |
| python-pptx / openpyxl | 无 | 无 | 无 | 进程级掐 |

**四类必炸输入**：CAD 矢量页、共享 /Resources 大扫描件、大 pptx（>1000 页）、大 xlsx（>50MB 或伪造维度）。路由分级应按这四类先分流。

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| CAD 矢量页 20 万 path ≈ 12.5s / 265MB，layout 分析超线性 | path 全物化且无 LAParams 上限 | pdfminer.six | 页级 path/时间预算；超限降级 | [#1311](https://github.com/pdfminer/pdfminer.six/issues/1311) |
| 英+泰混排页内存 blow-up；15.8 万对象顶爆 | 混排 CMap/对象物化 | pdfminer.six #723、#859；另有 memory leak #580 | 分页流式；页级 memory 预算；worker 硬重启 | [#723](https://github.com/pdfminer/pdfminer.six/issues/723) · [#859](https://github.com/pdfminer/pdfminer.six/issues/859) · [#580](https://github.com/pdfminer/pdfminer.six/issues/580) |
| 共享 /Resources 大扫描件上 `get_image_info(xrefs=True)` O(列表×页)，解码每张图比 MD5 | 实现对 resources 全量解码 | PyMuPDF #5260 | 禁 xrefs 模式或限页；避免全书循环 | [#5260](https://github.com/pymupdf/PyMuPDF/issues/5260) |
| 图表页 `get_pixmap` 极慢/OOM；数千 links 页 `remove_rotation` 数分钟 | 光栅化与线性扫描无预算 | PyMuPDF #4867、#4596、#5077 | 限 zoom；图表页不渲染；wall-clock timeout | [#5077](https://github.com/pymupdf/PyMuPDF/issues/5077) |
| `document_timeout` 只框页循环，enrichment（图片描述等）不计时 | deadline 未覆盖 `_enrich_document` | docling #5547（PR#5548） | 全局 deadline + 每 stage 超时 | [#5547](https://github.com/docling-project/docling/issues/5547) · [PR#5548](https://github.com/docling-project/docling/pull/5548) |
| 特定 PDF 处理中 RAM 持续涨到 128GB（跨页超链接图） | 后端泄漏；换 PyPdfium 后好转 | docling #2145 | 后端选型 + RSS 上限杀进程 | [#2145](https://github.com/docling-project/docling/issues/2145) |
| mineru-api 解析 N 个 PDF 后 OOM；API RSS 无界增长 | 常驻进程泄漏 | MinerU #5773、#5313 | worker 处理 N 文件/ RSS 阈值后硬重启 | [#5773](https://github.com/opendatalab/MinerU/issues/5773) · [#5313](https://github.com/opendatalab/MinerU/issues/5313) |
| 多 PDF 并发时 router 超时 → 静默失败（"exception never retrieved"） | 超时不落错误字段 | MinerU #4981 | 超时必须进 `errors[]` | [#4981](https://github.com/opendatalab/MinerU/issues/4981) |
| 2000 页 pptx 每次 `add_slide` 越来越慢；文档滞留内存等 GC | partname 分配/遍历退化；part↔package 引用环 | python-pptx #644（PR#646）、#1646 | 解析侧流式读 slide XML；大 deck 拆分 | [#644](https://github.com/scanny/python-pptx/issues/644) · [python-docx#1646](https://github.com/python-openxml/python-docx/issues/1646) |
| 9000 行大表转换性能急剧恶化 | `table.rows` 逐格物化 | python-docx #1516 | 流式 `iter_block_items`；行数上限 | [#1516](https://github.com/python-openxml/python-docx/issues/1516) |
| 19 万字符超长单词使 docx 转换失败/超时 | 无 token 长度上限 | markitdown #1488 | 词长上限 | [#1488](https://github.com/microsoft/markitdown/issues/1488) |
| **原生超时/配额** | docling 有 `document_timeout`（不完整）；MinerU 有 router 超时（曾静默）；**PyMuPDF、pdfminer、pypdf、python-pptx、openpyxl 均无内置 timeout** | 库本身 | Pumice 进程级 timeout + cgroup 内存 + 并发信号量 | 综合上游文档与源码 |

## 七、静默失败与可观测

**静默失败的四种根因模式**（每种都有具体上游坐标，方便按模式布防）：

| 模式 | 机制 | 典型坐标 |
|---|---|---|
| 宽进容错 | `strict=False` / `fallback=True` / `recover=True` 默认开，异常降级成 logger.warning 或 log.debug | pypdf `_reader.py`；pdfminer `PDFNoValidXRef` → `PDFXRefFallback` |
| 状态位撒谎 | 空结果/失败被映射成 SUCCESS | docling VLM #4010/#5592；Unstructured fast #4812；MinerU 空 md 200（PR#5118） |
| 启发式提前截断 | EOD/边界标记解析过宽，后续内容当数据吞掉 | pdfminer #1316 `~>EI`；markitdown #1870 |
| 渲染/序列化丢弃 | 下游序列化层静默丢块，上游解析其实成功 | marker #1069；MinerU #5805 页眉/修订丢字 |

**可观测最小指标集**（每请求打点，聚合后告警）：

| 指标 | 告警条件 | 对应上游坑 |
|---|---|---|
| `parse_empty_ratio` | 连续窗口 > 1% | MinerU 200 空 md、docling 空 md、Unstructured 空 elements |
| `parse_degraded_ratio` | 环比上升 | truncated / warn 计数 |
| `text_cjk_garble_ratio`（`(cid:`+U+FFFD） | > 阈值 | pdfminer/PyMuPDF/marker 乱码系 |
| `xref_repair_count` | 突增 | pypdf/pdfminer 坏文件潮 |
| `stage_p95_seconds` | 超 SLA | 矢量页、大 pptx、大 xlsx |
| `worker_oom_restart_total` | > 0 | MinerU #5313、docling #2145 |
| `encrypted_reject_total` / `corrupt_reject_total` | 趋势突变 | 加密/损坏分类是否生效 |

| 现象 | 根因 | 涉及组件 | 缓解手段 | 来源 |
|---|---|---|---|---|
| 空 md 写盘仍 HTTP 200 | 输出层不检查内容非空 | MinerU（PR#5118 修复） | 部署带修复；空内容率 metrics | [PR#5118](https://github.com/opendatalab/MinerU/pull/5118) |
| 裸 `except` / router 超时吞异常，任务永不 retrieved | 异常不进结果 | MinerU #4981 | 禁裸 except；超时进 `errors[]` | [#4981](https://github.com/opendatalab/MinerU/issues/4981) |
| 版面误判时**整行静默丢字**；页眉 md 整块丢弃；带修订 docx 原生解析丢 48 行 | 序列化丢块 + 修订痕迹未处理 | MinerU #5805 | 与结构化输出对账；修订 docx 转 PDF 再解析 | [#5805](https://github.com/opendatalab/MinerU/issues/5805) |
| VLM 失败/停检测报 SUCCESS 空页 | 状态机把空当成功 | docling PR#4010、#5592、#5104 | 合入 partial/incomplete 状态；页级 errors | [PR#4010](https://github.com/docling-project/docling/pull/4010) · [#5592](https://github.com/docling-project/docling/issues/5592) |
| markdown 渲染器对畸形 HTML 丢弃后文且 exit 0 | lenient parser 不抛 | marker #1069 | 输出页数/字节对账；非零退出 | [#1069](https://github.com/datalab-to/marker/issues/1069) |
| 坏 xref → `PDFXRefFallback` 全文件扫，只 `log.debug`；CMap 缺失非 strict 返回空 `CMap()` | fallback 与空 CMap 不升级 | pdfminer `pdfdocument.py` / `pdfinterp.py` | 捕获 `PDFNoValidXRef`/CMapNotFound；空 CMap 比例>0 → degraded | [源码](https://github.com/pdfminer/pdfminer.six) · [#746](https://github.com/pdfminer/pdfminer.six/issues/746) |
| 默认 `strict=False`：坏 startxref/缺对象只 `logger_warning` + 重建 xref；Root 恢复 `except Exception` 全吞 | 库为容错默认宽进 | pypdf `_reader.py` | 服务开 `strict=True` 或监听 pypdf logger，warning 计数进 metrics | [pypdf/_reader.py](https://github.com/py-pdf/pypdf/blob/main/pypdf/_reader.py) |
| ASCII85 内联图 `~>EI` 无空格 → 页尾全部内容静默丢失（回归） | EOD 标记解析过宽 | pdfminer #1316；markitdown #1870 同类 | 页字节对账；升级 | [#1316](https://github.com/pdfminer/pdfminer.six/issues/1316) |
| `subset_fonts` 异常退出无 exception；旋转页 `to_markdown` 空 | 错误回调未上抛 | PyMuPDF #4895、#5322 | 空结果+页有图 → 告警；检查 mupdf 错误回调 | [#4895](https://github.com/pymupdf/PyMuPDF/issues/4895) |
| 不支持媒体 reopen 静默丢；background 操作污染 spTree | python-pptx 静默跳过 | python-pptx #1126/#1142、PR#1163 | shape 遍历后与 OOXML 子元素计数对账 | [#1142](https://github.com/scanny/python-pptx/issues/1142) |

**可观测最小集（对照 file-parser-api 的 `warn`/`mark_truncated`/`time_stage`）**：每请求记录 engine、输入字节、页数/行数、各阶段耗时、空内容率、`(cid:` 与 U+FFFD 占比、xref 修复次数、logger_warning 计数、超时/OOM/降级次数；「成功但 0 文本/0 表格」一律 `degraded` 而非 clean-200。

---

## 八、CVE 与安全公告清单（SCA 门禁输入）

全部经 `api.github.com/advisories/GHSA-*` 核实存在；修复版本以下游依赖声明为准，门禁按「包名 + 受影响版本区间」配置。

| GHSA / CVE | 包 | 类型 | 一句话 | 来源 |
|---|---|---|---|---|
| GHSA-wf5f-4jwr-ppcp（CVE-2025-64512） | pdfminer.six | RCE | 恶意 PDF 指定 `.pickle.gz` CMap 路径 → `pickle.loads` | [advisory](https://github.com/advisories/GHSA-wf5f-4jwr-ppcp) |
| GHSA-f83h-ghpp-7wcc（CVE-2025-70559） | pdfminer.six | RCE | 同族 pickle 反序列化入口 | [advisory](https://github.com/advisories/GHSA-f83h-ghpp-7wcc) |
| GHSA-2rw7-x74f-jg35（CVE-2026-27628） | pypdf | DoS | 循环 `/Prev` xref → 无限循环 | [advisory](https://github.com/advisories/GHSA-2rw7-x74f-jg35) |
| GHSA-39mj-jf6j-2qj3（CVE-2026-113794） | pypdf | DoS | EOF 卡 xref 修复死循环 | [advisory](https://github.com/advisories/GHSA-39mj-jf6j-2qj3) |
| GHSA-23w6-3w8w-8484（CVE-2026-84310） | pypdf | DoS | outline 海量/深嵌套 → 长耗时 + 大内存 | [advisory](https://github.com/advisories/GHSA-23w6-3w8w-8484) |
| GHSA-vfmq-68hx-4jfw（CVE-2026-41066） | lxml | XXE | `iterparse`/`ETCompatXMLParser` 默认可读本地实体；6.1.0 起收紧 | [advisory](https://github.com/advisories/GHSA-vfmq-68hx-4jfw) |
| GHSA-chqf-hx79-gxc6（CVE-2017-5992） | openpyxl | XXE | crafted `.xlsx` 读本地/远程实体（旧版） | [advisory](https://github.com/advisories/GHSA-chqf-hx79-gxc6) |
| GHSA-34wj-p5jm-2p96（CVE-2016-5851） | python-docx | XXE | crafted DOCX 实体解析；现版 `resolve_entities=False` | [advisory](https://github.com/advisories/GHSA-34wj-p5jm-2p96) |
| GHSA-cxqh-p2w9-fmr7（CVE-2026-3029） | PyMuPDF | 路径穿越 | 1.26.5 `_main_.py` get 任意写；≥1.26.6 修 | [advisory](https://github.com/advisories/GHSA-cxqh-p2w9-fmr7) |

**门禁规则**：pdfminer.six 的 pickle 两条属「解析链高危」，优先级高于任何功能补丁；pypdf 三条 DoS 在气隙环境同样成立（恶意文件由业务上传面进入）。CI 用 `osv-scanner`/`pip-audit` 钉住上表包名，任何命中即阻断构建。

## 九、七维 × 引擎防御矩阵

**图例**：■ 上游已有可依赖的防护　▲ 半（部分路径有/修复未合/不覆盖全场景）　□ 无，必须 Pumice 自建。

| 维度 \ 引擎 | MinerU | docling | markitdown | pypdf | PyMuPDF | pdfminer.six | openpyxl/Office 库 |
|---|---|---|---|---|---|---|---|
| 一、恶意/畸形文件 | □（PR#5405 未合） | ■ ZIP+XML 预算 | ■ 新合 ArchiveLimits | ▲（深度护栏陆续加） | ▲（路径穿越需升级） | □（pickle 需升级） | □（Zip Slip 未修） |
| 二、加密文档 | □ | □（#4829 未分类） | □（PR#2754 未合） | ■ 显式 password API | ■ `needs_pass`/`authenticate` | □ | □ 无 password API |
| 三、空/截断 | ▲（PR#5118 后 fail loudly） | ▲（配置相关） | ▲ | □ | □ | □ | ▲（公式空值有告警案） |
| 四、Excel 资源爆炸 | — | — | ▲ | — | — | — | □（read_only 不够） |
| 五、编码/文本层 | ▲（#4742 等乱码案） | ▲ | □ | ▲（#3978） | ▲（#3945） | □（ToUnicode 系） | — |
| 六、性能悬崖 | □（RSS 无界 #5313） | ▲（timeout 不全 #5547） | ▲ | □ | □ | □ | □ |
| 七、静默失败 | ▲（#4981 超时曾静默） | ▲（PR#4010 partial） | ▲ | □（strict=False） | □ | □（fallback 只 debug） | □ |

**读法**：没有任何一列全是 ■；**唯一全列可依赖的是「加密检测」里的 pypdf/PyMuPDF 两个点能力**，其余维度至少半格要 Pumice 补。这张矩阵就是引擎选型后的防御工事图——每一格 □ 都要在网关或 worker 层有对应断言，否则就是上线后的事故位。

---

## 对 Pumice 的含义

### 分级路由与准入门槛（速查）

按「先量后解析」顺序，任一超限即降级或拒绝，不进入引擎：

| 检查点 | 阈值起点（上线时标定） | 超限动作 | 依据 |
|---|---|---|---|
| 文件总字节 | 按类型分档（pdf/xlsx/pptx 各设） | 拒绝或转专用队列 | amd #150 非线性内存 |
| ZIP 声明解压字节 / 条目数 / 嵌套深度 / 压缩比 | 对齐 `ArchiveLimits` 量级 | `archive_limit` 拒绝 | markitdown #1514、docling archive_limits |
| PDF 页数 | 快路径 ≤ 页数上限，超出转慢队列 | 分级 | #644/#1311 类大输入 |
| PDF 对象/路径密度 | 页内 path 或对象数超预算 | 降级丢 vector 或走 OCR | pdfminer #1311/#859 |
| xlsx dimension（行×列） | 真实范围截断，伪值一律不信 | `reset_dimensions` + 硬 cap | RAGFlow #21691 |
| xlsx sharedStrings 条数 | 条数与字节双上限 | `degraded` + 采样 | openpyxl read_string_table |
| XML 实体/DTD | 任何外部实体或嵌套超深 | `unsupported`，不解析 | GHSA-vfmq-68hx-4jfw、MinerU #5405 |
| 成员路径 | 含 `..` 或绝对路径 | `path_traversal` 拒绝 | python-pptx #1137 |
| 加密位（pypdf/PyMuPDF 预检） | 任意 `encrypted` | 分类返回，不进引擎 | docling #4829、Unstructured #4812 |
| wall-clock | 每 stage + 总 deadline | kill → `timeout` | 六、矩阵：库层无 timeout |
| worker RSS | cgroup 上限 | 杀进程重启 → `oom` | MinerU #5313 |
| 出口四件套 | 空/乱码/截断/超时任一命中 | `degraded` + `warn` | 三、五、七节 |

### 上线前必须做

1. **入口 ZIP/XML 预算**：成员解压字节、总字节、条目数、嵌套深度、压缩比全设上限（对齐 docling `ArchiveLimits` / markitdown `ArchiveLimits` 量级）；成员路径拒 `../`（python-pptx #1137 未修，不能等上游）。声明值预检 + 实测值熔断两层都要。
2. **类型探测前不解析 XML**；一切不可信 XML 走 defusedxml 或 `resolve_entities=False`（lxml ≥6.1.0 或显式参数）。MinerU OOXML 路径自补（上游 PR #5405 未合入）。
3. **加密预检与错误分类**：引擎前用 pypdf/PyMuPDF 判 `encrypted|corrupt|ok`；分类进 schema 错误码，禁止映射成空成功（Unstructured #4812、docling #4829 教训）。
4. **出口四件套断言**：空内容、乱码率（`(cid:`/U+FFFD）、截断（parse vs md 对账）、超时——任一命中打 `degraded` + `warn`，继承 ParserContext。
5. **进程级资源墙**：每个解析 worker 独立进程 + wall-clock timeout + cgroup 内存上限 + 文件句柄/递归 ulimit；处理 N 文件或 RSS 超阈值硬重启（MinerU #5313）。库层无 timeout 是常态，不指望上游。
6. **xlsx 路径硬化**：预检 dimension → `read_only` + `reset_dimensions()` → 硬 cap `max_row/max_col` → sharedStrings 条数上限 → 超时；禁止 pandas 默认引擎读大文件（#40569）。
7. **CVE 卫生**：pdfminer.six pickle RCE、pypdf xref/outline 系列、lxml XXE、PyMuPDF 路径穿越——进 SCA 门禁，阻断带已知 GHSA 的版本。
8. **跨页 join 与表合并**用上游已有修复（docling #5591 等）的行为做回归用例，避免句子/表在 Pumice 再断一次。
9. **错误分类 schema 六类**：`encrypted` / `corrupt` / `unsupported` / `empty` / `timeout` / `oom` 进 `ParsedFileMetadata`，禁止用 HTTP 200 + 空 body 表达失败。
10. **构建/部署卫生**：镜像构建后跑 import 指纹测试，防陈旧 `.so` 遮蔽 `.py`（file-parser-api 生产教训，同属「改动不生效」类静默失败）。
11. **出口路径净化回归**：断言 OCR 坐标、本地路径、presigned URL 不回显进最终 markdown/JSON（`strip_local_paths` 类问题上游无修复，必须自建断言）。
12. **图片/关系文件对账**：pptx 类输出的 image_index 最大值 +1 == 关系文件里的图片数，差集打 `warn`（python-pptx #644/#1142 系列）。

### 最小回归用例集（上线前至少覆盖）

| 用例 | 对应上游坐标 | 期望行为 |
|---|---|---|
| 4KB ZIP 声明 400MB 解压 | markitdown #1514 / docling `archive_limits` | 入口拒绝，错误码 `archive_limit` |
| OOXML 内嵌嵌套实体 DTD | MinerU PR#5405（未合）/ defusedxml | 类型探测阶段拒绝，不 OOM |
| `../` 成员名的 .pptx | python-pptx #1137 | 解包拒绝，错误码 `path_traversal` |
| 循环 `/Prev` 的 PDF | GHSA-2rw7-x74f-jg35 (pypdf) | 超时或 limit 错误，不死循环 |
| 伪造 dimension 16384 列的 xlsx | RAGFlow PR#21691 / file-parser-api 幽灵宽格 | 硬 cap 生效，RSS < 阈值 |
| 无密码加密 PDF | docling #4829 / Unstructured #4812 | `encrypted`，非空成功 |
| 无 ToUnicode 中文 PDF | pdfminer #746 / marker #1105 | 乱码率超阈值 → degraded 或 OCR 回退 |
| 纯图扫描件（无文本层） | PyMuPDF #5017 / docling #2145 | `empty` + 需 OCR 信号，非 clean-200 |
| 20 万 path 的 CAD 单页 PDF | pdfminer #1311 | 超时降级，不拖垮 worker |
| 2000 页 pptx | python-pptx #644 | 超时或分级拒绝 |
| ASCII85 `~>EI` 截断页 | pdfminer #1316 / markitdown #1870 | 字节数对账告警 |
| 畸形 HTML 长文档 | marker #1069 | 输出页数对账，非 exit 0 静默截断 |
| billion laughs XML | defusedxml attack-vectors / lxml GHSA-vfmq-68hx-4jfw | 拒绝解析，`unsupported` |
| outline 循环的大 PDF | GHSA-23w6-3w8w-8484 (pypdf) | 内存上限拦截，不 OOM |
| openpyxl sharedStrings 炸弹 | pandas #40569 下游证据 | 条数 cap + 超时，`degraded` |

### 上线后加固

1. 空内容率、乱码率、降级率、各引擎 p95 耗时、worker OOM/重启次数进 Prometheus + 告警；周报看趋势而非单点。
2. 恶意样本回归集：ZIP 炸弹、billion laughs、循环 xref、幽灵宽 sheet、无 ToUnicode 乱码、`~>EI` 截断、加密 PDF——每次升级引擎跑一遍。
3. 分级路由：按页数/字节/对象数把输入分到「快路径 / 标准 / 拒绝或采样」，避免一个 CAD 页拖死队列。
4. 盯上游 open 的关键 PR：MinerU #5405、docling #4833/#5548、markitdown #2754、python-pptx #1137、pypdf #4592——合入后回灌依赖。
5. 引擎错误日志采样入库，做「静默失败猎场」：连续出现 `PDFNoValidXRef`、`logger_warning`、空 OCR 说明有未建模的坏输入形态。
6. 依赖升级走「先跑最小回归用例集，再灰度 5% 流量」的顺序；引擎 major 版本升级视同换引擎，重新跑全量七维样本。
7. 每周把 `degraded` 样本抽 20 条人工复核，校准四件套阈值——阈值过松漏报、过紧误杀，只有标签数据能标定。
8. 对上游 closed-not-merged 的防御 PR（MinerU #5405、python-pptx #1137）建 watch：一旦合入，评估是否删掉本地补丁，避免双份逻辑漂移。

---

### 存疑与未核

- openpyxl 官方 tracker 在 Heptapod，GitHub 无权威镜像；D 组以 PyPI 源码 + 下游 issue（pandas/RAGFlow/onyx）交叉印证。
- 字体炸弹、超深嵌套表格、openpyxl zip-slip：**未找到上游专项 issue，属推断缺口**。
- MinerU 4.x 对加密 PDF 的实际分支未逐行核对（仅有 #3444 间接证据）。
- Unstructured 高层是否在其他路径吞加密返回空，仅核实 fast 路径（PR #4812）。
- marker 1.0/2.0 版本间行为差异未逐一核对；#1069/#1105 为 2.0.0 报告。
- docling `archive_limits` 与 markitdown `ArchiveLimits` 的默认数值未逐一抄录，落地时以源码为准。
- file-parser-api 侧「iterparse events tuple / iter_rows 缺 max_col / strip_local_paths」为内部生产记录，上游无同名 issue，对照列已标注。

---

## 附录：一手来源索引（按引擎分组）

正文表格内已逐条附链接；此处按引擎汇总，便于依赖升级时回访与建 watch。全部 URL 于 2026-12-05 经 HTTP 200 核实。

**MinerU（opendatalab/MinerU）**
- PR：[#5118 空 md fail loudly](https://github.com/opendatalab/MinerU/pull/5118) · [#5405 defusedxml（closed 未合）](https://github.com/opendatalab/MinerU/pull/5405) · [#4555 文本清洗](https://github.com/opendatalab/MinerU/pull/4555)
- Issue：[#5113 空 md](https://github.com/opendatalab/MinerU/issues/5113) · [#4981 超时静默](https://github.com/opendatalab/MinerU/issues/4981) · [#5313 RSS 无界](https://github.com/opendatalab/MinerU/issues/5313) · [#5773 常驻泄漏](https://github.com/opendatalab/MinerU/issues/5773) · [#5805 序列化丢字](https://github.com/opendatalab/MinerU/issues/5805) · [#5800/#5705 OCR 门控与替换](https://github.com/opendatalab/MinerU/issues/5800) · [#4742 方正字体乱码](https://github.com/opendatalab/MinerU/issues/4742) · [#4131/#5345 跨页切断](https://github.com/opendatalab/MinerU/issues/4131) · [#3444 加密难分](https://github.com/opendatalab/MinerU/issues/3444) · [#5767 繁体混淆](https://github.com/opendatalab/MinerU/issues/5767)

**docling（docling-project/docling）**
- PR：[#4833 错误分类](https://github.com/docling-project/docling/pull/4833) · [#4010 partial success](https://github.com/docling-project/docling/pull/4010) · [#5548 全局 timeout](https://github.com/docling-project/docling/pull/5548) · [#5591 跨页 join](https://github.com/docling-project/docling/pull/5591)
- Issue：[#4829 加密≈损坏](https://github.com/docling-project/docling/issues/4829) · [#1920 cause 丢失](https://github.com/docling-project/docling/issues/1920) · [#2311/#2846 空 md](https://github.com/docling-project/docling/issues/2311) · [#2879 OCR 空 warning](https://github.com/docling-project/docling/issues/2879) · [#2145 RAM 128GB](https://github.com/docling-project/docling/issues/2145) · [#5547 timeout 不覆盖 enrichment](https://github.com/docling-project/docling/issues/5547) · [#4917 布局吞行](https://github.com/docling-project/docling/issues/4917) · [#748 中文](https://github.com/docling-project/docling/issues/748) · [#278 表截断](https://github.com/docling-project/docling/issues/278) · [#5592 VLM 报满成功](https://github.com/docling-project/docling/issues/5592) · [#5286 续页 bbox](https://github.com/docling-project/docling/issues/5286)
- 源码：[archive_limits.py](https://github.com/docling-project/docling/blob/main/docling/backend/utils/archive_limits.py) · [epub_backend.py](https://github.com/docling-project/docling/blob/main/docling/backend/epub_backend.py)

**markitdown（microsoft/markitdown）**
- PR：[#2849 ZIP 分块配额](https://github.com/microsoft/markitdown/pull/2849) · [#2754 加密 OLE 探测（open）](https://github.com/microsoft/markitdown/pull/2754) · [#1629 PDF password（open）](https://github.com/microsoft/markitdown/pull/1629) · [#2797](https://github.com/microsoft/markitdown/pull/2797) · [#2556 BI…EI](https://github.com/microsoft/markitdown/pull/2556)
- Issue：[#1514 ZIP 炸弹](https://github.com/microsoft/markitdown/issues/1514) · [#1661](https://github.com/microsoft/markitdown/issues/1661) · [#1870 内联图丢文本](https://github.com/microsoft/markitdown/issues/1870) · [#1488 超长词](https://github.com/microsoft/markitdown/issues/1488)

**pypdf（py-pdf/pypdf）**
- PR：[#4592 object_stream_maximum_depth](https://github.com/py-pdf/pypdf/pull/4592)
- Issue：[#4582/#4427 深递归](https://github.com/py-pdf/pypdf/issues/4582) · [#4428](https://github.com/py-pdf/pypdf/issues/4428) · [#3978 Type0 空格](https://github.com/py-pdf/pypdf/issues/3978)
- 源码：[`_reader.py`（strict=False 默认）](https://github.com/py-pdf/pypdf/blob/main/pypdf/_reader.py)
- 公告：[GHSA-2rw7-x74f-jg35](https://github.com/advisories/GHSA-2rw7-x74f-jg35) · [GHSA-39mj-jf6j-2qj3](https://github.com/advisories/GHSA-39mj-jf6j-2qj3) · [GHSA-23w6-3w8w-8484](https://github.com/advisories/GHSA-23w6-3w8w-8484)

**PyMuPDF（pymupdf/PyMuPDF）**
- Issue：[#3945 中文乱码](https://github.com/pymupdf/PyMuPDF/issues/3945) · [#5322 旋转页空](https://github.com/pymupdf/PyMuPDF/issues/5322) · [#5017 无文本层检测](https://github.com/pymupdf/PyMuPDF/issues/5017) · [#5260 xrefs O(列表×页)](https://github.com/pymupdf/PyMuPDF/issues/5260) · [#5077/#4867 光栅化](https://github.com/pymupdf/PyMuPDF/issues/5077) · [#5125/#5119 死循环](https://github.com/pymupdf/PyMuPDF/issues/5125) · [#5296/#5319 bidi](https://github.com/pymupdf/PyMuPDF/issues/5296) · [#3865 空口令 encrypted 标志](https://github.com/pymupdf/PyMuPDF/issues/3865) · [#4895 subset_fonts 静默](https://github.com/pymupdf/PyMuPDF/issues/4895) · [#933/#3148 竖排](https://github.com/pymupdf/PyMuPDF/issues/933)
- 公告：[GHSA-cxqh-p2w9-fmr7](https://github.com/advisories/GHSA-cxqh-p2w9-fmr7)

**pdfminer.six（pdfminer/pdfminer.six）**
- Issue：[#746 ToUnicode/cid](https://github.com/pdfminer/pdfminer.six/issues/746) · [#1072](https://github.com/pdfminer/pdfminer.six/issues/1072) · [#1306 单字节 ToUnicode](https://github.com/pdfminer/pdfminer.six/issues/1306) · [#1311 CAD path](https://github.com/pdfminer/pdfminer.six/issues/1311) · [#1316 ~>EI 回归](https://github.com/pdfminer/pdfminer.six/issues/1316) · [#859 对象爆炸](https://github.com/pdfminer/pdfminer.six/issues/859) · [#723 混排](https://github.com/pdfminer/pdfminer.six/issues/723) · [#580 leak](https://github.com/pdfminer/pdfminer.six/issues/580) · [#1113/#1328 环递归](https://github.com/pdfminer/pdfminer.six/issues/1328) · [#515 bidi](https://github.com/pdfminer/pdfminer.six/issues/515) · [#898 竖排](https://github.com/pdfminer/pdfminer.six/issues/898) · [#1035](https://github.com/pdfminer/pdfminer.six/issues/1035)
- 公告：[GHSA-wf5f-4jwr-ppcp](https://github.com/advisories/GHSA-wf5f-4jwr-ppcp) · [GHSA-f83h-ghpp-7wcc](https://github.com/advisories/GHSA-f83h-ghpp-7wcc)

**Office 库与其他**
- python-pptx：[#644 性能](https://github.com/scanny/python-pptx/issues/644) · [PR#646](https://github.com/scanny/python-pptx/pull/646) · [#1137 Zip Slip（open）](https://github.com/scanny/python-pptx/issues/1137) · [#668 password](https://github.com/scanny/python-pptx/issues/668) · [#1142/#1126 静默跳过](https://github.com/scanny/python-pptx/issues/1142) · [PR#1163](https://github.com/scanny/python-pptx/pull/1163)
- python-docx：[#1516 大表](https://github.com/python-openxml/python-docx/issues/1516) · [#1646 GC 环](https://github.com/python-openxml/python-docx/issues/1646) · [#1561/#1562 包错误分类](https://github.com/python-openxml/python-docx/issues/1562) · [#591 不支持加密](https://github.com/python-openxml/python-docx/issues/591) · [GHSA-34wj-p5jm-2p96](https://github.com/advisories/GHSA-34wj-p5jm-2p96) · 源码 [`parser.py`](https://github.com/python-openxml/python-docx/blob/master/src/docx/oxml/parser.py)
- marker（datalab-to/marker）：[#1069 静默截断](https://github.com/datalab-to/marker/issues/1069) · [#1105 谎言 glyph](https://github.com/datalab-to/marker/issues/1105) · [PR#1106 重 OCR](https://github.com/datalab-to/marker/pull/1106) · [#1150 空页](https://github.com/datalab-to/marker/issues/1150)
- Unstructured：[#4054 空 elements](https://github.com/Unstructured-IO/unstructured/issues/4054) · [PR#4812 加密抛出](https://github.com/Unstructured-IO/unstructured/pull/4812) · [#4637 公式空值](https://github.com/Unstructured-IO/unstructured/issues/4637) · [PR#4646](https://github.com/Unstructured-IO/unstructured/pull/4646)
- openpyxl 生态：[GHSA-chqf-hx79-gxc6](https://github.com/advisories/GHSA-chqf-hx79-gxc6) · [reset_dimensions 文档](https://openpyxl.readthedocs.io/en/stable/optimization.html) · [tutorial: Accessing a cell](https://openpyxl.readthedocs.io/en/stable/tutorial.html#accessing-a-cell) · [pandas#40569](https://github.com/pandas-dev/pandas/issues/40569) · [pandas PR#41767](https://github.com/pandas-dev/pandas/pull/41767) · [RAGFlow PR#21691](https://github.com/infiniflow/ragflow/pull/21691) · [onyx#16686](https://github.com/onyx-dot-app/onyx/issues/16686) · [amd/ai-pc-evals#150](https://github.com/amd/ai-pc-evals/issues/150) · [felipe-prenholato/openpyxl#49](https://github.com/felipe-prenholato/openpyxl/issues/49) · [calamine#782](https://github.com/tafia/calamine/issues/782) · [calamine#818](https://github.com/tafia/calamine/issues/818)
- 其他：[defusedxml attack-vectors](https://github.com/tiran/defusedxml#attack-vectors) · [GHSA-vfmq-68hx-4jfw（lxml）](https://github.com/advisories/GHSA-vfmq-68hx-4jfw) · [mupdf#93 字体近邻修复](https://github.com/ArtifexSoftware/mupdf/pull/93)
