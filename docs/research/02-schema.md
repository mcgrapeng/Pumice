# 02 · 输出数据契约与 schema 生态调研

核验日期：2026-12-05
方法：一手源码 / 官方 JSON Schema / 官方文档（raw.githubusercontent + docs 站），字段语义贴真实定义；许可证结论见 `licenses.md`（已确认，不重查）。
关联：`09-existing-contract.md`（既有 ParsedFileMetadata 契约）、`01-engines.md`（引擎选型）、`04-tables-layout.md`（表格结构）。

## 结论要点

1. **业界没有统一的「文档解析输出 schema」，只有三层碎片**：结构化 IR（DoclingDocument / DocVortex middle）、扁平元素流（Unstructured Element / MinerU content_list）、纯文本+自由 metadata（MarkItDown / LangChain / LlamaIndex）。RAG 检索侧（Vespa/ES）只要「文本 + 页码 + 可选向量」，不要求上游 IR。
2. **坐标归一化口径不统一是跨引擎最大雷**：Docling `l,t,r,b`+`coord_origin`（可 0..1）、DocVortex 严格 0..1（校验拒绝越界）、content_list v1 `int(value*1000)` 0..1000、pdfplumber/PyMuPDF 绝对点值、file-parser-api 已硬编码 0..1 左上原点。Pumice 必须锁定一套并做引擎适配层。
3. **阅读顺序**：Docling 隐含在树/列表顺序与 `prov` 多段里；DocVortex `page_idx` + 块 `index` 显式有序且校验唯一；content_list 靠渲染顺序；Unstructured 靠 partition 顺序 + `category_depth`；file-parser-api 有显式 `reading_order: List[int]`。检索侧不消费阅读顺序，引用定位才需要。
4. **表格结构**：只有 Docling `TableData`/`TableCell`（半开 offset + span + 网格校验）和 DocVortex `TABLE_BODY` 父子块是真正结构化；Unstructured `text_as_html`/`table_as_cells` 是弱结构；pdfplumber `extract_tables` 返回 `List[List[List[Optional[str]]]]` 字符串网格；MarkItDown 降级为 Markdown 表。
5. **页眉页脚区分**：Docling `DocItemLabel.PAGE_HEADER/PAGE_FOOTER` + `ContentLayer.FURNITURE` 双通道；DocVortex 独立 `HEADER/FOOTER/PAGE_NUMBER/ASIDE_TEXT/PAGE_FOOTNOTE` 块类型；Unstructured `header_footer_type` 但在 chunk 合并时被 **DROP**；file-parser-api `content_origin` 含 `header/footer/footnote` 且下游引用 28 次——**页眉页脚对 RAG 过滤有真实价值**。
6. **置信度与来源质量**：Docling `BasePrediction.confidence[0..1]+created_by` 仅挂在 meta 富化字段上；Unstructured `detection_class_prob` 在 chunk 合并时 DROP；file-parser-api `SourceQuality`（high/medium/low/synthetic/unknown）是下游真读字段（20 次）。**引擎级质量分级比逐块置信度更有用**。
7. **RAG 真用 vs 装饰**（一手证据）：Unstructured `ConsolidationStrategy` 明确 DROP `coordinates/detection_*/header_footer_type/parent_id`，保留 `page_number/url/languages/text_as_html`；Docling chunker `DocMeta.excluded_embed` 把 `schema_name/version/doc_items/origin` 排除出 embedding 文本，但 `headings` 进 contextualize。synapse 实际只读约 20 个字段（见 09）。
8. **DoclingDocument 可作中间表示但不是免费的**：表达力最强（prov+charspan+表格网格+content_layer+层级+版本迁移），round-trip 到 Unstructured/MinerU 会丢 confidence、MinerU `anchor/continues_prev`、content_list 0..1000 整数框等；且 `extra="allow"` 命名空间 `namespace__field` 与 file-parser-api 主动丢弃 extras 的策略冲突。**建议：自建薄 IR（Pumice core schema）+ Docling 作为最强参考实现与适配目标，而不是直接把 DoclingDocument 当线上 wire format。**
9. **版本化策略业界两极**：Docling `CURRENT_VERSION=1.12.0` + `SCHEMA_VERSION_HISTORY` + `check_version_is_compatible`（major 必须相等、doc minor ≤ SDK minor，否则 raise，兼容则 rewrite 为 CURRENT）；DocVortex `schema_version: Literal["2.0"]` + `from_dict` **不匹配直接 raise，不迁移历史格式**；file-parser-api **无 schema_version**（09 已确认最大缺陷）。Pumice 应学 Docling 的「兼容窗口 + 显式历史」，学 DocVortex 的「wire identity 必填」，绝不能学无版本。
10. **句级定位上游几乎空白**：主流 schema 只有块级 `charspan`/`page_number`/bbox；file-parser-api `/locate-sentence` 的四失败语义（not_found 404 / ambiguous 409 / no_text_layer 422 / scan_truncated 422）+ UTF-16 半开区间 + 基底凭据（length+sha256）是本仓一手设计，可直接作为 Pumice 契约，外部无可照搬实现。

