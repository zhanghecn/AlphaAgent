"""全量回放内存释放:重算结束(含失败)必须 gc+malloc_trim,归还 OS。

实测(worker 容器,2026-10-29):build_events 峰值 7584MiB,del+gc 后 1789MiB,
malloc_trim 后 176MiB——不 trim 时 worker 常驻 2.7GiB。
"""

import pytest

from alphaagent.server.services.high_relay import service as hpr_service


def test_run_backtest_sync_releases_rebuild_memory(monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(hpr_service, "_execute_rebuild", lambda run_id: {"summary": {}})
    monkeypatch.setattr(hpr_service.repository, "create_rebuild_run", lambda *a, **k: 1)
    monkeypatch.setattr(hpr_service, "release_rebuild_memory", lambda: calls.append(1))

    hpr_service.run_backtest_sync()

    assert calls == [1]


def test_run_backtest_sync_releases_memory_on_failure(monkeypatch) -> None:
    def boom(run_id: int) -> None:
        raise RuntimeError("rebuild failed")

    calls: list[int] = []
    monkeypatch.setattr(hpr_service, "_execute_rebuild", boom)
    monkeypatch.setattr(hpr_service.repository, "create_rebuild_run", lambda *a, **k: 1)
    monkeypatch.setattr(hpr_service, "release_rebuild_memory", lambda: calls.append(1))

    with pytest.raises(RuntimeError):
        hpr_service.run_backtest_sync()

    assert calls == [1]
