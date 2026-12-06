"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        self.active_state = ContextVar("workbench_state_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, data TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            # 既有库的签名结果若没有确认编号，按结果编号补齐，保证证据可追溯。
            row = db.execute(
                "SELECT records FROM modules WHERE name='result'").fetchone()
            if row:
                rows = json.loads(row[0])
                changed = False
                for item in rows:
                    if not item.get("确认编号"):
                        item["确认编号"] = f"CONF-{item.get('结果编号', item.get('id'))}"
                        changed = True
                if changed:
                    db.execute(
                        "UPDATE modules SET records=? WHERE name='result'",
                        (json.dumps(rows, ensure_ascii=False),),
                    )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    @contextmanager
    def edit_state(self, name):
        """事务化读取/写回命名状态块（归档元数据等），与模块事务共用连接隔离。"""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read_state_from(db, name)
            if current is None:
                current = {}
            token = self.active_state.set((db, name, current))
            try:
                yield current
                db.execute(
                    "INSERT INTO state VALUES (?,?) ON CONFLICT(name) DO UPDATE SET data=excluded.data",
                    (name, json.dumps(current, ensure_ascii=False)),
                )
            finally:
                self.active_state.reset(token)

    @staticmethod
    def read_state_from(db, name):
        row = db.execute("SELECT data FROM state WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def read_state(self, name):
        active = self.active_state.get()
        if active:
            db, current, data = active
            return data if name == current else self.read_state_from(db, name)
        with closing(self.connect()) as db:
            return self.read_state_from(db, name)

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