## 一、逐 schema 字段解剖

### 1.1 Docling `DoclingDocument`（docling-core v2.x，schema 1.12.0）

顶层身份与版本：

| 字段 | 语义 | 来源 |
|---|---|---|
| `schema_name: Literal["DoclingDocument"]` | wire 身份 | [document.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/document.py) |
| `version` | semver，pattern 校验，默认 `CURRENT_VERSION="1.12.0"` | [common/constants.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/constants.py) |
| `check_version_is_compatible` | major 不同或 doc minor > SDK minor → `ValueError`；否则 rewrite 为 CURRENT_VERSION | 同上 document.py |
| `SCHEMA_VERSION_HISTORY` | 1.5.0→1.12.0 变更日志 + 首发库版本 | 同上 constants.py |

节点与溯源：

| 字段 | 语义 |
|---|---|
| `NodeItem.self_ref/parent/children` | JSON Pointer 图结构；`extra="forbid"` |
| `NodeItem.content_layer` | `BODY/FURNITURE/BACKGROUND/INVISIBLE/NOTES`，默认 BODY |
| `NodeItem.meta: BaseMeta\|None` | 富化元数据，`extra="allow"` + `namespace__field` 命名空间 |
| `DocItem.label` | `DocItemLabel` 枚举（caption/footnote/page_header/page_footer/table/section_header/…） |
| `DocItem.prov: list[ProvenanceItem]` | 多段溯源 |
| `ProvenanceItem` | `page_no: int` + `bbox: BoundingBox` + `charspan: CharSpan` |
| `CharSpan` | `tuple[int,int]`，0-indexed 字符区间（[scalars.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/scalars.py)） |
| `BoundingBox` | `l,t,r,b` + `coord_origin: TOPLEFT\|BOTTOMLEFT`；`normalized(page_size)` 缩到 0..1 |
| `PageItem` | `size` + `image` + `page_no`（[common/reference.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/reference.py)） |
| `SectionHeaderItem.level` | `LevelNumber` 1..100 |
| `TextItem.orig/text` | 未净化 vs 净化文本 |

表格（[item_table_data 模块语义](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/document.py) 内 `TableData`/`TableCell`）：

| 字段 | 语义 |
|---|---|
| `TableCell.start/end_row_offset_idx` 等 | **半开区间** 覆盖行/列 |
| `row_span/col_span` | 跨行跨列 |
| `column_header/row_header/row_section/fillable` | 表头/节头角色 |
| `TableData.num_rows/num_cols/orientation` + computed `grid` | 维度校验，拒绝过大网格 |

元数据与 chunking（[common/meta.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/meta.py)、[chunker/base.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/transforms/chunker/base.py)、[doc_chunk.py](https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/transforms/chunker/doc_chunk.py)）：

| 字段 | 语义 | RAG 价值 |
|---|---|---|
| `BasePrediction.confidence[0..1] + created_by` | 预测置信度与产生者 | 中（质量门禁可选） |
| `BaseMeta` summary/language/entities/keywords/topics | 富化 | 低-中（过滤/导航） |
| `BaseMeta` 自定义 `namespace__field` | 扩展命名空间（`__` 分隔） | 高（Pumice extra 可借鉴） |
| `DocMeta.doc_items/headings/origin` | chunk 回指文档节点 | 高（引用/上下文） |
| `excluded_embed` ClassVar | `schema_name,version,doc_items,origin` 不进 embedding | — |
| `contextualize()` | 除 excluded 外 meta 拼进 embed 文本 | 高（hybrid chunker） |

缺失/弱项：无显式全篇 `reading_order` 数组（靠树序）；无 `SourceQuality` 等级；confidence 不覆盖基础 OCR/layout 输出本身。

### 1.2 Unstructured `Element` / `ElementMetadata`

