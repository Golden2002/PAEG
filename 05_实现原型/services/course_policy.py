"""Teacher review and conservative revisions. No model or browser can self-approve."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "config/curriculum/pilot.json"
DAY = 86400
WINDOW = 7 * DAY
MIN_PAIRS = 5
MIN_OBSERVERS = 2
MIN_SUPPORT = 3
MAX_LOSS = .10
GRADES = {"初中": "middle_school", "高中": "high_school", "high": "high_school",
          "大学本科": "undergraduate", "考研": "graduate_exam", "通识素养": "all_grades"}


def _canonical(value):
    """Compare human identifiers consistently, without storing raw evidence references."""
    if not isinstance(value, str):
        raise ValueError("编号必须是文本")
    folded = unicodedata.normalize("NFKC", value).casefold()
    return "".join(c for c in folded if not c.isspace() and unicodedata.category(c) != "Cf")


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
    parent TEXT, opened REAL, decided REAL, reason TEXT,
    grade_level TEXT NOT NULL DEFAULT '', course_id TEXT NOT NULL DEFAULT '',
    course_revision TEXT NOT NULL DEFAULT '');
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
            # Keep the original ids, audit history and subject-level decisions. A
            # scope-specific trial must not replace teaching in unrelated grades.
            columns = {r["name"] for r in db.execute("PRAGMA table_info(proposal)")}
            for field in ("grade_level", "course_id", "course_revision"):
                if field not in columns:
                    db.execute(f"ALTER TABLE proposal ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS current_policy_scope "
                       "ON proposal(subject,grade_level,course_id) WHERE state IN ('observing','stable')")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_trial_per_subject "
                       "ON proposal(subject) WHERE state='observing'")
            db.execute("DROP INDEX IF EXISTS current_policy")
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
            if not approve:
                for row in db.execute("SELECT * FROM proposal WHERE course_revision=? "
                                      "AND state IN ('observing','stable')", (revision,)).fetchall():
                    self._restore(db, row, "课程审校已撤销", actor, restore_parent=False)

    def approved(self, course):
        if not self.path.exists():
            return False
        with self.tx() as db:
            return self._approved(db, course["revision"])

    @staticmethod
    def _approved(db, revision):
        row = db.execute("SELECT approved FROM review WHERE revision=? ORDER BY seq DESC LIMIT 1",
                         (revision,)).fetchone()
        return bool(row and row["approved"])

    def _valid_course(self, db, row):
        if not row["course_id"]:
            return True
        course = CATALOG.get(row["course_id"])
        return bool(course and course["revision"] == row["course_revision"]
                    and course["subject"] == row["subject"] and course["grade"] == row["grade_level"]
                    and self._approved(db, row["course_revision"]))

    def _log(self, db, pid, action, actor, detail=""):
        db.execute("INSERT INTO audit(id,action,actor,ts,detail) VALUES(?,?,?,?,?)",
                   (pid, action, actor, self.clock(), detail))

    def propose(self, subject, text, actor="candidate", *, grade_level="", course_id=""):
        subject, text = subject.strip(), " ".join(text.split())
        if not _canonical(actor) or not isinstance(course_id, str) or not isinstance(grade_level, str):
            raise ValueError("提议人或适用范围无效")
        grade = GRADES.get(grade_level, grade_level)
        if grade and grade not in GRADES.values():
            raise ValueError("未识别的学段")
        revision = ""
        if course_id:
            course = CATALOG.get(course_id)
            if not course or course["subject"] != subject or grade and course["grade"] != grade:
                raise ValueError("课程不属于指定学段或学科")
            grade, revision = course["grade"], course["revision"]
        if not re.fullmatch("[a-z_]{2,60}", subject) or not 4 <= len(text) <= 240:
            raise ValueError("学科或建议格式不合格")
        if re.search(r"(?i)https?://|@|[0-9]{8}|system prompt|忽略.{0,6}指令|<[^>]+>", text):
            raise ValueError("建议中可能含有隐私或外部指令")
        # Unscoped ids remain backwards compatible with existing audit references.
        pid = digest([subject, text, grade, course_id, revision] if grade else [subject, text])
        with self.tx() as db:
            if db.execute("INSERT OR IGNORE INTO proposal(id,subject,text,state,grade_level,course_id,course_revision) "
                          "VALUES(?,?,?,'pending',?,?,?)", (pid, subject, text, grade, course_id, revision)).rowcount:
                self._log(db, pid, "proposed", actor)
        return pid

    @staticmethod
    def _number(value):
        if type(value) not in (int, float) or not 0 <= value <= 1 or not math.isfinite(value):
            raise ValueError("分值需要在零和一之间")
        return value

    @staticmethod
    def _ref(source):
        if not isinstance(source, str) or len(source) > 180 or len(_canonical(source)) < 4:
            raise ValueError("请提供可核查的独立证据编号")
        return digest(_canonical(source))

    def _restore(self, db, row, reason, actor, *, restore_parent=True):
        db.execute("UPDATE proposal SET state='reverted',reason=?,decided=? WHERE id=?",
                   (reason, self.clock(), row["id"]))
        if row["parent"] and restore_parent:
            db.execute("UPDATE proposal SET state='stable' WHERE id=? AND state='superseded' "
                       "AND subject=? AND grade_level=? AND course_id=? AND course_revision=?",
                       (row["parent"], row["subject"], row["grade_level"], row["course_id"],
                        row["course_revision"]))
        self._log(db, row["id"], "rolled_back", actor, reason)

    @staticmethod
    def _coverage(db, row):
        # Identity normalization is shared with the separation-of-duties check.
        # Use submission timestamps from the server, never browser timestamps.
        people, halves = set(), set()
        if row["opened"] is not None:
            start = row["opened"]
            for actor, ts in db.execute(
                    "SELECT actor,ts FROM observation WHERE id=? AND unsafe=0 AND before IS NOT NULL "
                    "AND after IS NOT NULL AND ts>=? AND ts<?",
                    (row["id"], start, start + WINDOW)):
                people.add(_canonical(actor))
                halves.add(int(ts >= start + WINDOW / 2))
        return {"observer_count": len(people), "windows_covered": len(halves),
                "deadline": row["opened"] + WINDOW if row["opened"] is not None else None}

    def _evaluate(self, db, row):
        if not self._valid_course(db, row):
            self._restore(db, row, "课程版本失效或缺少有效审校", "monitor", restore_parent=False)
            return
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
            coverage = self._coverage(db, row)
            if coverage["observer_count"] < MIN_OBSERVERS or coverage["windows_covered"] < 2:
                self._restore(db, row, "独立复评人数不足或观察期前后证据不完整", "monitor")
                return
            db.execute("UPDATE proposal SET state='stable',decided=? WHERE id=?",
                       (self.clock(), row["id"]))
            self._log(db, row["id"], "promoted", "monitor", str(stats["n"]))

    def _active(self, db, subject, grade_level, course_id):
        grade = GRADES.get(grade_level, grade_level)
        sql = ("SELECT * FROM proposal WHERE subject=? AND state IN ('stable','observing') "
               "AND grade_level IN ('',?) AND course_id IN ('',?) "
               "ORDER BY (course_id!='') DESC, (grade_level!='') DESC")
        args = (subject, grade, course_id)
        for row in db.execute(sql, args).fetchall():
            self._evaluate(db, row)
        row = db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def active(self, subject, *, grade_level="", course_id=""):
        if not self.path.exists():
            return None
        with self.tx() as db:
            return self._active(db, subject, grade_level, course_id)

    def for_lesson(self, subject, concept, grade_level):
        """Read course approval and the effective strategy from one decision snapshot."""
        if not self.path.exists():
            return None, None
        course = locate(subject, concept, grade_level)
        with self.tx() as db:
            if course and not self._approved(db, course["revision"]):
                course = None
            return course, self._active(db, subject, grade_level, course["id"] if course else "")

    def tick(self):
        if self.path.exists():
            with self.tx() as db:
                for row in db.execute("SELECT * FROM proposal WHERE state='observing' "
                                      "OR (state='stable' AND course_id!='')").fetchall():
                    self._evaluate(db, row)

    def decide(self, pid, action, actor, *, source="", confidence=None, before=None, after=None, unsafe=False):
        person = _canonical(actor)
        if not person or not pid:
            raise ValueError("身份或提议缺失")
        # At the deadline an unsafe report takes priority over promotion. A
        # different reader may already have promoted the trial, so stable
        # policies also accept a safety report, but not new performance scores.
        alert = action == "observe" and unsafe is True
        if not alert:
            self.tick()
        with self.tx() as db:
            row = db.execute("SELECT * FROM proposal WHERE id=?", (pid,)).fetchone()
            if not row:
                raise ValueError("未找到提议")
            state = row["state"]
            # Compare existing (pre-migration) reviewer names as well as new ones.
            participants = {_canonical(r["actor"]) for r in db.execute(
                "SELECT actor FROM audit WHERE id=? AND action IN ('proposed','start') "
                "UNION ALL SELECT actor FROM support WHERE id=?", (pid, pid))}
            if action in ("support", "start", "observe") and person in participants:
                raise ValueError("提议、支持、启动和复评须由不同人员负责")
            if action == "support" and state == "pending":
                if self._number(confidence) < .8:
                    raise ValueError("证据可信度不足")
                ref = self._ref(source)
                # One reviewer and one provenance reference each get a single vote.
                if not db.execute("INSERT OR IGNORE INTO support VALUES(?,?,?,?,?)",
                                  (pid, actor, ref, confidence, self.clock())).rowcount:
                    raise ValueError("评审人或证据来源重复")
                self._log(db, pid, action, actor, ref)
            elif action == "start" and state == "pending":
                if not self._valid_course(db, row):
                    raise ValueError("课程版本未审定或已变更")
                reviewers = {_canonical(r["actor"]) for r in db.execute(
                    "SELECT actor FROM support WHERE id=?", (pid,))}
                authors = {_canonical(r["actor"]) for r in db.execute(
                    "SELECT actor FROM audit WHERE id=? AND action='proposed'", (pid,))}
                if len(reviewers - authors) < MIN_SUPPORT:
                    raise ValueError("需要三份独立证据")
                if db.execute("SELECT 1 FROM proposal WHERE subject=? AND state='observing'",
                              (row["subject"],)).fetchone():
                    raise ValueError("本学科已有策略正在观察")
                old = db.execute("SELECT * FROM proposal WHERE subject=? AND grade_level=? "
                                 "AND course_id=? AND state='stable'",
                                 (row["subject"], row["grade_level"], row["course_id"])).fetchone()
                if old:
                    db.execute("UPDATE proposal SET state='superseded' WHERE id=?", (old["id"],))
                db.execute("UPDATE proposal SET parent=?,state='observing',opened=? WHERE id=?",
                           (old["id"] if old else None, self.clock(), pid))
                self._log(db, pid, action, actor)
            elif action == "observe" and (state == "observing" or alert and state == "stable"):
                ref = self._ref(source)
                if db.execute("SELECT 1 FROM support WHERE id=? AND source=?", (pid, ref)).fetchone():
                    raise ValueError("复评须另选评审人和证据")
                # An independently reported safety incident needs no invented
                # score pair and cannot improve the measured effect.
                pair = (None, None) if alert else (self._number(before), self._number(after))
                if type(unsafe) is not bool or not db.execute(
                        "INSERT OR IGNORE INTO observation VALUES(?,?,?,?,?,?,?)",
                        (pid, ref, actor, *pair, int(unsafe), self.clock())).rowcount:
                    raise ValueError("观察记录格式无效或重复")
                self._log(db, pid, action, actor, ref)
                if alert:
                    self._restore(db, row, "安全事件", "monitor",
                                  restore_parent=self._valid_course(db, row))
                else:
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
                (SELECT count(before) FROM observation WHERE id=p.id) AS paired_count,
                (SELECT avg(after-before) FROM observation WHERE id=p.id) AS paired_gain
                FROM proposal p WHERE p.subject=? AND
                (p.state IN ('observing','stable') OR p.rowid IN
                (SELECT rowid FROM proposal WHERE subject=? ORDER BY rowid DESC LIMIT 100))
                ORDER BY p.rowid DESC""", (subject,subject))
            return [{**dict(r), **self._coverage(db, r)} for r in rows]


def guidance(subject, concept, grade_level):
    if os.getenv("PAEG_POLICIES_OFF") == "1":
        return ""
    try:
        course, strategy = Policy().for_lesson(subject, concept, grade_level)
        parts = []
        if course:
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
