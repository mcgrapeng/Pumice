"""测试夹具。"""

from __future__ import annotations

import os

import pytest


@pytest.fixture
def plugin_module(tmp_path, monkeypatch):
    """写一个临时插件模块，并让内核子进程也能 import 到它。"""

    def _make(name: str, source: str) -> str:
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv(
            "PYTHONPATH",
            os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]),
        )
        monkeypatch.setenv("PUMICE_PLUGIN_MODULES", name)
        return name

    return _make
