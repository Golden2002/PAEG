"""Teacher review and conservative revisions. No model or browser can self-approve."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "config/curriculum/pilot.json"
DAY = 86400
WINDOW = 7 * DAY
MIN_PAIRS = 5
MIN_SUPPORT = 3
MAX_LOSS = .10


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def read_catalog(path=SOURCE):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != 1 or doc.get("status") != "pending_review":
        raise ValueError("课程文件缺少待审标识")
    result, keys = {}, set()
    for row in doc["courses"]:
        if not all(isinstance(row.get(k), str) and row[k].strip() for k in (
                "id", "subject", "title", "grade", "goal", "ask", "example", "explain",
                "scaffold", "transfer", "misconception", "source")):
            raise ValueError("课程材料不完整")
        if row["grade"] != "high_school" or row["id"] in result or not row["source"].startswith("https://openstax.org/books/"):
            raise ValueError("课程重复或来源不在核对目录内")
        if not row["requires"] or not row["aliases"] or not all(
                isinstance(x, str) and x.strip() for x in row["requires"] + row["aliases"]):
            raise ValueError("缺少先修知识或主题名")
        if [q["stage"] for q in row["items"]] != ["diagnosis", "application", "retest"]:
            raise ValueError("缺少诊断、应用或复测题")
        stems = set()
        for q in row["items"]:
            if (len(q["options"]) != 4 or len({s.strip() for s in q["options"]}) != 4
                    or not all(s.strip() for s in q["options"]) or type(q["answer"]) is not int
                    or not 0 <= q["answer"] < 4 or not q["why"].strip() or not q["stem"].strip()
                    or q["stem"] in stems or q["id"] in keys):
                raise ValueError("题目或评分规则不合格")
            keys.add(q["id"])
            stems.add(q["stem"])
        result[row["id"]] = {**row, "revision": digest(row)}
    return result


CATALOG = read_catalog()


def locate(subject, concept, grade):
    if grade not in ("high_school", "high", "高中"):
        return None
    text = str(concept).casefold().replace(" ", "")
    candidates = [c for c in CATALOG.values() if subject in ("", "general", c["subject"])
                  and any(alias.casefold() in text for alias in c["aliases"])]
    # A comparison between topics needs a new plan. Do not silently choose one.
    return candidates[0] if len(candidates) == 1 else None


def database():
    return Path(os.getenv("PAEG_POLICY_DB") or ROOT / "data" / "course_policy.sqlite3")


SCHEMA = """
CREATE TABLE IF NOT EXISTS review(
    seq INTEGER PRIMARY KEY, revision TEXT, actor TEXT, approved INTEGER, note TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS approval_idx ON review(revision,seq);
CREATE TABLE IF NOT EXISTS proposal(
    id TEXT PRIMARY KEY, subject TEXT NOT NULL, text TEXT NOT NULL, state TEXT NOT NULL,
    parent TEXT, opened REAL, decided REAL, reason TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS current_policy ON proposal(subject)
    WHERE state IN ('observing','stable');
CREATE TABLE IF NOT EXISTS support(
    id TEXT, actor TEXT, source TEXT, confidence REAL, ts REAL,
    UNIQUE(id,actor), UNIQUE(id,source));
CREATE TABLE IF NOT EXISTS observation(
    id TEXT, source TEXT, actor TEXT, before REAL, after REAL, unsafe INTEGER, ts REAL,
    PRIMARY KEY(id,source));
CREATE TABLE IF NOT EXISTS audit(
    seq INTEGER PRIMARY KEY, id TEXT, action TEXT, actor TEXT, ts REAL, detail TEXT);
"""


class Policy:
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path or database())
        self.clock = clock

    @contextmanager
    def tx(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(self.path, timeout=3, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def review(self, course_id, revision, actor, approve, note):
        course = CATALOG[course_id]
        if (revision != course["revision"] or not actor.strip() or type(approve) is not bool
                or not isinstance(note, str) or not 4 <= len(note.strip()) <= 800):
            raise ValueError("版本已变更，或缺少审校意见")
        with self.tx() as db:
            db.execute("INSERT INTO review(revision,actor,approved,note,ts) VALUES(?,?,?,?,?)",
                       (revision, actor, int(approve), note.strip(), self.clock()))

    def approved(self, course):
        if not self.path.exists():
            return False
        with self.tx() as db:
            row = db.execute("SELECT approved FROM review WHERE revision=? ORDER BY seq DESC LIMIT 1",
                             (course["revision"],)).fetchone()
            return bool(row and row["approved"])

    def _log(self, db, pid, action, actor, detail=""):
        db.execute("INSERT INTO audit(id,action,actor,ts,detail) VALUES(?,?,?,?,?)",
                   (pid, action, actor, self.clock(), detail))

    def propose(self, subject, text, actor="candidate"):
        subject, text = subject.strip(), " ".join(text.split())
        if not re.fullmatch("[a-z_]{2,60}", subject) or not 4 <= len(text) <= 240:
            raise ValueError("学科或建议格式不合格")
        if re.search(r"(?i)https?://|@|[0-9]{8}|system prompt|忽略.{0,6}指令|<[^>]+>", text):
            raise ValueError("建议中可能含有隐私或外部指令")
        pid = digest([subject, text])
        with self.tx() as db:
            if db.execute("INSERT OR IGNORE INTO proposal(id,subject,text,state) VALUES(?,?,?,'pending')",
                          (pid, subject, text)).rowcount:
                self._log(db, pid, "proposed", actor)
        return pid

    @staticmethod
    def _number(value):
        if type(value) not in (int, float) or not 0 <= value <= 1 or not math.isfinite(value):
            raise ValueError("分值需要在零和一之间")
        return value

    @staticmethod
    def _ref(source):
        if not isinstance(source, str) or len(source.strip()) < 4 or len(source) > 180:
            raise ValueError("请提供可核查的独立证据编号")
        return digest("".join(source.casefold().split()))

    def _restore(self, db, row, reason, actor):
        db.execute("UPDATE proposal SET state='reverted',reason=?,decided=? WHERE id=?",
                   (reason, self.clock(), row["id"]))
        if row["parent"]:
            db.execute("UPDATE proposal SET state='stable' WHERE id=? AND state='superseded'",
                       (row["parent"],))
        self._log(db, row["id"], "rolled_back", actor, reason)

    def _evaluate(self, db, row):
        if row["state"] != "observing":
            return
        stats = db.execute("SELECT count(*) n,avg(after-before) gain,max(unsafe) unsafe "
                           "FROM observation WHERE id=?", (row["id"],)).fetchone()
        ended = self.clock() >= row["opened"] + WINDOW
        if stats["unsafe"]:
            self._restore(db, row, "安全事件", "monitor")
        elif stats["n"] >= MIN_PAIRS and stats["gain"] < -MAX_LOSS - 1e-9:
            self._restore(db, row, "配对评分下降超过十个百分点", "monitor")
        elif ended and (stats["n"] < MIN_PAIRS or stats["gain"] < 0):
            self._restore(db, row, "观察期结束，证据不足或平均效果下滑", "monitor")
        elif ended:
            db.execute("UPDATE proposal SET state='stable',decided=? WHERE id=?",
                       (self.clock(), row["id"]))
            self._log(db, row["id"], "promoted", "monitor", str(stats["n"]))

    def active(self, subject):
        if not self.path.exists():
            return None
        with self.tx() as db:
            sql = "SELECT * FROM proposal WHERE subject=? AND state IN ('stable','observing')"
            row = db.execute(sql, (subject,)).fetchone()
            if row:
                self._evaluate(db, row)
                row = db.execute(sql, (subject,)).fetchone()
            return dict(row) if row else None

    def tick(self):
        if self.path.exists():
            with self.tx() as db:
                for row in db.execute("SELECT * FROM proposal WHERE state='observing'").fetchall():
                    self._evaluate(db, row)

    def decide(self, pid, action, actor, *, source="", confidence=None, before=None, after=None, unsafe=False):
        if not actor.strip() or not pid:
            raise ValueError("身份或提议缺失")
        self.tick()
        with self.tx() as db:
            row = db.execute("SELECT * FROM proposal WHERE id=?", (pid,)).fetchone()
            if not row:
                raise ValueError("未找到提议")
            state = row["state"]
            if action == "support" and state == "pending":
                if self._number(confidence) < .8:
                    raise ValueError("证据可信度不足")
                if db.execute("SELECT 1 FROM audit WHERE id=? AND action='proposed' AND actor=?",
                              (pid, actor)).fetchone():
                    raise ValueError("提议人不可支持本人的提议")
                ref = self._ref(source)
                # One reviewer and one provenance reference each get a single vote.
                if not db.execute("INSERT OR IGNORE INTO support VALUES(?,?,?,?,?)",
                                  (pid, actor, ref, confidence, self.clock())).rowcount:
                    raise ValueError("评审人或证据来源重复")
                self._log(db, pid, action, actor, ref)
            elif action == "start" and state == "pending":
                n = db.execute("SELECT count(*) FROM support WHERE id=?", (pid,)).fetchone()[0]
                if n < MIN_SUPPORT:
                    raise ValueError("需要三份独立证据")
                old = db.execute("SELECT * FROM proposal WHERE subject=? AND state IN ('stable','observing')",
                                 (row["subject"],)).fetchone()
                if old and old["state"] != "stable":
                    raise ValueError("本学科已有策略正在观察")
                if old:
                    db.execute("UPDATE proposal SET state='superseded' WHERE id=?", (old["id"],))
                db.execute("UPDATE proposal SET parent=?,state='observing',opened=? WHERE id=?",
                           (old["id"] if old else None, self.clock(), pid))
                self._log(db, pid, action, actor)
            elif action == "observe" and state == "observing":
                ref = self._ref(source)
                if db.execute("SELECT 1 FROM support WHERE id=? AND (source=? OR actor=?)",
                              (pid, ref, actor)).fetchone() or db.execute(
                        "SELECT 1 FROM audit WHERE id=? AND action='proposed' AND actor=?",
                        (pid, actor)).fetchone():
                    raise ValueError("复评须另选评审人和证据")
                if type(unsafe) is not bool or not db.execute(
                        "INSERT OR IGNORE INTO observation VALUES(?,?,?,?,?,?,?)",
                        (pid, ref, actor, self._number(before), self._number(after), int(unsafe),
                         self.clock())).rowcount:
                    raise ValueError("观察记录格式无效或重复")
                self._log(db, pid, action, actor, ref)
                self._evaluate(db, row)
            elif action == "rollback" and state in ("stable", "observing"):
                self._restore(db, row, "人工撤回", actor)
            elif action == "reject" and state == "pending":
                db.execute("UPDATE proposal SET state='rejected',decided=? WHERE id=?", (self.clock(), pid))
                self._log(db, pid, action, actor)
            else:
                raise ValueError("状态不允许本次操作")

    def belongs_to(self, pid, subject):
        if not isinstance(pid, str) or not re.fullmatch("[0-9a-f]{64}", pid):
            return False
        with self.tx() as db:
            return db.execute("SELECT 1 FROM proposal WHERE id=? AND subject=?", (pid,subject)).fetchone() is not None

    def records(self, subject):
        self.tick()
        with self.tx() as db:
            rows = db.execute("""SELECT p.*,
                (SELECT count(*) FROM support WHERE id=p.id) AS support_count,
                (SELECT count(*) FROM observation WHERE id=p.id) AS paired_count,
                (SELECT avg(after-before) FROM observation WHERE id=p.id) AS paired_gain
                FROM proposal p WHERE p.subject=? AND
                (p.state IN ('observing','stable') OR p.rowid IN
                (SELECT rowid FROM proposal WHERE subject=? ORDER BY rowid DESC LIMIT 100))
                ORDER BY p.rowid DESC""", (subject,subject))
            return [dict(r) for r in rows]


def guidance(subject, concept, grade_level):
    if os.getenv("PAEG_POLICIES_OFF") == "1":
        return ""
    try:
        policy = Policy()
        course = locate(subject, concept, grade_level)
        approved = course and policy.approved(course)
        strategy = policy.active(subject)
        parts = []
        if approved:
            parts.append(f"已审目标：{course['goal']} 先修概念：{'、'.join(course['requires'])}。"
                         f"可先问：{course['ask']} 常见误解：{course['misconception']} "
                         f"若学生仍有疑问：{course['scaffold']} 独立迁移：{course['transfer']}")
        if strategy:
            parts.append("本学科经评审的讲解建议，仅在适合学生时采用，不改变事实、安全或权限要求。"
                         + strategy["text"])
        return "\n".join(parts)
    except (sqlite3.Error, OSError, ValueError):
        # Without a verifiable decision, the base pedagogy is the only safe fallback.
        return ""
