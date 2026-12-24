"""Persistent bot bindings, match history and group controls."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from uuid import uuid4


class QueryStore:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS binding (
                actor TEXT PRIMARY KEY, uid TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS member (
                channel TEXT, actor TEXT, activity INTEGER NOT NULL,
                PRIMARY KEY (channel, actor)
            );
            CREATE TABLE IF NOT EXISTS linked (
                actor TEXT PRIMARY KEY, uid TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS match_record (
                uid TEXT, replay TEXT, played_at INTEGER NOT NULL, record TEXT NOT NULL,
                PRIMARY KEY (uid, replay)
            );
            CREATE INDEX IF NOT EXISTS match_record_time
                ON match_record(uid, played_at DESC);
            CREATE TABLE IF NOT EXISTS subscription (
                scope TEXT, uid TEXT, PRIMARY KEY (scope, uid)
            );
            CREATE TABLE IF NOT EXISTS disabled (
                channel TEXT, command TEXT, PRIMARY KEY (channel, command)
            );
            CREATE TABLE IF NOT EXISTS role_count (
                actor TEXT, uid TEXT, role TEXT, name TEXT NOT NULL, games INTEGER NOT NULL,
                PRIMARY KEY (actor, role)
            );
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('bot', ?)", ("bot:" + uuid4().hex,))
            self.bot_id = db.execute("SELECT value FROM settings WHERE key='bot'").fetchone()[0]

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            yield connection

    def bind(self, actor, uid, channel=""):
        with self.db() as db:
            db.execute("INSERT INTO binding VALUES (?, ?) ON CONFLICT(actor) DO UPDATE SET uid=excluded.uid",
                       (actor, uid))
            self._touch(db, actor, channel)

    @staticmethod
    def _touch(db, actor, channel):
        if channel:
            db.execute("INSERT INTO member VALUES (?, ?, ?) ON CONFLICT(channel, actor) "
                       "DO UPDATE SET activity=excluded.activity", (channel, actor, int(time.time())))

    def touch(self, actor, channel):
        if channel:
            with self.db() as db:
                self._touch(db, actor, channel)

    def uid(self, actor):
        with self.db() as db:
            row = db.execute("SELECT uid FROM binding WHERE actor=?", (actor,)).fetchone()
            return row[0] if row else None

    def unlink(self, actor):
        with self.db() as db:
            db.execute("DELETE FROM binding WHERE actor=?", (actor,))
            db.execute("DELETE FROM linked WHERE actor=?", (actor,))
            db.execute("DELETE FROM role_count WHERE actor=?", (actor,))
            db.execute("DELETE FROM member WHERE actor=?", (actor,))
            db.execute("DELETE FROM subscription WHERE scope=?", (actor,))

    def verify(self, actor, uid):
        with self.db() as db:
            db.execute("INSERT INTO linked VALUES (?, ?) ON CONFLICT(actor) DO UPDATE SET uid=excluded.uid",
                       (actor, uid))
            db.execute("DELETE FROM role_count WHERE actor=? AND uid<>?", (actor, uid))
            db.execute("INSERT INTO binding VALUES (?, ?) ON CONFLICT(actor) DO UPDATE SET uid=excluded.uid",
                       (actor, uid))

    def forget_login(self, actor):
        with self.db() as db:
            db.execute("DELETE FROM linked WHERE actor=?", (actor,))
            db.execute("DELETE FROM role_count WHERE actor=?", (actor,))

    def archive_uids(self, after="", limit=120):
        with self.db() as db:
            return [row[0] for row in db.execute(
                "SELECT DISTINCT uid FROM binding WHERE uid>? ORDER BY uid LIMIT ?", (after, limit))]

    def verified_uid(self, actor):
        with self.db() as db:
            row = db.execute("SELECT uid FROM linked WHERE actor=?", (actor,)).fetchone()
            return row[0] if row else None

    def saved_matches(self, uid, records):
        keys = [r["replay"] for r in records if r["replay"]]
        if not keys:
            return {}
        placeholders = ",".join("?" for _ in keys)
        with self.db() as db:
            rows = db.execute(f"SELECT replay, record FROM match_record WHERE uid=? AND replay IN ({placeholders})",
                              [uid, *keys])
            return {key: self._decode_record(body) for key, body in rows}

    @staticmethod
    def _decode_record(body):
        record = json.loads(body)
        if record.get("rank") == "结算码 2" and record.get("outcome_source") == "coop_rank":
            record["rank"] = "失败"
        return record

    def match_save(self, uid, records):
        rows = [(uid, r["replay"], r["time"] or int(time.time()), json.dumps(r, ensure_ascii=False))
                for r in records if r["replay"]]
        if rows:
            with self.db() as db:
                db.executemany("INSERT INTO match_record VALUES (?, ?, ?, ?) "
                               "ON CONFLICT(uid, replay) DO UPDATE SET record=excluded.record, "
                               "played_at=CASE WHEN played_at > 0 AND json_extract(excluded.record, '$.time') "
                               "= 0 THEN played_at ELSE excluded.played_at END", rows)

    def history(self, uid, page, limit=10):
        with self.db() as db:
            total = db.execute("SELECT COUNT(*) FROM match_record WHERE uid=?", (uid,)).fetchone()[0]
            rows = db.execute("SELECT record FROM match_record WHERE uid=? "
                              "ORDER BY played_at DESC, replay DESC LIMIT ? OFFSET ?",
                              (uid, limit, (page - 1) * limit))
            return total, [self._decode_record(row[0]) for row in rows]

    def group_records(self, channel, start, end):
        """One row per currently bound UID and replay, even for shared bindings."""
        with self.db() as db:
            rows = db.execute("""
                SELECT uid, record FROM match_record
                WHERE uid IN (SELECT b.uid FROM member m JOIN binding b ON m.actor=b.actor
                              WHERE m.channel=?)
                  AND played_at>=? AND played_at<? ORDER BY played_at DESC, replay DESC
            """, (channel, start, end))
            for uid, body in rows:
                record = self._decode_record(body)
                # played_at may be the archive insertion time when game time was absent.
                if start <= (record.get("time") or 0) < end:
                    yield uid, record

    def active_uids(self, channel, limit=120):
        with self.db() as db:
            return [uid for (uid,) in db.execute("""
                SELECT b.uid FROM member m JOIN binding b ON b.actor=m.actor
                WHERE m.channel=? AND m.activity>=? GROUP BY b.uid
                ORDER BY MAX(m.activity) DESC, b.uid LIMIT ?
            """, (channel, int(time.time()) - 7 * 86400, limit))]

    def subscriptions(self, scope, change=None):
        with self.db() as db:
            if change:
                uid, add = change
                if add:
                    present = db.execute("SELECT 1 FROM subscription WHERE scope=? AND uid=?",
                                         (scope, uid)).fetchone()
                    count = db.execute("SELECT COUNT(*) FROM subscription WHERE scope=?",
                                       (scope,)).fetchone()[0]
                    if not present and count >= 120:
                        raise ValueError("关注列表上限为 120 个 UID。")
                    db.execute("INSERT OR IGNORE INTO subscription VALUES (?, ?)", (scope, uid))
                else:
                    db.execute("DELETE FROM subscription WHERE scope=? AND uid=?", (scope, uid))
            return [uid for (uid,) in db.execute(
                "SELECT uid FROM subscription WHERE scope=? ORDER BY uid LIMIT 120", (scope,))]

    def queue_times(self, channel, values=None):
        key = "waiting:" + channel
        with self.db() as db:
            if values is not None:
                db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(values)))
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return tuple(json.loads(row[0])) if row else (90, 0)

    def is_disabled(self, channel, command):
        if not channel:
            return False
        with self.db() as db:
            return db.execute("SELECT 1 FROM disabled WHERE channel=? AND command IN (?, '*')",
                              (channel, command)).fetchone() is not None

    def set_enabled(self, channel, command, enabled):
        with self.db() as db:
            if enabled:
                db.execute("DELETE FROM disabled WHERE channel=? AND command=?", (channel, command))
            else:
                db.execute("INSERT OR IGNORE INTO disabled VALUES (?, ?)", (channel, command))

    def disabled_commands(self, channel):
        with self.db() as db:
            return [name for (name,) in db.execute(
                "SELECT command FROM disabled WHERE channel=? ORDER BY command", (channel,))]

    def save_counts(self, actor, uid, name, counts):
        with self.db() as db:
            # Another command may have removed or replaced the account while the request ran.
            if db.execute("SELECT uid FROM linked WHERE actor=?", (actor,)).fetchone() != (uid,):
                return
            db.execute("DELETE FROM role_count WHERE actor=?", (actor,))
            db.executemany("INSERT INTO role_count VALUES (?, ?, ?, ?, ?)",
                           [(actor, uid, role, name, games) for role, games in counts.items()])

    def saved_counts(self, actor, uid):
        # Check the current login in the same read; the empty role is the total.
        with self.db() as db:
            return db.execute("""
                SELECT r.name, r.role, r.games FROM role_count r
                JOIN linked l ON l.actor = r.actor AND l.uid = r.uid
                WHERE r.actor = ? AND r.uid = ? AND r.role <> ''
                ORDER BY r.games DESC, r.role
            """, (actor, uid)).fetchall()

    def favorite_role(self, actor, uid):
        with self.db() as db:
            row = db.execute("SELECT role FROM role_count WHERE actor=? AND uid=? AND role<>'' AND games>0 "
                             "ORDER BY games DESC, role LIMIT 1", (actor, uid)).fetchone()
            return row[0] if row else None

    def group_names(self, channel, uids):
        if not uids:
            return {}
        marks = ",".join("?" for _ in uids)
        with self.db() as db:
            return dict(db.execute(f"""
                SELECT r.uid, MIN(r.name) FROM role_count r
                JOIN member m ON m.actor=r.actor
                JOIN binding b ON b.actor=r.actor AND b.uid=r.uid
                WHERE m.channel=? AND r.uid IN ({marks}) AND r.name NOT IN ('', '—')
                GROUP BY r.uid
            """, [channel, *uids]))

    def member_actors(self, uids, channel, *, by_binding=False):
        """Resolve only unambiguous accounts inside the report's original scope."""
        if not uids:
            return {}
        # Profiles and weekly reports use UID bindings; rankings use verified count owners.
        source = "binding" if by_binding else "role_count"
        marks = ",".join("?" for _ in uids)
        sql = f"""
            SELECT a.uid, MIN(a.actor) FROM {source} a
            WHERE a.uid IN ({marks}) AND (? = '' OR EXISTS (
                SELECT 1 FROM member m WHERE m.channel=? AND m.actor=a.actor
            ))
            GROUP BY a.uid HAVING COUNT(DISTINCT a.actor)=1
        """
        with self.db() as db:
            return dict(db.execute(sql, [*uids, channel, channel]))

    def ranking(self, channel="", role=None):
        filters, args = ["r.role=?"], [role or ""]
        if channel:
            filters.append("EXISTS (SELECT 1 FROM member m WHERE m.actor=r.actor AND m.channel=?)")
            args.append(channel)
        with self.db() as db:
            return list(db.execute("SELECT r.uid, MIN(r.name), MAX(r.games) AS total "
                                   "FROM role_count r WHERE " + " AND ".join(filters) +
                                   " GROUP BY r.uid ORDER BY total DESC, r.uid LIMIT 20", args))

    def podiums(self, channel):
        """Take a single snapshot, scoped before deduplication and ranking."""
        sql = """
            WITH totals AS (
              SELECT role, uid, MIN(name) AS name, MAX(games) AS games
              FROM role_count r
              WHERE role <> '' AND games > 0 AND (? = '' OR EXISTS (
                SELECT 1 FROM member m WHERE m.actor = r.actor AND m.channel = ?
              )) GROUP BY role, uid
            ), ranked AS (
              SELECT *, ROW_NUMBER() OVER (PARTITION BY role ORDER BY games DESC, uid) AS pos
              FROM totals
            )
            SELECT role, uid, name, games FROM ranked WHERE pos <= 3 ORDER BY role, pos
        """
        result = {}
        with self.db() as db:
            for role, uid, name, games in db.execute(sql, (channel, channel)):
                result.setdefault(role, []).append((uid, name, games))
        return result
