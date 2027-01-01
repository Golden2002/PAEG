"""Exercise replay boundaries without a real account, network or provider."""
from contextlib import redirect_stdout
import io
import unittest
from unittest.mock import patch

import check_student_continuity as suite


class ReplayTest(unittest.TestCase):
    def test_omitted_history_and_profile_control(self):
        for name, student in suite.CASES.items():
            with self.subTest(name=name), patch.object(suite,"Classroom") as factory, \
                    patch.object(suite,"decode",return_value=("答复",{})), redirect_stdout(io.StringIO()):
                room = factory.return_value
                room.lesson = "a"
                room.login.side_effect = lambda: setattr(room, "lesson", "b")
                turns = []
                def call(method, path, data=None):
                    if path == "register":
                        return {"user_id":"synthetic"}
                    if path.startswith("profile/"):
                        self.assertEqual("",data["self_description"])
                    if path == "study":
                        self.assertEqual(method, "GET")
                        return {"enabled":False, "notes":[]}
                    if path == "teach/stream":
                        self.assertEqual("general",data["subject"])
                        self.assertNotIn("notes",data)
                        turns.append((data["lesson"], data["concept"]))
                        return "synthetic"
                room.call.side_effect = call
                suite.replay(name, blank_profile=True, no_memory=True)
                self.assertEqual([q for _,q in turns],list(student.utterances))
                self.assertEqual([s for s,_ in turns],list("a"*student.reconnect_after+"b"*(4-student.reconnect_after)))
                room.logout.assert_called_once()
                room.login.assert_called_once()
                room.cleanup.assert_called_once()

    def test_quota_stops_and_deletes_account(self):
        with patch.object(suite,"Classroom") as factory:
            room=factory.return_value
            room.call.side_effect=[{"user_id":"fake"}, {}, {"enabled":True}, RuntimeError("HTTP 429")]
            with self.assertRaisesRegex(RuntimeError,"429"):
                suite.replay("advanced")
            room.cleanup.assert_called_once()
            self.assertEqual(4, room.call.call_count)
