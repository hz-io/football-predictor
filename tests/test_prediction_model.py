import unittest

from fetch_data import build_prediction_snapshot


class PredictionModelTests(unittest.TestCase):
    def setUp(self):
        self.teams = {
            "home": {
                "played": 14, "gfAvg": 1.4, "gaAvg": 1.0,
                "homeLast5Details": [
                    {"goalsFor": 2, "goalsAgainst": 0},
                    {"goalsFor": 2, "goalsAgainst": 1},
                    {"goalsFor": 3, "goalsAgainst": 0},
                    {"goalsFor": 1, "goalsAgainst": 0},
                    {"goalsFor": 2, "goalsAgainst": 1},
                ],
            },
            "away": {
                "played": 14, "gfAvg": 1.1, "gaAvg": 1.3,
                "awayLast5Details": [
                    {"goalsFor": 0, "goalsAgainst": 2},
                    {"goalsFor": 1, "goalsAgainst": 2},
                    {"goalsFor": 0, "goalsAgainst": 3},
                    {"goalsFor": 1, "goalsAgainst": 1},
                    {"goalsFor": 0, "goalsAgainst": 2},
                ],
            },
        }
        self.match = {"homeId": "home", "awayId": "away"}

    def test_uses_recent_home_and_away_goal_form(self):
        prediction = build_prediction_snapshot(self.match, self.teams, "2026-12-05T00:00:00Z")
        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["model"], "form-aware-poisson-v2")
        self.assertGreater(prediction["modelExpectedGoals"]["home"], 1.4 * 1.08)
        self.assertLess(prediction["modelExpectedGoals"]["away"], 1.1 * 0.96)
        self.assertEqual(prediction["modelInputs"]["recentVenueMatchesUsed"], {"home": 5, "away": 5})

    def test_probabilities_are_normalized_and_have_valid_ranges(self):
        prediction = build_prediction_snapshot(self.match, self.teams, "2026-12-05T00:00:00Z")
        probabilities = prediction["probabilities"]
        self.assertAlmostEqual(
            probabilities["home"] + probabilities["draw"] + probabilities["away"],
            100.0,
            places=2,
        )
        for key in ("home", "draw", "away", "over15", "over25", "over35", "btts"):
            self.assertGreaterEqual(probabilities[key], 0)
            self.assertLessEqual(probabilities[key], 100)

    def test_missing_season_baseline_does_not_invent_prediction(self):
        teams = {
            "home": {"played": 0, "gfAvg": None, "gaAvg": None},
            "away": {"played": 0, "gfAvg": None, "gaAvg": None},
        }
        self.assertIsNone(build_prediction_snapshot(self.match, teams, "2026-12-05T00:00:00Z"))

    def test_missing_recent_form_falls_back_to_season_rates(self):
        teams = {
            "home": {"played": 10, "gfAvg": 1.5, "gaAvg": 1.0},
            "away": {"played": 10, "gfAvg": 1.0, "gaAvg": 1.4},
        }
        prediction = build_prediction_snapshot(self.match, teams, "2026-12-05T00:00:00Z")
        self.assertEqual(prediction["modelInputs"]["recentVenueMatchesUsed"], {"home": 0, "away": 0})
        self.assertEqual(prediction["modelInputs"]["realXG"], "unavailable")

    def test_future_fixture_is_recomputed_when_model_version_changes(self):
        from datetime import datetime, timezone
        from fetch_data import finalize_prediction_history

        teams = {
            "home": {"played": 10, "gfAvg": 1.5, "gaAvg": 1.0},
            "away": {"played": 10, "gfAvg": 1.0, "gaAvg": 1.4},
        }
        old_prediction = {
            "model": "poisson-v1",
            "score": {"home": 0, "away": 0},
            "probabilities": {"home": 30, "draw": 40, "away": 30},
        }
        matches = [{
            "id": "future", "homeId": "home", "awayId": "away",
            "status": "TIMED", "score": {"home": None, "away": None},
            "prediction": old_prediction,
        }]
        previous = {"matches": [{"id": "future", "prediction": old_prediction}], "predictionHistory": []}
        finalize_prediction_history(matches, previous, teams, datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(matches[0]["prediction"]["model"], "form-aware-poisson-v2")
        self.assertNotEqual(matches[0]["prediction"], old_prediction)

    def test_finished_fixture_keeps_frozen_old_prediction(self):
        from datetime import datetime, timezone
        from fetch_data import finalize_prediction_history

        old_prediction = {"model": "poisson-v1", "score": {"home": 1, "away": 0}}
        matches = [{
            "id": "finished", "homeId": "home", "awayId": "away",
            "status": "FINISHED", "score": {"home": 1, "away": 1},
            "prediction": old_prediction,
        }]
        previous = {"matches": [{"id": "finished", "prediction": old_prediction}], "predictionHistory": []}
        finalize_prediction_history(matches, previous, {}, datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(matches[0]["prediction"], old_prediction)


if __name__ == "__main__":
    unittest.main()
