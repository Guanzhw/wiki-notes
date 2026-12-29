import unittest

from .followup import evidence


class Evidence(unittest.TestCase):
    def test_every_marked_turn_is_required_even_in_one_session(self):
        for count in (1, 2, 4):
            turns = [dict(role="user", has_answer=True, content="same words") for _ in range(count)]
            turns.append(dict(role="assistant", has_answer=True, content="same words"))
            row = dict(question_type="knowledge-update", question_id="x", answer="2",
                       answer_session_ids=["s"], haystack_session_ids=["s"], haystack_sessions=[turns],
                       haystack_dates=["today"])
            sources, _, labels = evidence(row)
            self.assertEqual(len(labels), count)
            self.assertEqual(len(set(labels.values())), count)
            self.assertTrue(all(t in sources[0]["text"] for t in labels.values()))
            self.assertEqual(evidence({**row, "question_id": "x_abs"})[-1], {})
