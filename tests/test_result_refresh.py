import copy
import unittest
from datetime import datetime, timezone

from fetch_data import apply_match_result_refresh


class ResultRefreshTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.prediction = {
            "createdAt": "2026-12-04T10:00:00+00:00",
            "model": "poisson-v1",
            "score": {"home": 2, "away": 1},
            "probabilities": {"home": 55.0, "draw": 25.0, "away": 20.0},
        }
        self.previous = {
            "updatedAt": "2026-12-05T11:00:00+00:00",
            "teams": {},
            "matches": [{
                "id": "match-1",
                "status": "IN_PLAY",
                "home": "Home FC",
                "away": "Away FC",
                "utcDate": "2026-12-05T10:00:00Z",
                "score": {"home": None, "away": None},
                "prediction": copy.deepcopy(self.prediction),
            }],
            "predictionHistory": [],
        }

    def test_finished_score_updates_match_and_grades_frozen_prediction(self):
        payload = {"matches": [{
            "id": 1,
            "status": "FINISHED",
            "score": {"fullTime": {"home": 2, "away": 1}},
        }]}
        updated, count = apply_match_result_refresh(self.previous, payload, self.now)
        self.assertEqual(count, 1)
        match = updated["matches"][0]
        self.assertEqual(match["status"], "FINISHED")
        self.assertEqual(match["score"], {"home": 2, "away": 1})
        self.assertEqual(match["prediction"], self.prediction)
        self.assertEqual(updated["predictionHistory"][0]["predictorScore"], 100)
        self.assertTrue(updated["predictionHistory"][0]["exactScore"])

    def test_does_not_add_unknown_fixture(self):
        payload = {"matches": [{
            "id": 999,
            "status": "FINISHED",
            "score": {"fullTime": {"home": 1, "away": 0}},
        }]}
        updated, count = apply_match_result_refresh(self.previous, payload, self.now)
        self.assertEqual(count, 0)
        self.assertEqual(len(updated["matches"]), 1)

    def test_finished_without_complete_score_is_not_marked_finished(self):
        payload = {"matches": [{
            "id": 1,
            "status": "FINISHED",
            "score": {"fullTime": {"home": 1, "away": None}},
        }]}
        updated, count = apply_match_result_refresh(self.previous, payload, self.now)
        self.assertEqual(count, 0)
        self.assertEqual(updated["matches"][0]["status"], "IN_PLAY")

    def test_repeated_refresh_keeps_grade_timestamp_stable(self):
        payload = {"matches": [{
            "id": 1,
            "status": "FINISHED",
            "score": {"fullTime": {"home": 2, "away": 1}},
        }]}
        first, _ = apply_match_result_refresh(copy.deepcopy(self.previous), payload, self.now)
        first_graded_at = first["predictionHistory"][0]["gradedAt"]
        later = datetime(2026, 12, 5, 12, 10, tzinfo=timezone.utc)
        second, _ = apply_match_result_refresh(first, payload, later)
        self.assertEqual(second["predictionHistory"][0]["gradedAt"], first_graded_at)
        self.assertEqual(second["predictionHistory"], first["predictionHistory"])


if __name__ == "__main__":
    unittest.main()
