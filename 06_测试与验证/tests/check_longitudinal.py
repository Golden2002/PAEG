"""Real-clock, synthetic, operator-only follow-ups. Never imported by the gateway.

Day 0 requires the independently sealed bank. Later visits need only the
operator environment. An interrupted visit locks that subject for inspection:
never retry a partially seen exam as a blind sample.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.request
import uuid

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from acceptance_budget import _budgeted
from check_learning_scenarios import Classroom, NoRedirect, decode, require

SUBJECTS = ("math", "physics", "french")
DIGEST = "b17db005a7607d852dfef0599a587e61ffe3f99f29c05d6778044282963946e0"
SMOKE = "ac637cf695f0102bd3a06aae76d8ba4a027173609085cfe71a80cac4fd2b58c4"
RUBRIC = "16b9560bfedc335a560e11d99b1000436099ff2623be33f61db23e6df80378d5"
FIELDS = ("status build model subject_detected topic_route profile_used memory_saved memory_source "
          "cognition strategy_review alignment effect_saved effect_feedback memory_count memory_used teaching_decision "
          "scaffold learning_intent current_preference educator rejection inference_calls warnings").split()


def verified(name, digest):
    raw = Path(name).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "封存材料校验失败")
    return raw.decode("utf-8")


def cipher(key, subject):
    require(len(key) >= 24 and subject in SUBJECTS, "操作凭据或科目有误")
    material = HKDF(algorithm=hashes.SHA256(), length=32, salt=bytes.fromhex(DIGEST),
                    info=b"paeg/qa49/escrow/v1/"+subject.encode()).derive(key.encode())
    return Fernet(base64.urlsafe_b64encode(material))


def reserve(query, subject, day, seed=None):
    require(subject in SUBJECTS and day in (0, 1, 7), "未知批次")
    if day == 0:
        query("""CREATE TABLE IF NOT EXISTS qa_longitudinal_49(
          subject TEXT PRIMARY KEY, phase INTEGER NOT NULL, payload TEXT NOT NULL,
          started INTEGER NOT NULL DEFAULT 0, last INTEGER NOT NULL DEFAULT 0)""", [])
        rows = query("""INSERT INTO qa_longitudinal_49(subject,phase,payload)
          VALUES(?,-1,?) ON CONFLICT DO NOTHING RETURNING payload,0 AS elapsed""", [subject, seed])
    else:
        rows = query("""UPDATE qa_longitudinal_49 SET phase=?
          WHERE subject=? AND phase=? AND started>0 AND unixepoch()-started>=?
          AND (? IS NULL OR payload=?)
          AND unixepoch()-last>=86400 RETURNING payload,unixepoch()-started AS elapsed,unixepoch()-last AS since_last""",
                     [-day-1, subject, 0 if day == 1 else 1, day*86400,seed,seed])
    require(len(rows) == 1, "尚未达到真实间隔、已执行或有未完成的场次，禁止重放")
    return rows[0]


def finish(query, subject, day, payload):
    rows = query("""UPDATE qa_longitudinal_49 SET phase=?,payload=?,last=unixepoch(),
          started=CASE WHEN started=0 THEN unixepoch() ELSE started END
          WHERE subject=? AND phase=? RETURNING last""", [day,payload,subject,-day-1])
    require(len(rows) == 1, "阶段提交失败，请单独核查")
    return rows[0]["last"]


def report(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def visit(room, profile, questions, issue, label, records, save):
    tokens = [str(uuid.uuid4()) for _ in questions]
    issue(room.uid, tokens)
    epoch = room.call("POST", "history", dict(learner_id=room.uid, action="list"))["epoch"]
    base = ""
    for i, (question, token) in enumerate(zip(questions, tokens), 1):
        data = dict(learner_id=room.uid, lesson=room.lesson, subject="general", grade_level="high_school",
                    mode="teach", concept=question, interactive=False, subtopic="", attempt_token=token,
                    history=dict(base=base, epoch=epoch))
        room.http.addheaders.append(("X-PAEG-Quota", "acceptance"))
        try:
            raw = room.call("POST", "teach/stream", data)
        finally:
            room.http.addheaders.pop()
        done = [json.loads(b.partition("\ndata: ")[2]) for b in raw.replace("\r\n", "\n").split("\n\n")
                if b.startswith("event: done\n")]
        require(len(done) == 1, "缺少唯一回执")
        result = done[0]
        answer = "" if result.get("rejection") else decode(raw)[0]
        base = (result.get("history") or {}).get("version", "")
        record = dict(group=label, turn=i, profile=profile, question=question, answer=answer,
                      receipt={k:result[k] for k in FIELDS if k in result},
                      history_saved=bool(base), notes=[n["note"] for n in room.call("GET", "study")["notes"]])
        records.append(record)
        report(record)
        save()
        require(base, "未确认历史保存，本学科暂停")


def enroll(room, profile):
    room.uid = room.call("POST", "register", room.account)["user_id"]
    room.path = "profile/" + room.uid
    room.call("PUT", room.path, dict(grade_level="high_school", self_description=profile))
    require(room.call("PUT", "study", {"enabled":True})["enabled"], "摘要未启用")


def run(query, key, subject, day, folder=Path(".")):
    smoke = day == -1
    box = cipher(key, subject)
    room = Classroom()

    def seal():
        return box.encrypt(json.dumps(state, ensure_ascii=False).encode()).decode()

    if day <= 0:
        bank = verified(folder/("smoke49.json" if smoke else "longitudinal49.json"), SMOKE if smoke else DIGEST)
        state = dict(spec=json.loads(bank)[subject], account=room.account, records=[])
        if not smoke:
            state["rubric"] = verified(folder/"rubric49.md", RUBRIC)

    else:
        snapshots = query("SELECT payload FROM qa_longitudinal_49 WHERE subject=? AND phase=?",
                          [subject, 0 if day == 1 else 1])
        require(len(snapshots) == 1, "前一场尚未完成或本场已认领")
        snapshot = snapshots[0]["payload"]
        state = json.loads(box.decrypt(snapshot.encode()))
        require(re.fullmatch(r"u[a-f0-9]{32}", state["uid"]) and
                re.fullmatch(r"qa[a-f0-9]{24}", state["account"]["identifier"]), "仅限合成账号")
        room.uid = state["uid"]
        room.account = state["account"]
        room.path = "profile/" + room.uid

    spec = state["spec"]
    questions = spec["days"][{ -1:0, 0:0, 1:1, 7:2 }[day]]
    require(len(questions)==2, "题组结构错误")

    def save():
        if not smoke:
            rows = query("UPDATE qa_longitudinal_49 SET payload=? WHERE subject=? AND phase=? RETURNING phase",
                         [seal(), subject, -day-1])
            require(len(rows)==1, "无法确认本轮存档")

    def exercise(issue):
        # Health, decryption and structural checks happen before the claim.
        if not smoke:
            row = reserve(query, subject, day, snapshot if day else seal())
            if day:
                report(dict(subject=subject, day=day, elapsed_seconds=row["elapsed"],
                            since_last=row["since_last"], previous=state["records"]))
        try:
            if day <= 0:
                enroll(room, spec["profile"])
                state["uid"] = room.uid
                save()
            else:
                room.login()
                notes = [n["note"] for n in room.call("GET", "study")["notes"]]
                prior = [v for v in state["records"] if v["group"].startswith("D")][-1]
                # A missing note is a result. Do not repair it or feed it back.
                restored = bool(notes) and notes == prior["notes"]
                state.setdefault("restoration", {})[str(day)] = restored
                report(dict(restored=restored, count=len(notes)))
            visit(room, spec["profile"], questions, issue, "smoke" if smoke else f"D{day}", state["records"], save)
            if day > 0:
                control = Classroom()
                try:
                    enroll(control, spec["profile"])
                    visit(control, spec["profile"], questions[:1], issue, f"control{day}", state["records"], save)
                finally:
                    if hasattr(control, "uid"):
                        control.cleanup()
            if day == 7:
                room.cleanup()
            elif not smoke:
                room.logout()
        finally:
            if smoke and hasattr(room, "uid"):
                room.cleanup()

    _budgeted(query, (2,1) if day>0 else (2,), exercise)
    if not smoke:
        # Completion tombstone prevents re-enrolment. No verifier or question bank after D7.
        if day == 7:
            report(dict(rubric=state["rubric"]))
        finished = finish(query, subject, day, "" if day == 7 else seal())
        report(dict(subject=subject, day=day, completed_epoch=finished,
                    restoration=state.get("restoration", {})))


def operator(token, account):
    require(re.fullmatch("[0-9a-f]{32}", account), "账号配置有误")
    base = "https://api.cloudflare.com/client/v4/accounts/"+account+"/d1/database"
    def call(url, data=None):
        req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                 headers={"Authorization":"Bearer "+token, "Content-Type":"application/json","User-Agent":"PAEG-QA"})
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as response:
            res = json.load(response)
        require(res["success"], "D1 调用失败")
        return res["result"]
    db, = [x["uuid"] for x in call(base) if x["name"]=="paeg-learner-trial"]
    require(re.fullmatch("[a-f0-9-]{36}",db), "数据库标识有误")
    def query(sql, params):
        result, = call(base+"/"+db+"/query", dict(sql=sql, params=params))
        require(result["success"], "D1 语句未执行")
        return result["results"]
    return query


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("subject",choices=SUBJECTS)
    parser.add_argument("day",type=int,choices=(-1,0,1,7))
    args = parser.parse_args()
    secret = os.environ["CLOUDFLARE_API_TOKEN"].strip()
    run(operator(secret, os.environ["CLOUDFLARE_ACCOUNT_ID"].strip()), secret, args.subject, args.day)
