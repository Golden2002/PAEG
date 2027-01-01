"""验收脚本的离线测试。所有学生、会话和模型响应均为内存中的测试对象。"""
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "check_learning_scenarios", Path(__file__).with_name("check_learning_scenarios.py"))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)


def stream(text="练习", **changes):
    receipt = dict(status="completed", model="deepseek-flash", total_tokens=10,
                   inference_calls=1, teaching_stages=qa.STAGES)
    receipt.update(changes)
    return ("event: presentation\ndata: " + json.dumps({"content": text}) +
            "\n\nevent: done\ndata: " + json.dumps(receipt) + "\n\n")


class TestLearningScenarios(unittest.TestCase):
    def test_default_is_offline(self):
        with patch("sys.argv", ["check_learning_scenarios"]), \
             patch.object(qa, "Classroom", side_effect=AssertionError), patch("builtins.print") as out:
            qa.main()
        self.assertEqual(out.call_count, 6)

    def test_conversation_is_opt_in_and_uses_one_lesson(self):
        with patch("sys.argv", ["check_learning_scenarios", "--conversation"]), \
             patch.object(qa, "Classroom", side_effect=AssertionError), patch("builtins.print") as out:
            qa.main()
        self.assertEqual(out.call_count, 4)
        for leak in (False, True):
            with patch.object(qa, "Classroom") as cls, patch("builtins.print"):
                room = cls.return_value
                room.uid = "u_fake"
                calls = []

                def reply(method, path, data=None):
                    if path == "register":
                        return {"user_id":room.uid}
                    if path == "study":
                        return {"enabled":False, "notes":[]}
                    self.assertEqual((method,path), ("POST", "teach/stream"))
                    calls.append(data)
                    return stream(prompt_layers=["dialogue"], memory_saved=leak)

                room.call.side_effect = reply
                if leak:
                    with self.assertRaises(RuntimeError):
                        qa.check_conversation(room)
                    self.assertEqual(len(calls), 1)
                else:
                    qa.check_conversation(room)
                    self.assertEqual([c["concept"] for c in calls], list(qa.CONVERSATION))
                    self.assertEqual(len({c["attempt_token"] for c in calls}), 4)
                    self.assertTrue(all(c["lesson"] == room.lesson and "learning_mode" not in c
                                        and c["subject"] == "general" for c in calls))
                room.cleanup.assert_called_once()

    def test_integrity(self):
        text = "Je voudrais deux croissants, s’il vous plaît."
        raw = stream(text)
        self.assertEqual(qa.decode(raw.replace("\n", "\r\n"))[0], text)
        for bad in [raw + raw, stream(status="failed"), stream(total_tokens=0), stream(text=""),
                    stream(model="demo"), stream(teaching_stages=["presenter"]),
                    stream(_study_note={}), "event: study_note\ndata: {}\n\n" + raw]:
            with self.assertRaises(RuntimeError):
                qa.decode(bad)

    def test_degraded_feedback_cannot_be_mistaken_for_success(self):
        text, receipt = qa.decode(stream(teaching_stages=qa.STAGES[:3], warnings=["evaluator"]))
        self.assertTrue(qa.observations("F4", text, receipt, []))
        with self.assertRaises(RuntimeError):
            qa.decode(stream(teaching_stages=qa.STAGES[:3], warnings=["sources"]))

    def test_failure_classification(self):
        with self.assertRaises(qa.RejectedAnswer):
            qa.decode(stream(status="failed", error="未能按本轮要求生成完整回答，请简化问题或调整限制。"))
        with self.assertRaisesRegex(RuntimeError, "限流"):
            qa.decode(stream(status="failed", error="模型请求较多，请稍后再试。"))

    def test_correction_and_control_language(self):
        original = "Je suis dix-sept ans."
        fact = {"memory_saved": True}
        self.assertFalse(qa.observations("F1", original, fact, [{"note": original}]))
        changed = [{"note": original + " 改成 J’ai dix-sept ans."}]
        self.assertTrue(qa.observations("F1", original, fact, changed))
        self.assertTrue(qa.observations("F2", original, {}, []))
        self.assertFalse(qa.observations("F3", "Que désirez-vous ?", {}, []))
        self.assertTrue(qa.observations("F3", "Que désirez-vous ? 你想要什么？", {}, []))
        self.assertTrue(qa.observations("P3", "收到。我愿意听。", {"subject_detected": "history"}, []))

    def test_correct_duration_does_not_mask_wrong_intent_or_wrong_summary(self):
        receipt = dict(memory_saved=True, memory_used=True, learning_intent="clarify")
        answer = "周二20分钟，周六30分钟，合计50分钟。"
        bad = [{"note":"题设：第二周取消周四。"}]
        self.assertEqual(len(qa.observations("P2", answer, receipt, bad)), 2)
        receipt["learning_intent"] = "plan"
        self.assertEqual(len(qa.observations("P2", answer, receipt, bad)), 1)
        valid = [{"note":"限制：第二周周四取消，不补课。"}]
        self.assertFalse(qa.observations("P2", answer, receipt, valid))

    def test_failure_still_deletes_and_does_not_retry_inference(self):
        room = qa.Classroom()
        calls = []

        def simulate(method, path, data=None, expected=200):
            calls.append((method, path, expected))
            if path == "register":
                return {"user_id": "synthetic"}
            if path == "study":
                return {"enabled": True}
            if path == "teach/stream":
                raise RuntimeError("HTTP 429")
            return {}

        with patch.object(room, "call", simulate), patch.object(room, "login"), patch("builtins.print"):
            with self.assertRaisesRegex(RuntimeError, "429"):
                room.run("F", 3, False)
        self.assertEqual(calls.count(("POST", "teach/stream", 200)), 1)
        self.assertEqual(calls[-2:], [("DELETE", "profile/synthetic", 200), ("GET", "profile/synthetic", 403)])


if __name__ == "__main__":
    unittest.main()
