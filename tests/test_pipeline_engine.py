"""边找边下流水线测试：第一页就开下、找和下重叠、计数、停止、出错。"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.gui.logic import PipelineEngine  # noqa: E402


def page(start, n):
    return [{"id": str(i)} for i in range(start, start + n)]


def test_first_page_starts_downloading_before_produce_done():
    events = []

    async def scenario():
        done_ids = set()

        async def download_one(work):
            events.append(("dl_start", work["id"], time.perf_counter()))
            await asyncio.sleep(0.05)
            done_ids.add(work["id"])

        async def is_downloaded(work):
            return work["id"] in done_ids

        async def has_id(work_id):
            return work_id in {"1", "2"}  # 两个已下过，应跳过

        async def produce(emit):
            await emit(page(0, 6))  # 第一页
            events.append(("page1_emitted", None, time.perf_counter()))
            await asyncio.sleep(0.3)  # 找下一页要等
            await emit(page(6, 6))
            events.append(("produce_done", None, time.perf_counter()))

        engine = PipelineEngine(download_one, is_downloaded, has_id)
        return await engine.run(produce)

    summary = asyncio.run(scenario())
    first_dl = next(t for kind, _i, t in events if kind == "dl_start")
    produce_done = next(t for kind, _i, t in events if kind == "produce_done")
    print(f"首个下载开始比找完早 {produce_done - first_dl:.2f}s")
    assert first_dl < produce_done - 0.2  # 没等全部找完就开下
    assert summary["ok"] == 10
    assert summary["skipped"] == 2
    assert summary["fail"] == 0
    assert summary["seen"] == 12
    assert summary["stopped"] is False
    assert summary["error"] is None


def test_retry_fail_and_produce_error():
    attempts = {}

    async def scenario():
        async def download_one(work):
            attempts[work["id"]] = attempts.get(work["id"], 0) + 1
            await asyncio.sleep(0.01)

        async def is_downloaded(work):
            if work["id"] == "5":
                return False  # 永远失败
            if work["id"] == "3" and attempts["3"] < 2:
                return False  # 重试后成功
            return True

        async def has_id(_work_id):
            return False

        async def produce(emit):
            await emit(page(0, 8))
            raise RuntimeError("找作品中途断了")

        engine = PipelineEngine(download_one, is_downloaded, has_id)
        return await engine.run(produce)

    summary = asyncio.run(scenario())
    assert summary["ok"] == 7
    assert summary["fail"] == 1
    assert "找作品中途断了" in summary["error"]


def test_stop():
    async def scenario():
        done_ids = set()

        async def download_one(work):
            await asyncio.sleep(0.2)
            done_ids.add(work["id"])

        async def is_downloaded(work):
            return work["id"] in done_ids

        async def has_id(_work_id):
            return False

        async def produce(emit):
            await emit(page(0, 20))
            await asyncio.sleep(5)

        engine = PipelineEngine(download_one, is_downloaded, has_id)
        task = asyncio.create_task(engine.run(produce))
        await asyncio.sleep(0.1)
        engine.request_stop()
        return await asyncio.wait_for(task, timeout=3)

    summary = asyncio.run(scenario())
    assert summary["stopped"] is True
    assert summary["remaining"] > 0
