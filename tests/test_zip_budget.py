"""ZIP 容器安全预算的测试。

钉住的是**攻击形态被拦住**，不是实现细节。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from pumice.errors import ParseError
from pumice.plugins.common import (
    MAX_ZIP_MEMBER_MIN_BYTES,
    MAX_ZIP_MEMBER_RATIO,
    open_zip_safely,
)


def _zip_with_member(name: str, payload: bytes, compresslevel: int = 9) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as archive:
        archive.writestr(name, payload)
    return buffer.getvalue()


def test_normal_zip_is_accepted():
    archive = open_zip_safely(_zip_with_member("a.txt", b"hello world"))
    assert archive.namelist() == ["a.txt"]
    archive.close()


def test_member_with_extreme_ratio_is_rejected():
    """典型 zip-bomb：1 KB 压缩 → 几十 MB 解压。

    总体积可能还在总预算内，但**解压瞬时**吃爆内存——所以要按成员查。
    """
    payload = b"\0" * (MAX_ZIP_MEMBER_MIN_BYTES * 2)
    data = _zip_with_member("bomb.bin", payload)
    with pytest.raises(ParseError) as exc:
        open_zip_safely(data)
    assert exc.value.code == "too_large"


def test_high_ratio_but_small_member_is_accepted():
    """压缩比高但体积小——解压峰值有界，不是炸弹。

    合法的 EMF/WMF 与重复内容 XML 能到 100~400x，按体积一刀切会误杀。
    """
    payload = b"\0" * (1024 * 1024)
    data = _zip_with_member("emf.bin", payload)
    archive = open_zip_safely(data)
    archive.close()


def test_member_ratio_threshold_is_respected():
    """刚好在阈值内（ratio 不超、但体积超下限）不该拦。

    样本用**不可压缩**的数据（伪随机），压缩比接近 1——这样测的是
    「体积闸在、比例闸不在」这一组合。
    """
    import random

    rng = random.Random(20261220)
    size = MAX_ZIP_MEMBER_MIN_BYTES + 1024
    raw = bytes(rng.getrandbits(8) for _ in range(size))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("big.bin", raw)
    data = buffer.getvalue()
    # 确认这个样本的 ratio 确实在阈值内
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.infolist()[0]
        assert info.file_size // max(1, info.compress_size) <= MAX_ZIP_MEMBER_RATIO
    archive = open_zip_safely(data)
    archive.close()


def test_too_many_members_is_rejected():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index in range(10_001):
            archive.writestr(f"f{index}.txt", b"x")
    with pytest.raises(ParseError) as exc:
        open_zip_safely(buffer.getvalue())
    assert exc.value.code == "too_large"


def test_non_zip_is_rejected_as_corrupt():
    with pytest.raises(ParseError) as exc:
        open_zip_safely(b"not a zip at all")
    assert exc.value.code == "corrupt"
