# -*- coding: utf-8 -*-
"""下载记录作者合并测试：同一主播不同 UID 只显示一条。"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.manager.database import Database


def make_database(tmp_path):
    database = Database.__new__(Database)
    database.file = tmp_path / "DouK-Downloader.db"
    database.database = None
    database.cursor = None
    return database


def test_same_author_name_merges_and_delete_removes_all_uids(tmp_path):
    async def scenario():
        database = make_database(tmp_path)
        async with database:
            rows = [
                ("work-1", "uid-main", "绿小林子", "账号作品"),
                ("work-2", "uid-main", "绿小林子", "账号作品"),
                ("work-3", "uid-other", "绿小林子", "账号作品"),
                ("work-4", "uid-third", "绿小林子", "账号作品"),
                ("work-5", "uid-main", "绿小林子", "收藏作品"),
                ("work-6", "uid-cry", "哭泣", "账号作品"),
                ("work-7", "uid-empty-1", "", "账号作品"),
                ("work-8", "uid-empty-2", "", "账号作品"),
            ]
            for work_id, uid, name, source in rows:
                await database.write_download_data(work_id, uid, name, source)

            authors = await database.list_download_authors()
            green_account = [
                row for row in authors if row[1] == "绿小林子" and row[2] == "账号作品"
            ]
            assert len(green_account) == 1
            assert green_account[0][3] == 4
            assert set(green_account[0][4]) == {
                "uid-main",
                "uid-other",
                "uid-third",
            }
            # 同名不同来源仍分开；不同作者和空作者名不乱合并。
            assert len(
                [
                    row
                    for row in authors
                    if row[1] == "绿小林子" and row[2] == "收藏作品"
                ]
            ) == 1
            assert len([row for row in authors if row[1] == "哭泣"]) == 1
            assert len([row for row in authors if not row[1]]) == 2

            deleted = await database.delete_download_data_by_author(
                green_account[0][4], "账号作品"
            )
            assert deleted == 4
            remaining = await database.list_download_authors()
            assert not [
                row
                for row in remaining
                if row[1] == "绿小林子" and row[2] == "账号作品"
            ]
            assert [
                row
                for row in remaining
                if row[1] == "绿小林子" and row[2] == "收藏作品"
            ]

    asyncio.run(scenario())
