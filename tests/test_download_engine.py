"""并发下载引擎测试：速度、计数、重试、停止、跳过分流。"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.gui.logic import DownloadEngine, split_works  # noqa: E402


def works(n):
    return [
        {"id": str(i), "desc": f"作品{i}", "create_timestamp": 1000 - i}
        for i in range(n)
    ]


def test_concurrent_faster_than_serial():
    async def scenario(concurrency):
        done_ids = set()

        async def download_one(work):
            await asyncio.sleep(0.2)
            done_ids.add(work["id"])

        async def is_downloaded(work):
            return work["id"] in done_ids

        todo, done = works(12), []
        engine = DownloadEngine(download_one, is_downloaded, concurrency=concurrency)
        start = time.perf_counter()
        summary = await engine.run(todo, done)
        return time.perf_counter() - start, summary, todo, done

    serial_t, serial_s, _, _ = asyncio.run(scenario(1))
    conc_t, conc_s, todo, done = asyncio.run(scenario(4))
    print(f"串行 {serial_t:.2f}s 并发4 {conc_t:.2f}s")
    assert serial_s["ok"] == 12 and conc_s["ok"] == 12
    assert len(todo) == 0 and len(done) == 12
    assert conc_t < serial_t / 2.5


def test_counts_retry_and_fail():
    attempts = {}

    async def download_one(work):
        attempts[work["id"]] = attempts.get(work["id"], 0) + 1
        await asyncio.sleep(0.01)

    async def is_downloaded(work):
        # 3 号第一次失败重试后成功；5 号永远失败
        if work["id"] == "5":
            return False
        if work["id"] == "3" and attempts["3"] < 2:
            return False
        return True

    todo, done = works(8), []
    engine = DownloadEngine(download_one, is_downloaded, retries=1, concurrency=4)
    summary = asyncio.run(engine.run(todo, done))
    assert summary == {"ok": 7, "fail": 1, "stopped": False, "remaining": 1}
    assert [w["id"] for w in todo] == ["5"]
    assert attempts["3"] == 2 and attempts["5"] == 2


def test_stop():
    async def scenario():
        async def download_one(work):
            await asyncio.sleep(0.3)

        async def is_downloaded(work):
            return True

        todo, done = works(20), []
        engine = DownloadEngine(download_one, is_downloaded, concurrency=4)
        task = asyncio.create_task(engine.run(todo, done))
        await asyncio.sleep(0.35)
        engine.request_stop()
        return await task, todo, done

    summary, todo, done = asyncio.run(scenario())
    assert summary["stopped"] is True
    assert summary["ok"] == len(done) == 4
    assert summary["remaining"] == len(todo) == 16


def test_split_skips_downloaded():
    async def has_id(work_id):
        return work_id in {"1", "3"}

    todo, done = asyncio.run(split_works(works(5), has_id))
    assert [w["id"] for w in done] == ["1", "3"]
    assert [w["id"] for w in todo] == ["0", "2", "4"]


if __name__ == "__main__":
    test_concurrent_faster_than_serial()
    test_counts_retry_and_fail()
    test_stop()
    test_split_skips_downloaded()
    print("全部通过")