| 字段 | 语义 | 来源 |
|---|---|---|
| `Element.id` / `id_to_hash` | UUID；可转 `sha256(filename+text+page_number+sequence)` 确定性 ID | [elements.py](https://raw.githubusercontent.com/Unstructured-IO/unstructured/main/unstructured/documents/elements.py) |
| `ElementType` 词表 | Title/Text/NarrativeText/BulletedText/Table/Header/Footer/Page-header/Page-footer/Footnote/CodeSnippet/PageBreak/Formula/… | 同上 |
| `coordinates.points + system` | **必须成对**，缺一 raise | 同上 `CoordinatesMetadata` |
| `text_as_html` | 表格/富文本弱结构 | 同上 |
| `page_number` | 页码 | 同上 |
| `parent_id` | 层级回指 | 同上 |
| `header_footer_type` | DOCX 分节页眉页脚类型 | 同上 |
| `detection_class_prob/detection_origin` | 检测器置信与来源 | 同上 |
| `filetype/filename/url/languages` | 来源与语言 | 同上 |
| `orig_elements` | chunk 前原始元素回放 | 同上 |
| `chunk_index/is_continuation` | chunking 产物 | 同上 |
| `to_dict` 过滤 None / `from_dict` 只收已知字段 | 序列化契约 | 同上 |

**chunk 合并策略（一手铁证）** `ConsolidationStrategy.field_consolidation_strategies()`：

| 策略 | 字段 |
|---|---|
| DROP | `coordinates`, `detection_class_prob`, `detection_origin`, `header_footer_type`, `parent_id`, `style_name`, `image_*`, `category_depth`, `orig_elements`, `table_id`, `chunk_index`, `links`, `routing`… |
| FIRST | `page_number`, `filename`, `filetype`, `url`, `data_source`, `table_as_cells`, `table_extraction_method`, `last_modified`… |
| STRING_CONCATENATE | `text_as_html` |
| LIST_UNIQUE | `languages` |
| LIST_CONCATENATE | `link_texts/link_urls`, `emphasized_text_*` |

解读：Unstructured 自己在 chunk 层**放弃了坐标与页眉页脚类型**，只保留页码与 HTML 表结构——这是「RAG 真用 vs 装饰」最硬的上游证据。

### 1.3 MinerU → DocVortex middle.json + content_list

依赖事实：MinerU `pyproject.toml` 声明 `docvortex>=0.7.2,<0.8`；schema 在独立仓 [myhloli/DocVortex](https://github.com/myhloli/DocVortex)（[src/docvortex/schema.py](https://raw.githubusercontent.com/myhloli/DocVortex/main/src/docvortex/schema.py)、[schemas/middle-2.0.json](https://raw.githubusercontent.com/myhloli/DocVortex/main/schemas/middle-2.0.json)）。

| 字段 | 语义 |
|---|---|
| `MiddleJson.schema_id="docvortex.middle"` / `schema_version: Literal["2.0"]` | wire identity，JSON Schema `required` 强制 |
| `DocumentModel.from_dict` | schema/schema_version 不匹配 → `raise`，**「不猜测或迁移历史格式」** |
| `pages: list[PageInfo]` + `page_idx` | 页唯一有序 |
| `PageInfo.blocks` | 顶层 block 列表 |
| `BlockBase.type/index/bbox` | `bbox: tuple[float×4]`，**严格 0≤值≤1 且 x1>x0、y1>y0** |
| `BlockType` 全量 | TEXT/EQUATION/LIST/INDEX/TABLE/IMAGE/CHART/CODE + HEADER/FOOTER/PAGE_NUMBER/ASIDE_TEXT/PAGE_FOOTNOTE + DOC_TITLE/PARAGRAPH_TITLE + VISUAL_* 父子 + REF_TEXT |
| `TextBlock.anchor` | 字符串锚点 |
| `ContinuableTextBlockBase.continues_prev` | 跨块续文标记（禁止嵌套块携带） |
| `ParagraphTitleBlock.level` / `DocTitleBlock.level=1` | 层级 |
| `DocumentMetadata` + `Producer` | `file_suffix` + 生产者 name/version（读取时不补造来源） |
| `extensions: dict` | 可序列化扩展 |

content_list（[mineru/render/_internal/content_list/](https://raw.githubusercontent.com/opendatalab/MinerU/master/mineru/render/_internal/content_list/common.py)）：

| 产物 | 字段 | 坐标 |
|---|---|---|
| v1 扁平 | `{type, text, text_level?, anchor?, bbox, page_idx}` | `normalize_bbox`: `int(value*1000)`（0..1 → **0..1000 整数**） |
| v2 按页 + span | 结构化 span（`serialize_v2_spans`） | 同上规则 |
| `_render_unit` | 渲染单元补 `bbox` + `page_idx` | 保持阅读顺序 `iter_page_units` |

输出文件说明另见 MinerU 官方 [output_files.md](https://raw.githubusercontent.com/opendatalab/MinerU/master/docs/en/reference/output_files.md)。

### 1.4 MarkItDown `DocumentConverter`

| 字段 | 语义 | 来源 |
|---|---|---|
| `DocumentConverterResult(markdown, *, title=None)` | **只有 Markdown + 可选标题** | [_base_converter.py](https://raw.githubusercontent.com/microsoft/markitdown/main/packages/markitdown/src/markitdown/_base_converter.py) |
| `text_content` | soft-deprecated alias → `markdown` | 同上 |
| `DocumentConverter.accepts/convert` | 插件协议；accepts 必须 seek 复位 | 同上 |
| `StreamInfo` | `mimetype/extension/charset/filename/local_path/url`（全可选） | [_stream_info.py](https://raw.githubusercontent.com/microsoft/markitdown/main/packages/markitdown/src/markitdown/_stream_info.py) |
| `register_converter(priority)` | `PRIORITY_SPECIFIC_FILE_FORMAT=0` < `PRIORITY_GENERIC_FILE_FORMAT=10`，数值小优先 | 同上 base |

**漏了什么**：无页码、无坐标、无表格结构化、无阅读顺序、无置信度。定位是「格式广度 → Markdown」适配层，不是结构化 IR。

### 1.5 pdfplumber / PyMuPDF（word/page 级对象）

pdfplumber（[page.py](https://raw.githubusercontent.com/jsvine/pdfplumber/master/pdfplumber/page.py)、utils/text）：

| 字段 | 语义 |
|---|---|
| `Page.page_number` | 页号 |
| `extract_words()` word dict | `text, x0, x1, top, bottom, doctop, height, width, upright, direction`（+ extra_attrs 如 size/fontname） |
| `doctop` | 文档坐标系 top（跨页累加） |
| `extract_tables()` | `List[List[List[Optional[str]]]]` 字符串网格 |
| `find_tables()` | Table 对象（bbox + 结构） |
| char 级 | `object_type/fontname/upright/non_stroking_color` 等 |

PyMuPDF（[page 文档](https://pymupdf.readthedocs.io/en/latest/page.html)）：

| 字段 | 语义 |
|---|---|
| `Page.get_text(option)` | `text/blocks/dict/rawdict/words/html/xhtml` |
| `page.rect/cropbox/mediabox` | 页几何 |
| 坐标系 | **相对 unrotated page**（v1.17.0+）；旋转用 `rotation_matrix`/`derotation_matrix` 换算 |

两者都是**几何原料**，不提供语义 label、content_layer 或阅读顺序。

### 1.6 LangChain / LlamaIndex（chunking 契约）

| 契约 | 字段 | 来源 |
|---|---|---|
| LC `BaseMedia` | `id: str\|None`, `metadata: dict[Any,Any]` | [documents/base.py](https://raw.githubusercontent.com/langchain-ai/langchain/master/libs/core/langchain_core/documents/base.py) |
| LC `Document` | `page_content: str`, `type: Literal["Document"]` | 同上 |
| LI `BaseNode` | `id_`, `embedding`, `metadata`, `excluded_embed_metadata_keys`, `excluded_llm_metadata_keys`, `relationships`, `metadata_template/separator` | [schema.py](https://raw.githubusercontent.com/run-llama/llama_index/main/llama-index-core/llama_index/core/schema.py) |
| LI `TextNode` | `text`, `mimetype`, `start_char_idx/end_char_idx`, `text_template` | 同上 |
| LI `Node` | `text_resource/image_resource/...`（多模态 MediaResource） | 同上 |
| LI `NodeRelationship` | SOURCE/PREVIOUS/NEXT/PARENT/CHILD | 同上 |

**本质**：metadata 是自由 dict；真正的「schema」由 excluded_keys 约定控制「哪些进 embed/LLM」。无坐标、无 content_layer——它们假设上游已把结构压成文本。

### 1.7 检索侧字段形态（Vespa / ES / OS）

Vespa 官方 [working-with-chunks.html](https://docs.vespa.ai/en/working-with-chunks.html) 实测：

```text
field myChunks type array<string> {
    indexing: input myText | chunk sentence | summary | index
}
field myEmbeddings type tensor<float>(chunk{}, x[384]) {
    indexing: input myText | chunk sentence | embed | attribute | index
}
summary { select-elements-by: best_chunks }
rank-profile: elementwise(bm25(myChunks), chunk, float)
```

要点：**chunk 是一等公民**（sentence/fixed-length 切分在引擎内完成或由上游喂入 `array<string>`）；向量按 `chunk{}` 维对齐；bm25 在 element 级打分。schema 字段形态见 [schemas.html](https://docs.vespa.ai/en/schemas.html)。

Elasticsearch [mapping 总览](https://www.elastic.co/guide/en/elasticsearch/reference/current/mapping.html)：`text/keyword/dense_vector/semantic_text/object/nested` 等类型体系；**未见官方「RAG page citation」标准字段**（存疑：citation 字段是各家 RAG 框架自定义 `metadata.page`，不是 ES mapping 规范）。OpenSearch 向量/语义检索形态类似，本调研未抓到独立 citation 规范页。

### 1.8 既有 file-parser-api 契约（反面参照与口径参照）

Pumice 不承接这份契约，只从它身上取两样东西：**哪些字段真被读**（当经验参考），以及**坐标与页码口径怎么定**（当口径参照）。细节见 `09-existing-contract.md`；schema 侧关键事实：

| 字段 | 语义 | 历史引用计数（仅参考） |
|---|---|---|
| `ParsedFile { content, metadata }` | 统一出口 | — |
| `page_number` | **0-based** 物理页 | 156 |
| `page_label` / `page_label_tag` | 1-based 字符串 + 语义标签 | 60 |
| `content_origin` | body/title/list/table/header/footer/footnote/… | 28 |
| `source_quality` | high/medium/low/synthetic/unknown | 20 |
| `heading_level` | 标题层级 | 24 |
| `inpage_index` / `reading_order` | 页内序 / 0-based 单调序 | 38 |
| `x/y/width/height` | **归一化 0..1 左上** | 硬编码 |
| `char_start/char_end` | UTF-16 码元、半开区间 | locate 契约 |
| `char_basis` | `pdf_text_layer`\|`normalized_text`\|`parsed_blocks` | locate |
| `char_basis_length/sha256` | 基底凭据，长度不等=偏移不可用 | locate |
| `char_bbox` / `char_segments[]` | 块级/逐段锚点 | 引用高亮 |
| `truncated/truncate_reason(s)` / `engine_warnings` | 质量与截断 | chunk 阶段 |
| `extra` | 扩展字典（下游引用 149 次） | 最高频扩展面 |
| **无 `schema_version`** | 既有契约最大缺陷 | — |

`ParsedFileMetadata` 虽 `extra="allow"`，但 validator **主动丢弃 extras** 并 warning。09 §一 实测既有 Rust 消费侧是**宽松 serde**（大量 `#[serde(default)]` + 自定义宽松反序列化器，默认接受未知字段），所以丢弃 extras 不是消费方强制要求，而是 Pumice 自己定的收窄策略。Pumice 扩展面必须走**受控 extra 命名空间**，不能指望透传未知键。

## 二、横向能力对照表

| 能力 | Docling | Unstructured | DocVortex/Middle | content_list | MarkItDown | pdfplumber/PyMuPDF | LC/LI | Vespa/ES | file-parser-api |
|---|---|---|---|---|---|---|---|---|---|
| 坐标归一化 | l,t,r,b+origin；可 normalized 0..1 | points+system 成对；系统多样 | **严格 0..1** 校验 | 0..1000 整数 | 无 | 绝对点值 | 无 | 无 | **0..1 左上** |
| 页码 | `prov.page_no` | `page_number` | `page_idx` | `page_idx` | 无 | `page_number` | metadata 自愿 | 自定义 | `page_number` 0-based |
| 阅读顺序 | 树/列表序 | partition 序 + category_depth | `index` 显式+校验 | `iter_page_units` 保序 | Markdown 序 | 无 | relationships 链 | 无 | `reading_order` 显式 |
| 表格结构 | TableData 网格+span | text_as_html / table_as_cells | TABLE_BODY 父子 | 表行文本/结构 | Markdown 表 | 字符串网格/find_tables | 无 | nested 可选 | 表格局部字段 |
| 页眉页脚 | label + ContentLayer.FURNITURE | type 有但 **chunk DROP** | HEADER/FOOTER/PAGE_NUMBER 类型 | type 透传 | 无 | 无 | metadata | 无 | content_origin 有 |
| 置信度 | BasePrediction.confidence | detection_class_prob（chunk DROP） | 无通用 confidence | 无 | 无 | 无 | 无 | 无 | source_quality |
| 来源质量 | created_by（局部） | detection_origin（DROP） | Producer.name/version | 无 | StreamInfo | 无 | metadata.source | 无 | source_quality + engine_warnings |
| 字符区间 | CharSpan | 无 | 无 | 无 | 无 | 无 | TextNode start/end_char_idx | 无 | **UTF-16 半开 + 基底凭据** |
| 句级定位 | 无 | 无 | 无 | 无 | 无 | 无 | 无 | 无 | **/locate-sentence 四失败语义** |
| schema 版本 | 1.12.0 + 历史 + 兼容检查 | 无（from_dict 丢未知） | Literal 2.0 拒迁移 | 由 middle 版本约束 | 无 | 无 | 无 | mapping 可演进 | **无（缺陷）** |
| 扩展面 | BaseMeta `ns__field` allow | ElementMetadata 动态字段 | extensions dict | 透传 | title only | extra_attrs | 自由 metadata | dynamic | extra（受控丢弃） |

## 三、RAG 下游：真用 vs 装饰

| 字段类 | 证据 | 判定 |
|---|---|---|
| `page_number` / `page_label` | synapse 引用 156/60；Unstructured FIRST；chunk 引用页码做 citation | **真用** |
| `content_origin` / header-footer | synapse 28；过滤页眉页脚噪声 | **真用** |
| `heading_level` / 层级 | synapse 24；chunk 继承标题上下文 | **真用** |
| `source_quality` | synapse 20；检索加权/降噪 | **真用** |
| `reading_order` / `inpage_index` | chunk 顺序与引用顺序 | **真用**（多栏/表格） |
| 归一化 bbox / char_bbox / char_segments | 引用高亮、/locate-sentence | **真用**（引用产品） |
| `text_as_html` | Unstructured STRING_CONCATENATE 保留 | **弱真用**（表格还原） |
| `languages` / `url` | LIST_UNIQUE / FIRST | 中（过滤） |
| 逐块 `detection_class_prob` | chunk DROP | **装饰**（至少对 chunk RAG） |
| `coordinates`（Unstructured points） | chunk DROP | **装饰**（有 char_bbox 后可弃） |
| `style_name` / `orig_elements` / `parent_id` | chunk DROP | **装饰** |
| MarkItDown title | 唯一元数据 | 低 |
| Docling schema_name/version 进 embed | excluded_embed 明确排除 | **正确做法：不要塞进向量** |
| ~250 字段中的 docx_*/xlsx_*/xmp_* 族 | 09：下游 ~20 个 | **装饰/负担** |

原则（继承 file-parser-api 取舍）：**字段进 schema 必须能说清对 RAG 的价值**——citation、过滤、排序、质量门禁四者之一；否则放 `extra` 或不产出。

## 四、统一 schema 路径分析

### 4.1 选项 A：DoclingDocument 作中间表示

**能表达什么**：元素类型、树层级、prov（页+bbox+charspan）、content_layer、表格网格、origin、版本化历史、chunk meta 回指。

**round-trip 代价（lossless 不成立）**：

| 方向 | 丢失 |
|---|---|
| Docling → Unstructured | confidence/created_by 无对应；content_layer→header_footer_type 映射不完整；charspan 无处安放 |
| Docling → DocVortex/MinerU | `anchor/continues_prev`、Producer 元数据、严格 0..1 bbox 需换算；VISUAL 父子与 Docling label 不对齐 |
| Docling → content_list | 0..1000 整数化损失；扁平化丢树 |
| Unstructured/MinerU → Docling | 需补 prov.charspan（上游常没有）；extra 命名空间冲突 |
| 任意 → file-parser-api | 必须压成 `content+metadata` 扁平契约；250 个平铺字段 |

**版本化可借鉴**：`CURRENT_VERSION` + `SCHEMA_VERSION_HISTORY` + `check_version_is_compatible`（major 锁死、minor 兼容窗口、兼容时 rewrite）。

**结论**：DoclingDocument 适合作为**引擎适配层的目标形态与测试金标准**（最强表达力），不适合作为 Pumice 对外 wire format——会把 docling-core 的版本节奏、extra allow 策略、以及大量 RAG 不用的字段绑进公共契约。

### 4.2 选项 B：DocVortex middle 作 IR

**优点**：wire identity 强制（schema+schema_version）；bbox 严格归一化；页/块显式有序；HEADER/FOOTER 类型齐全；**拒绝静默迁移**（from_dict 直接 raise）——契约纪律最好。

**缺点**：与 file-parser-api 扁平 ParsedFile 形状不同；content_list 0..1000 口径仍需适配；库是外部依赖（myhloli/DocVortex），私有化要锁版本；charspan/句级定位仍缺。

**结论**：可作**内部 PDF IR 候选**（若默认 PDF 引擎是 MinerU 系），但仍要映射到 Pumice 对外契约。

### 4.3 选项 C：自建 Pumice core schema（推荐）

理由：
1. 对外要有自己的形状，且坐标与页码口径必须一次定准——口径错了所有接入方都要跟着错（09 记录的既有契约正是因为口径混用才难拆解）；
2. 需要补上 `schema_version`、`source_quality`、句级定位字段——Docling/Unstructured 都不齐；
3. 引擎 IR（Docling / DocVortex / 原生 Office）作为**入站适配**，映射进 core，而不是泄漏出去；
4. 扩展走 `extra` 受控命名空间（学 Docling `ns__field`，学 file-parser-api 丢弃策略但改成白名单透传）。

**推荐结构**（不是实现，是评审骨架）：

```text
ParsedFile
  content: str
  schema_version: str          # 新增，semver
  metadata: ParsedFileMetadata
    # —— 核心面（跨格式共有、消费方普遍需要）——
    page_number, page_label, content_origin, source_quality,
    heading_level, reading_order, x/y/width/height (0..1),
    char_* (UTF-16 半开 + 基底凭据), engine_warnings, truncated, extra
    # —— Pumice 扩展（新增需过「RAG 价值」门禁）——
    engine_name, engine_output_ref,   # 来源标记
    confidence,                        # 可选，引擎级或块级
    schema_version 同步到 metadata?    # 建议顶层与 metadata 双写
```

### 4.4 版本化与协商策略

| 策略 | 借鉴 | Pumice 落点 |
|---|---|---|
| 顶层 `schema_version` 必填 | DocVortex required | `ParsedFile.schema_version` |
| semver + 兼容窗口 | Docling `check_version_is_compatible` | major 变更=破坏；minor 只增可选字段；读方拒 doc minor > 自己 |
| 显式变更史 | `SCHEMA_VERSION_HISTORY` | `docs/schema-changelog` 或 JSON 常量 |
| 拒绝静默迁移 | DocVortex `from_dict` raise | 旧 major 不读，返回明确错误，要求重解析 |
| 扩展协商 | Docling `namespace__field` + file-parser-api extra | `extra` 白名单前缀（如 `pumice__*` / `engine__*`），未知键丢弃并 warning |
| 下游兼容 | 09 §一：Rust 侧宽松 serde（`#[serde(default)]` + 自定义宽松反序列化器），默认接受未知字段 | 生产者只吐已声明字段；extras 不进主路径（收窄策略，非下游强制） |

### 4.5 句级定位 / 引用定位可借鉴点

外部生态**没有**可直接照搬的句级 schema；可借鉴的是设计原则 + file-parser-api 一手实现：

1. **区间单位显式**：UTF-16 码元、半开 `[start,end)`——emoji 否则全局 off-by-one（file-parser-api `CHAR_OFFSET_UNIT`）。
2. **基底凭据**：`char_basis` + `length` + `sha256`，消费方比对确认同一段文本，对不上宁可偏移不可用。
3. **四失败语义不合并**：`not_found`(404 幻觉) / `ambiguous`(409 多处) / `no_text_layer`(422 无文本层) / `scan_truncated`(422 截断不可信)——「错的框比没有框更危险」。
4. **作用域**：`page` vs `document` 页内/文档级偏移分开。
5. **匹配口径单点**：`compact_with_index`（去空白+去零宽+NFKC+小写），定位与高亮共用同一原语。
6. 上游 Docling `CharSpan` 只到块级字符区间——**Pumice 句级是在其上加一层编排**，不是替代。

## 五、对 Pumice 的含义

### 5.1 统一 schema 骨架（可直接评审）

**顶层**

| 字段 | 类型 | 语义 | 来源标记 |
|---|---|---|---|
| `content` | str | 主文本（保持既有） | 引擎产出后归一 |
| `schema_version` | str | semver，**必填** | Pumice 定义 |
| `metadata` | object | 见下 | 混合 |

**metadata 核心（兼容既有，禁止改语义）**

| 字段 | 语义 | 备注 |
|---|---|---|
| `page_number` | 0-based 物理页 | 下游硬编码 |
| `page_label` / `page_label_tag` | 1-based 字符串 + 标签 | |
| `content_origin` | body/title/list/table/header/footer/… | 过滤 |
| `source_quality` | high/medium/low/synthetic/unknown | 排序/门禁 |
| `heading_level` | 标题层级 | chunk 上下文 |
| `reading_order` | 0-based 单调序 | 多栏 |
| `x,y,width,height` | 0..1 左上归一 | 引用框 |
| `char_start/end`, `char_basis`, `char_basis_length/sha256` | UTF-16 半开 + 基底凭据 | locate |
| `char_bbox`, `char_segments` | 块级/逐段锚 | 高亮 |
| `engine_name`, `engine_warnings` | 来源与告警 | 可追溯 |
| `truncated`, `truncate_reason(s)` | 截断诚实上报 | |
| `extra` | 受控扩展 | 白名单前缀 |

**Pumice 新增候选（每条须过 RAG 价值门禁）**

| 字段 | 语义 | 借鉴 |
|---|---|---|
| `schema_version`（metadata 内冗余可选） | 与顶层一致 | DocVortex |
| `confidence` | 引擎级或块级 0..1 | Docling BasePrediction |
| `content_layer` 或并入 content_origin | body/furniture/background | Docling ContentLayer |
| `source_producer` | 引擎+版本（name/version） | DocVortex Producer |
| `table_grid_ref` / 局部表字段 | 表格结构引用 | Docling TableData（已有局部） |
| 句级 locate 结果形状 | 见 4.5 | file-parser-api 一手 |

**来源标记方式**：每个可选扩展字段注明 `origin: engine|derived|inherited`（文档层约定即可，不强制进 wire）；引擎原生字段进 `extra.engine__*`，Pumice 派生字段进 `extra.pumice__*`。

### 5.2 版本化策略（评审项）

1. `schema_version` 必填；首版建议 `1.0.0`。
2. minor：只增可选字段；major：改语义/删字段/改坐标或页码口径。
3. 读方（接入方的 SDK / CLI）实现与 Docling 相同的兼容检查：major 必须等，doc minor ≤ 支持的 minor。
4. 变更史强制记入 changelog（学 `SCHEMA_VERSION_HISTORY`）。
5. 不兼容时**显式失败**（学 DocVortex），禁止静默降级解析。
6. `extra` 未知键：warning + 丢弃。这是 Pumice 自己定的收窄策略（09 §一 实测既有 Rust 侧实为宽松 serde，丢弃并非消费方强制要求）。

### 5.3 不做什么

- 不把 DoclingDocument / middle.json 直接暴露为公共 API 类型。
- 不为「可能有用」的 200+ 字段建模——09 号调研显示既有消费方只读 ~20 个，平铺式字段面必然膨胀。
- 不在 Pumice 重复实现 chunking（chunking 归接入方自己那一层）；只保证 heading/表格边界/阅读顺序/质量信号可被 chunk 消费。
- 不发明第二套句级匹配口径；复用/对齐 `compact_with_index` 语义。

## 来源索引（一手）

| 主题 | URL |
|---|---|
| DoclingDocument | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/document.py |
| Docling 版本常量/历史 | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/constants.py |
| Docling BaseMeta/confidence | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/meta.py |
| Docling ContentLayer | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/content_layer.py |
| Docling Provenance/PageItem | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/reference.py |
| Docling CharSpan | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/common/scalars.py |
| Docling DocItemLabel | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/types/doc/labels.py |
| Docling chunker base | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/transforms/chunker/base.py |
| Docling DocMeta/excluded_embed | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/transforms/chunker/doc_chunk.py |
| Docling HierarchicalChunker | https://raw.githubusercontent.com/docling-project/docling-core/main/docling_core/transforms/chunker/hierarchical_chunker.py |
| Unstructured Element/Metadata/Consolidation | https://raw.githubusercontent.com/Unstructured-IO/unstructured/main/unstructured/documents/elements.py |
| DocVortex schema（PyPI 独立包） | https://raw.githubusercontent.com/myhloli/DocVortex/main/src/docvortex/schema.py |
| DocVortex middle JSON Schema | https://raw.githubusercontent.com/myhloli/DocVortex/main/schemas/middle-2.0.json |
| DocVortex 仓库 | https://github.com/myhloli/DocVortex · https://pypi.org/project/docvortex/ |
| MinerU content_list common | https://raw.githubusercontent.com/opendatalab/MinerU/master/mineru/render/_internal/content_list/common.py |
| MinerU content_list v1 | https://raw.githubusercontent.com/opendatalab/MinerU/master/mineru/render/_internal/content_list/v1.py |
| MinerU 输出文件说明 | https://raw.githubusercontent.com/opendatalab/MinerU/master/docs/en/reference/output_files.md |
| MarkItDown Result/Converter | https://raw.githubusercontent.com/microsoft/markitdown/main/packages/markitdown/src/markitdown/_base_converter.py |
| MarkItDown StreamInfo | https://raw.githubusercontent.com/microsoft/markitdown/main/packages/markitdown/src/markitdown/_stream_info.py |
| LangChain Document | https://raw.githubusercontent.com/langchain-ai/langchain/master/libs/core/langchain_core/documents/base.py |
| LlamaIndex Node schema | https://raw.githubusercontent.com/run-llama/llama_index/main/llama-index-core/llama_index/core/schema.py |
| pdfplumber Page | https://raw.githubusercontent.com/jsvine/pdfplumber/master/pdfplumber/page.py |
| PyMuPDF Page | https://pymupdf.readthedocs.io/en/latest/page.html |
| Vespa chunk 字段 | https://docs.vespa.ai/en/working-with-chunks.html |
| Vespa schemas | https://docs.vespa.ai/en/schemas.html |
| ES mapping | https://www.elastic.co/guide/en/elasticsearch/reference/current/mapping.html |
| 既有契约（私有仓） | `zhiman/file-parser-api`：`app/models/parsed_file.py`、`app/api/locate_sentence.py`、`app/parser/sentence_locator.py`；见本目录 `09-existing-contract.md` |

## 存疑与未查到

1. **ES/OpenSearch「RAG page citation」官方字段规范**：mapping 专页未给出 citation 标准；业界实践是框架自定义 `metadata.page`。未找到单一权威规范。
2. **DocVortex 与 MinerU 版本耦合**：MinerU 锁 `docvortex>=0.7.2,<0.8`，而 PyPI 最新为 0.8.0——私有化需钉死与所用 MinerU 版本匹配的 DocVortex 版本（以 MinerU 依赖声明为准）。
3. **Unstructured `CoordinateSystem` 全量枚举**未逐项展开；跨引擎换算时需按 system 分支。
4. **file-parser-api 字段全表**见 09（~250 字段）；本节只抽 schema 生态相关子集。
5. marker/PaddleOCR/Unstructured partition 的独立输出 schema 未在本节展开（与 01 重叠处以 01 为准）。
