from asyncio import CancelledError
from time import time
from contextlib import suppress
from shutil import move

from aiosqlite import Row, connect

from ..custom import VOLUME

__all__ = ["Database"]


class Database:
    __FILE = "DouK-Downloader.db"

    def __init__(
        self,
    ):
        self.file = VOLUME.joinpath(self.__FILE)
        self.database = None
        self.cursor = None

    async def __connect_database(self):
        self.database = await connect(self.file)
        self.database.row_factory = Row
        self.cursor = await self.database.cursor()
        await self.__create_table()
        await self.__write_default_config()
        await self.__write_default_option()
        await self.database.commit()

    async def __create_table(self):
        await self.database.execute(
            """CREATE TABLE IF NOT EXISTS config_data (
            NAME TEXT PRIMARY KEY,
            VALUE INTEGER NOT NULL CHECK(VALUE IN (0, 1))
            );"""
        )
        await self.database.execute(
            "CREATE TABLE IF NOT EXISTS download_data (ID TEXT PRIMARY KEY, AUTHOR_UID TEXT, AUTHOR_NAME TEXT, SOURCE TEXT);"
        )
        # 旧数据库缺少新列时自动补上，老记录不受影响
        # （已存在的列会报错，直接忽略即可）
        for _column in ("AUTHOR_UID TEXT", "AUTHOR_NAME TEXT", "SOURCE TEXT"):
            try:
                await self.database.execute(
                    f"ALTER TABLE download_data ADD COLUMN {_column};"
                )
            except Exception:
                pass
        await self.database.execute("""CREATE TABLE IF NOT EXISTS mapping_data (
        ID TEXT PRIMARY KEY,
        NAME TEXT NOT NULL,
        MARK TEXT NOT NULL
        );""")
        await self.database.execute("""CREATE TABLE IF NOT EXISTS option_data (
        NAME TEXT PRIMARY KEY,
        VALUE TEXT NOT NULL
        );""")
        # 服务器上已不存在（404）的文件记在这里：连续两次都
        # 404 后一段时间内直接跳过，不再每次更新都重试一遍、
        # 报一遍未完成。过期后会再试，不会永久误杀。
        await self.database.execute("""CREATE TABLE IF NOT EXISTS missing_file_data (
        WORK_ID TEXT NOT NULL,
        FILE_NAME TEXT NOT NULL,
        COUNT INTEGER NOT NULL DEFAULT 1,
        LAST_SEEN INTEGER NOT NULL,
        PRIMARY KEY (WORK_ID, FILE_NAME)
        );""")

    async def __write_default_config(self):
        await self.database.execute("""INSERT OR IGNORE INTO config_data (NAME, VALUE)
                            VALUES ('Record', 1),
                            ('Logger', 0),
                            ('Disclaimer', 0);""")

    async def __write_default_option(self):
        await self.database.execute("""INSERT OR IGNORE INTO option_data (NAME, VALUE)
                            VALUES ('Language', 'zh_CN');""")

    async def read_config_data(self):
        await self.cursor.execute("SELECT * FROM config_data")
        return await self.cursor.fetchall()

    async def read_option_data(self):
        await self.cursor.execute("SELECT * FROM option_data")
        return await self.cursor.fetchall()

    async def update_config_data(
        self,
        name: str,
        value: int,
    ):
        await self.database.execute(
            "REPLACE INTO config_data (NAME, VALUE) VALUES (?,?)", (name, value)
        )
        await self.database.commit()

    async def update_option_data(
        self,
        name: str,
        value: str,
    ):
        await self.database.execute(
            "REPLACE INTO option_data (NAME, VALUE) VALUES (?,?)", (name, value)
        )
        await self.database.commit()

    async def update_mapping_data(self, id_: str, name: str, mark: str):
        await self.database.execute(
            "REPLACE INTO mapping_data (ID, NAME, MARK) VALUES (?,?,?)",
            (id_, name, mark),
        )
        await self.database.commit()

    async def read_mapping_data(self, id_: str):
        await self.cursor.execute(
            "SELECT NAME, MARK FROM mapping_data WHERE ID=?", (id_,)
        )
        return await self.cursor.fetchone()

    async def has_download_data(self, id_: str) -> bool:
        await self.cursor.execute("SELECT ID FROM download_data WHERE ID=?", (id_,))
        return bool(await self.cursor.fetchone())

    async def write_download_data(
        self,
        id_: str,
        author_uid: str = None,
        author_name: str = None,
        source: str = None,
    ):
        await self.database.execute(
            "INSERT OR IGNORE INTO download_data (ID) VALUES (?);", (id_,)
        )
        # 顺带记下作者：新版下载的作品才有作者信息，旧记录留空
        if author_uid or author_name:
            await self.database.execute(
                "UPDATE download_data SET AUTHOR_UID=?, AUTHOR_NAME=? WHERE ID=?;",
                (author_uid or "", author_name or "", id_),
            )
        # 顺带记下这部作品是从哪个功能下载的（如“账号作品”“收藏作品”），
        # 删除作者记录时据此分开处理，不同来源互不牵连
        if source:
            await self.database.execute(
                "UPDATE download_data SET SOURCE=? WHERE ID=?;",
                (source, id_),
            )
        await self.database.commit()

    async def list_download_authors(self) -> list:
        """按“作者名 + 来源”汇总下载记录。

        每行是（代表 UID，昵称，来源，作品数，全部 UID）。
        同一主播少数作品的 UID 可能与大多数不一致（共创或平台
        字段差异），只按 UID 分组会把一个人拆成好几行；有作者名
        时按名字合并。作者名为空的旧记录仍按 UID 分开，避免把
        不同作者乱合并。同一作者不同来源仍分行，删除时各删各的。
        """
        await self.cursor.execute(
            "SELECT AUTHOR_UID, MAX(AUTHOR_NAME) AS AUTHOR_NAME, "
            "IFNULL(SOURCE, '') AS SOURCE, COUNT(*) AS CNT "
            "FROM download_data WHERE AUTHOR_UID IS NOT NULL AND AUTHOR_UID != '' "
            "GROUP BY AUTHOR_UID, IFNULL(SOURCE, '') ORDER BY CNT DESC, AUTHOR_NAME;"
        )
        merged = {}
        for row in await self.cursor.fetchall():
            uid = str(row["AUTHOR_UID"] or "")
            name = str(row["AUTHOR_NAME"] or "").strip()
            source = str(row["SOURCE"] or "")
            count = int(row["CNT"] or 0)
            key = (name, source) if name else (uid, source)
            current = merged.get(key)
            if current is None:
                merged[key] = [uid, name, source, count, [uid]]
            else:
                current[3] += count
                if uid not in current[4]:
                    current[4].append(uid)
        rows = [
            (uid, name, source, count, tuple(uids))
            for uid, name, source, count, uids in merged.values()
        ]
        rows.sort(key=lambda row: (-row[3], row[1]))
        return rows

    async def delete_download_data_by_author(
        self, author_uid: str | list | tuple, source: str = None
    ) -> int:
        """删掉某一个作者的下载记录，返回删掉的作品数。

        author_uid 可以是合并显示行包含的全部 UID；source 为
        None 时删该作者的全部记录，给了来源时只删那个来源下
        的记录（如只删“账号作品”的，不动“收藏作品”的）。
        """
        if isinstance(author_uid, (list, tuple, set)):
            uids = [str(uid) for uid in author_uid if str(uid)]
        else:
            uids = [str(author_uid)] if str(author_uid) else []
        if not uids:
            return 0
        placeholders = ",".join("?" for _ in uids)
        if source is None:
            where, args = f"AUTHOR_UID IN ({placeholders})", tuple(uids)
        else:
            where = f"AUTHOR_UID IN ({placeholders}) AND IFNULL(SOURCE, '')=?"
            args = (*uids, source)
        await self.cursor.execute(
            f"SELECT COUNT(*) AS CNT FROM download_data WHERE {where};",
            args,
        )
        row = await self.cursor.fetchone()
        deleted = row["CNT"] if row else 0
        # 用户删记录是想重新下载，404 记住的跳过也要一并清掉
        await self.database.execute(
            "DELETE FROM missing_file_data WHERE WORK_ID IN "
            f"(SELECT ID FROM download_data WHERE {where});",
            args,
        )
        await self.database.execute(
            f"DELETE FROM download_data WHERE {where};", args
        )
        await self.database.commit()
        return deleted

    async def delete_download_data(
        self, ids: list | tuple | str, clear_missing: bool = False
    ):
        if not ids:
            return
        if isinstance(ids, str):
            ids = [ids]
        [await self.__delete_download_data(i, clear_missing) for i in ids]
        await self.database.commit()

    async def __delete_download_data(self, id_: str, clear_missing: bool = False):
        await self.database.execute("DELETE FROM download_data WHERE ID=?", (id_,))
        # 只有用户主动删记录想重新下载时才清 404 记住的跳过；
        # 程序内部清不可信记录时不能清，否则 404 记不住
        if clear_missing:
            await self.database.execute(
                "DELETE FROM missing_file_data WHERE WORK_ID=?", (id_,)
            )

    async def delete_all_download_data(self):
        await self.database.execute("DELETE FROM download_data")
        await self.database.execute("DELETE FROM missing_file_data")
        await self.database.commit()

    async def read_missing_file(self, work_id: str, file_name: str):
        await self.cursor.execute(
            "SELECT COUNT, LAST_SEEN FROM missing_file_data "
            "WHERE WORK_ID=? AND FILE_NAME=?",
            (work_id, file_name),
        )
        row = await self.cursor.fetchone()
        if not row:
            return None
        return {"count": row["COUNT"], "last_seen": row["LAST_SEEN"]}

    async def note_missing_file(
        self, work_id: str, file_name: str, expire_seconds: int
    ) -> int:
        """记一次 404，返回累计次数；上次记录已过期则重新计数。"""
        now = int(time())
        old = await self.read_missing_file(work_id, file_name)
        count = 1
        if old and now - old["last_seen"] <= expire_seconds:
            count = old["count"] + 1
        await self.database.execute(
            "REPLACE INTO missing_file_data "
            "(WORK_ID, FILE_NAME, COUNT, LAST_SEEN) VALUES (?,?,?,?)",
            (work_id, file_name, count, now),
        )
        await self.database.commit()
        return count

    async def clear_missing_file(self, work_id: str, file_name: str):
        await self.database.execute(
            "DELETE FROM missing_file_data WHERE WORK_ID=? AND FILE_NAME=?",
            (work_id, file_name),
        )
        await self.database.commit()

    async def __aenter__(self):
        self.compatible()
        await self.__connect_database()
        return self

    async def close(self):
        with suppress(CancelledError):
            await self.cursor.close()
        await self.database.close()

    async def __aexit__(self, exc_type, exc_value, traceback):
        await self.close()

    def compatible(self):
        if (
            old := VOLUME.parent.joinpath(self.__FILE)
        ).exists() and not self.file.exists():
            move(old, self.file)
