"""标题层级推断。

按 Docling 的 heading-hierarchy 阶段的做法（MIT，IBM）——**逐个标题**按
信号优先级判定，而不是整篇文档一刀切：

1. **Numbering**：标题开头的编号标记（`1.` / `1.1` / `(a)` / `第 3 章`）。
   在法律与监管文档上比样式可靠得多——那种文档的字号往往整篇统一。
2. **Visual style**：字号优先，其次粗体 > 常规 > 斜体 > 全大写。

**没抄的两点**（各有理由）：

- **PDF 目录（bookmarks）**：pdf-inspector 不暴露书签，且目录匹配要按标题
  与页码做模糊匹配——在没有人工校准样本的情况下，误匹配会把正文判成
  标题。宁可少给层级，也不给错的（Docling 自己也说「a wrong level is
  worse than a missing one」）。
- **样式与编号的层级对齐**（Docling 那张「无编号标题参照有编号标题样式」
  的表）：需要至少两个已知层级的编号标题做基准，判断复杂且收益有限。

**层级是文档内相对的**：把实际出现的信号压缩成连续层级——文档从 `1.`
开始就该从 level 1 开始，而不是被一个从没出现的 `PART` 顶到 level 2。

**字号容差 5%**（抄 Docling 的 `style_size_tolerance` 默认值）：把每个
不同的字形高度都当一级，会从字形噪声里凭空造出层级。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Docling 的编号方案排序表（从高到低）。同一档内按深度细分。
# 抄自 docling/docs/usage/heading_levels.md 的默认 `numbering_schemes`。
_NUMBERING_SCHEMES: tuple[str, ...] = (
    "part",
    "chapter",
    "division",
    "subdivision",
    "article",
    "roman_u",
    "arabic",
    "alpha_u",
    "alpha_l",
    "roman_l",
)

# 编号关键字 → 方案。关键字后面必须跟编号才是标记
# （`Part-Year Method` 不是标记）。
_KEYWORD_PREFIXES: tuple[tuple[str, str], ...] = (
    ("part", "part"),
    ("chapter", "chapter"),
    ("division", "division"),
    ("subdivision", "subdivision"),
    ("article", "article"),
    ("part", "篇"),
    ("chapter", "章"),
    ("division", "节"),
    ("article", "条"),
)

_ROMAN = re.compile(r"^([IVXLCDM]+)\.?\s", re.IGNORECASE)
_ARABIC = re.compile(r"^(\d+)\.?\s")
_DOTTED = re.compile(r"^(\d+(?:\.\d+)+)\.?\s")
_ALPHA_U = re.compile(r"^([A-Z])\.\s")
_ALPHA_L = re.compile(r"^\(([a-z])\)\s")
_ROMAN_L = re.compile(r"^\(([ivxlcdm]+)\)\s", re.IGNORECASE)

# 字号容差：相差 5% 内算同一级（Docling 的 style_size_tolerance 默认值）。
SIZE_TOLERANCE = 0.05
# 层级上限：Core Schema 的 `heading_level` 是 1..6（HTML h1..h6 口径）。
# 推断按文档内样式聚类，候选多了会超出 6 级——超出的必须截到 6，
# 否则 `TextBlock` 校验失败、整个任务 500（生产上已被一份 PDF 撞到）。
MAX_HEADING_LEVEL = 6
# 标题的最大字符数：正文里字号偏大的段落不是标题。
MAX_HEADING_CHARS = 200


@dataclass(frozen=True)
class HeadingSignal:
    """一个标题候选的判定依据。"""

    level: int
    source: str  # "numbering" / "style"


def _numbering_level(text: str) -> int | None:
    """从标题开头的编号标记推断层级。返回 1..N，None 表示没有编号信号。

    层级是**方案内的相对次序**（`arabic` 排在 `roman_u` 之后），具体深度
    由调用方压缩。
    """
    stripped = text.strip()
    if not stripped:
        return None

    # 关键字标记：PART I / CHAPTER 1 / 第 1 章 / 第三节
    lowered = stripped.lower()
    for scheme, keyword in _KEYWORD_PREFIXES:
        if not lowered.startswith(keyword):
            continue
        rest = stripped[len(keyword) :].lstrip()
        # 关键字后面必须跟编号、罗马数字或字母才是标记
        if not rest or not (rest[0].isdigit() or rest[0].isalpha()):
            continue
        return _scheme_index(scheme)

    # 点分十进制：1.1 / 1.1.1 —— 与 arabic 同档，按深度细分
    dotted = _DOTTED.match(stripped)
    if dotted:
        depth = dotted.group(1).count(".") + 1
        return _scheme_index("arabic") * 100 + depth

    arabic = _ARABIC.match(stripped)
    if arabic:
        return _scheme_index("arabic") * 100 + 1

    alpha_u = _ALPHA_U.match(stripped)
    if alpha_u:
        return _scheme_index("alpha_u") * 100 + 1

    alpha_l = _ALPHA_L.match(stripped)
    if alpha_l:
        return _scheme_index("alpha_l") * 100 + 1

    roman_l = _ROMAN_L.match(stripped)
    if roman_l:
        return _scheme_index("roman_l") * 100 + 1

    roman_u = _ROMAN.match(stripped)
    if roman_u:
        return _scheme_index("roman_u") * 100 + 1

    return None


def _scheme_index(scheme: str) -> int:
    return _NUMBERING_SCHEMES.index(scheme) + 1


def _style_rank(size: float, bold: bool, italic: bool, all_caps: bool) -> tuple:
    """样式排名。字号优先，其次粗体 > 常规 > 斜体 > 全大写。

    抄 Docling 的视觉样式阶段：先按字号，再按 weight、slant、大小写分。
    字号容差在**聚类时**应用（见 `_cluster_sizes`），不在这里——
    直接把字号换算成桶会把相近的字号分到不同桶（20.0 → 40，20.8 → 41），
    容差反而失效。
    """
    return (size, 1 if bold else 0, 0 if italic else 1, 1 if all_caps else 0)


def infer_heading_levels(
    candidates: list[tuple[str, float, bool, bool]],
) -> dict[int, int]:
    """推断一批标题候选的层级。

    `candidates` 是 (文本, 字号, 是否粗体, 是否斜体) 的列表，按文档顺序。

    返回 {候选下标: 层级}。层级从 1 开始连续——文档里实际出现的信号会被
    压缩成连续的层级（Docling：levels are relative to the document）。

    **判定顺序**（逐个标题，抄 Docling）：编号信号优先，没有编号才看样式。
    """
    if not candidates:
        return {}

    numbering: list[int | None] = []
    style_ranks: list[tuple] = []
    for text, size, bold, italic in candidates:
        numbering.append(_numbering_level(text))
        style_ranks.append(_style_rank(size, bold, italic, _is_all_caps(text)))

    # 收集所有出现的信号，排序后压缩成连续层级。
    numbering_values = sorted({v for v in numbering if v is not None})
    # 样式排名里字号越大越是「顶层标题」，所以要**倒序**映射：
    # 最大的字号 → level 1，最小的字号 → level N。
    # 字号先按容差聚类（`_cluster_sizes`），同簇内再按字重/斜体/大写分。
    clusters = _cluster_sizes([rank[0] for rank in style_ranks])
    style_values = sorted(
        {
            (_cluster_key(rank[0], clusters), rank[1], rank[2], rank[3])
            for rank in style_ranks
        },
        reverse=True,
    )

    result: dict[int, int] = {}
    for index, (text, size, bold, italic) in enumerate(candidates):
        num = numbering[index]
        if num is not None:
            # 编号信号：同方案内按深度细分（1. / 1.1 / 1.1.1）
            level = numbering_values.index(num) + 1
        else:
            # 样式信号：按样式排名在文档内出现的样式集合里的位置
            rank = style_ranks[index]
            key = (_cluster_key(rank[0], clusters), rank[1], rank[2], rank[3])
            level = style_values.index(key) + 1
        result[index] = min(level, MAX_HEADING_LEVEL)
    return result


def _cluster_sizes(sizes: list[float]) -> list[float]:
    """把字号按容差聚类，返回每簇的代表值（从大到小）。

    Docling 的 `style_size_tolerance` 默认 5%：相差 5% 内算同一级。
    「每个不同的字形高度都当一级」会从字形噪声里凭空造出层级——比如
    "Securing and protecting" 因为有降字母，比同字体的 "Contents" 高出
    两三个点。
    """
    unique = sorted({round(s, 3) for s in sizes if s > 0}, reverse=True)
    if not unique:
        return []
    clusters: list[list[float]] = []
    for size in unique:
        if clusters and abs(clusters[-1][-1] - size) <= clusters[-1][-1] * SIZE_TOLERANCE:
            clusters[-1].append(size)
        else:
            clusters.append([size])
    return [sum(group) / len(group) for group in clusters]


def _cluster_key(size: float, clusters: list[float]) -> float:
    """找一个字号落在哪个簇里。"""
    for cluster in clusters:
        if abs(cluster - size) <= cluster * SIZE_TOLERANCE:
            return cluster
    return size


def _is_all_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2:
        return False
    return all(c.isupper() for c in letters)


def is_heading_candidate(text: str, size: float, body_size: float) -> bool:
    """这个块是不是标题候选。

    判据（视觉样式阶段的基本门槛）：字号明显大于正文，或（字号接近正文
    但）加粗且行短。纯字号判据在正文里出现大字号时会误判，所以要求
    标题通常是短行。
    """
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_HEADING_CHARS:
        return False
    if size <= 0:
        return False
    return size > body_size * (1 + SIZE_TOLERANCE)
