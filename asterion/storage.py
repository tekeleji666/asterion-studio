"""Private workspace database. One server per workspace."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from .tasks import Issue


def now():
    return int(time.time() * 1000)


def ident():
    return uuid.uuid4().hex


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Missing(Issue):
    pass


class Conflict(Issue):
    pass


class Store:
    def __init__(self, home: Path):
        self.home = home.resolve()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.home / "studio.sqlite3"
        with closing(self.connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, info TEXT);
                CREATE TABLE IF NOT EXISTS entries(
                  id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                  doc TEXT NOT NULL, updated INTEGER NOT NULL, revision INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_kind ON entries(kind,updated DESC);
                CREATE TABLE IF NOT EXISTS skill_versions(
                    run TEXT PRIMARY KEY, note TEXT NOT NULL, revision INTEGER NOT NULL,
                    doc TEXT NOT NULL, updated INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL,
                    started INTEGER NOT NULL, updated INTEGER NOT NULL, summary TEXT NOT NULL, doc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_date ON runs(started DESC);
            """)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def connect(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    def settings(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT info FROM settings WHERE id=1").fetchone()
            return json.loads(row[0]) if row else None

    def put_settings(self, value):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (encode(value),))

    def save(self, kind, data, uid="", revision=0):
        stamp = now()
        with closing(self.connect()) as db, db:
            if uid:
                row = db.execute(
                    """UPDATE entries SET title=?,doc=?,updated=?,revision=revision+1
                               WHERE id=? AND kind=? AND revision=?""",
                    (data["title"], encode(data), stamp, uid, kind, revision),
                )
                if not row.rowcount:
                    raise Conflict("版本已变化，请重新打开或另存副本。")
            else:
                uid = ident()
                db.execute(
                    "INSERT INTO entries VALUES(?,?,?,?,?,1)",
                    (uid, kind, data["title"], encode(data), stamp),
                )
        return self.get(kind, uid)

    def get(self, kind, uid):
        with closing(self.connect()) as db:
            r = db.execute(
                "SELECT doc,revision,updated FROM entries WHERE id=? AND kind=?", (uid, kind)
            ).fetchone()
        if not r:
            raise Missing("未找到该记录。")
        return {
            "id": uid,
            "updated": r["updated"],
            "revision": r["revision"],
            "data": json.loads(r["doc"]),
        }

    def entries(self, kind):
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT id,title,updated,revision,substr(json_extract(doc,'$.text'),1,240) AS excerpt,
                         json_extract(doc,'$.format') AS format, json_extract(doc,'$.mode') AS mode,
                         json_array_length(doc,'$.files') AS files, json_array_length(doc,'$.criteria') AS criteria
                         FROM entries WHERE kind=? ORDER BY updated DESC,rowid DESC""",
                (kind,),
            ).fetchall()
        return [dict(r) for r in rows]

    def note_texts(self):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT id,title,json_extract(doc,'$.text') AS text FROM entries WHERE kind='notes' ORDER BY updated DESC,rowid DESC"
            )
            return [dict(r) for r in rows]

    def remove(self, kind, uid, revision):
        with closing(self.connect()) as db, db:
            r = db.execute(
                "DELETE FROM entries WHERE id=? AND kind=? AND revision=?", (uid, kind, revision)
            )
            if not r.rowcount:
                raise Conflict("记录已删除或被修改，请刷新重试。")
            if kind == "notes":
                db.execute("DELETE FROM skill_versions WHERE note=?", (uid,))

    def history(self, note):
        self.get("notes", note)
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT revision,doc,updated,run FROM skill_versions WHERE note=? ORDER BY revision DESC",
                (note,),
            )
            return [{**dict(row), "doc": json.loads(row["doc"])} for row in rows]

    def learned(self, title):
        # Only grow an auto-created skill whose latest version was not manually edited.
        with closing(self.connect()) as db:
            row = db.execute(
                """SELECT e.id,e.revision,e.doc FROM entries e JOIN skill_versions s
                ON s.note=e.id AND s.revision=e.revision WHERE e.kind='notes' AND e.title=?
                ORDER BY e.updated DESC LIMIT 1""",
                (title,),
            ).fetchone()
            return (
                {"id": row["id"], "revision": row["revision"], **json.loads(row["doc"])}
                if row
                else None
            )

    def keep_skill(self, run, note, base):
        stamp = now()
        doc = encode(note)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT note,revision FROM skill_versions WHERE run=?", (run,)
            ).fetchone()
            if prior:
                return {"id": prior["note"], "revision": prior["revision"]}
            if base:
                uid = base["id"]
                revision = base["revision"] + 1
                done = db.execute(
                    """UPDATE entries SET doc=?,updated=?,revision=? WHERE kind='notes'
                      AND id=? AND title=? AND revision=?""",
                    (doc, stamp, revision, uid, note["title"], base["revision"]),
                )
                if not done.rowcount:
                    raise Conflict("原经验已变更，提取结果留在运行记录中，未覆盖当前经验。")
            else:
                revision = 1
                uid = ident()
                if db.execute(
                    "SELECT 1 FROM entries WHERE kind='notes' AND title=?", (note["title"],)
                ).fetchone():
                    raise Conflict("已有同名经验，提取结果留在运行记录中，未覆盖原文。")
                db.execute(
                    "INSERT INTO entries VALUES(?,?,?,?,?,1)", (uid, "notes", note["title"], doc, stamp)
                )
            db.execute("INSERT INTO skill_versions VALUES(?,?,?,?,?)", (run, uid, revision, doc, stamp))
            return {"id": uid, "revision": revision}

    def update(self, run):
        run["updated"] = max(now(), run.get("updated", 0) + 1)
        summary = {
            k: v
            for k, v in run.items()
            if k
            not in {
                "task",
                "plan",
                "versions",
                "revisions",
                "events",
                "trace",
                "stage_data",
                "session",
                "execution_scope",
                "execution_log",
                "pending_artifacts",
                "skill_draft",
                "pending_output",
                "pending_reply",
                "pending_response",
                "handoff",
            }
        }
        summary.update(title=run["task"]["title"], rounds=len(run["versions"]))
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO runs VALUES(?,?,?,?,?,?,?)
                          ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                          updated=excluded.updated,summary=excluded.summary,doc=excluded.doc""",
                (
                    run["id"],
                    run["task"]["title"],
                    run["status"],
                    run["started"],
                    run["updated"],
                    encode(summary),
                    encode(run),
                ),
            )

    def runs(self):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT summary FROM runs ORDER BY started DESC,rowid DESC").fetchall()
        return [json.loads(r["summary"]) for r in rows]

    def run(self, uid):
        with closing(self.connect()) as db:
            r = db.execute("SELECT doc FROM runs WHERE id=?", (uid,)).fetchone()
        if not r:
            raise Missing("运行记录不存在。")
        return json.loads(r[0])

    def drop_run(self, uid):
        with closing(self.connect()) as db, db:
            res = db.execute("DELETE FROM runs WHERE id=? AND status!='running'", (uid,))
            if not res.rowcount:
                raise Conflict("记录不存在或仍在运行。")

    def recover(self):
        for summary in self.runs():
            if summary["status"] == "running":
                run = self.run(summary["id"])
                events = run.get("events")
                if events and (call := events[-1].get("request")) and call["status"] == "pending":
                    call["status"] = "interrupted"
                run.update(status="interrupted", error="上次服务中断，已保留完成的步骤。")
                self.update(run)
