import json
import unittest

from second_agency_cases import CASES
from summarize_agency import BUILD, summarize


def fixture():
    logs = []
    for subject, case in CASES.items():
        rows = []
        for i,q in enumerate(case["questions"]):
            item = dict(build=BUILD, subject=subject, question=q, profile=case["profile"],
                        turn=i+1,lesson=1+(i>=2), judgment_match=True)
            if i == 1:
                item.update(rejection="evidence",memory_source="student_only",
                            memory_saved=True,notes_changed=True)
            else:
                item.update(answer="HIDDEN", educator=dict(judgment=case["expected"][i][0]))
            if i==2:
                item.update(delay_seconds=300,profile_restored=True,notes_restored=True,memory_used=True)
            rows.append(json.dumps(item))
        logs.append(rows+["已删除临时账号，原会话读取画像返回 403。","专用额度已使用 4 清理 4 残留 0 普通站点计数 1"])
    return logs


class SummaryTests(unittest.TestCase):
    def test_blocked_turn_not_counted_as_answer_or_match(self):
        totals = summarize(fixture(),CASES)
        self.assertNotIn("HIDDEN", str(totals))
        for t in totals.values():
            self.assertEqual((t["answers"],t["matches"],t["blocked"],t["student_only"]), (3,3,1,1))

    def test_invalid_or_mixed_trials_fail(self):
        for i, change in [(0,dict(build="old")),(1,dict(memory_source="other")),
                          (2,dict(delay_seconds=299)),(3,dict(question="wrong"))]:
            batch=fixture()
            batch[0][i]=json.dumps(json.loads(batch[0][i])|change)
            with self.assertRaises(ValueError):
                summarize(batch,CASES)
        data=fixture()
        with self.assertRaises(ValueError):
            summarize(data[:3]+[data[0]],CASES)
        with self.assertRaises(ValueError):
            summarize([rows[:-1] for rows in data],CASES)
