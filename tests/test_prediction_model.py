import unittest
from datetime import datetime, timezone

from fetch_data import (
    build_prediction_snapshot,
    finalize_prediction_history,
    prediction_data_quality,
)


class PredictionModelTests(unittest.TestCase):
    def setUp(self):
        self.teams = {
            "home": {
                "leagueCode": "L1",
                "played": 14,
                "gfAvg": 1.4,
                "gaAvg": 1.0,
                "standingsByCompetition": {
                    "L1": {"played": 14, "gfAvg": 1.4, "gaAvg": 1.0}
                },
                "homeLast5Details": [
                    {"competitionCode": "L1", "goalsFor": 2, "goalsAgainst": 0},
                    {"competitionCode": "L1", "goalsFor": 2, "goalsAgainst": 1},
                    {"competitionCode": "L1", "goalsFor": 3, "goalsAgainst": 0},
                    {"competitionCode": "L1", "goalsFor": 1, "goalsAgainst": 0},
                    {"competitionCode": "L1", "goalsFor": 2, "goalsAgainst": 1},
                ],
            },
            "away": {
                "leagueCode": "L1",
                "played": 14,
                "gfAvg": 1.1,
                "gaAvg": 1.3,
                "standingsByCompetition": {
                    "L1": {"played": 14, "gfAvg": 1.1, "gaAvg": 1.3}
                },
                "awayLast5Details": [
                    {"competitionCode": "L1", "goalsFor": 0, "goalsAgainst": 2},
                    {"competitionCode": "L1", "goalsFor": 1, "goalsAgainst": 2},
                    {"competitionCode": "L1", "goalsFor": 0, "goalsAgainst": 3},
                    {"competitionCode": "L1", "goalsFor": 1, "goalsAgainst": 1},
                    {"competitionCode": "L1", "goalsFor": 0, "goalsAgainst": 2},
                ],
            },
        }
        self.match = {
            "homeId": "home",
            "awayId": "away",
            "competitionCode": "L1",
            "type": "League",
        }
        self.now = datetime(2026, 12, 5, tzinfo=timezone.utc)

    def test_uses_only_same_competition_recent_home_and_away_goal_form(self):
        prediction = build_prediction_snapshot(self.match, self.teams, "2026-12-05T00:00:00Z")
        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["model"], "competition-gated-poisson-v4-1x2")
        self.assertIn(prediction["predictedResult"], ("H", "D", "A"))
        self.assertEqual(prediction["predictedResult"], "H" if prediction["score"]["home"] > prediction["score"]["away"] else "A" if prediction["score"]["home"] < prediction["score"]["away"] else "D")
        self.assertGreater(prediction["modelExpectedGoals"]["home"], 1.4 * 1.08)
        self.assertLess(prediction["modelExpectedGoals"]["away"], 1.1 * 0.96)
        self.assertEqual(prediction["modelInputs"]["recentVenueMatchesUsed"], {"home": 5, "away": 5})
        self.assertEqual(prediction["modelInputs"]["dataQuality"]["status"], "verified")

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

    def test_missing_competition_profile_does_not_fall_back_to_other_league(self):
        cup_match = {**self.match, "competitionCode": "CUP", "type": "Cup"}
        self.assertIsNone(build_prediction_snapshot(cup_match, self.teams, "2026-12-05T00:00:00Z"))
        quality = prediction_data_quality(cup_match, self.teams)
        self.assertEqual(quality["status"], "unavailable")
        self.assertIn("home_competition_stats", quality["missingFields"])
        self.assertIn("away_competition_stats", quality["missingFields"])

    def test_cup_requires_at_least_three_competition_matches_for_each_team(self):
        teams = {
            "home": {"standingsByCompetition": {"CUP": {"played": 3, "gfAvg": 1.2, "gaAvg": 0.8}}},
            "away": {"standingsByCompetition": {"CUP": {"played": 3, "gfAvg": 1.0, "gaAvg": 1.1}}},
        }
        cup_match = {**self.match, "competitionCode": "CUP", "type": "Cup"}
        self.assertIsNotNone(build_prediction_snapshot(cup_match, teams, "2026-12-05T00:00:00Z"))
        teams["away"]["standingsByCompetition"]["CUP"]["played"] = 2
        self.assertIsNone(build_prediction_snapshot(cup_match, teams, "2026-12-05T00:00:00Z"))

    def test_league_requires_five_competition_matches(self):
        teams = {
            "home": {"standingsByCompetition": {"L1": {"played": 4, "gfAvg": 1.2, "gaAvg": 0.8}}},
            "away": {"standingsByCompetition": {"L1": {"played": 10, "gfAvg": 1.0, "gaAvg": 1.1}}},
        }
        self.assertIsNone(build_prediction_snapshot(self.match, teams, "2026-12-05T00:00:00Z"))

    def test_missing_recent_form_uses_same_competition_season_rates(self):
        teams = {
            "home": {"standingsByCompetition": {"L1": {"played": 10, "gfAvg": 1.5, "gaAvg": 1.0}}},
            "away": {"standingsByCompetition": {"L1": {"played": 10, "gfAvg": 1.0, "gaAvg": 1.4}}},
        }
        prediction = build_prediction_snapshot(self.match, teams, "2026-12-05T00:00:00Z")
        self.assertEqual(prediction["modelInputs"]["recentVenueMatchesUsed"], {"home": 0, "away": 0})
        self.assertEqual(prediction["modelInputs"]["realXG"], "unavailable")

    def test_future_fixture_is_recomputed_under_competition_gate(self):
        teams = {
            "home": {"standingsByCompetition": {"L1": {"played": 10, "gfAvg": 1.5, "gaAvg": 1.0}}},
            "away": {"standingsByCompetition": {"L1": {"played": 10, "gfAvg": 1.0, "gaAvg": 1.4}}},
        }
        old_prediction = {
            "model": "form-aware-poisson-v2",
            "score": {"home": 0, "away": 0},
            "probabilities": {"home": 30, "draw": 40, "away": 30},
        }
        matches = [{
            **self.match, "id": "future", "status": "TIMED",
            "score": {"home": None, "away": None}, "prediction": old_prediction,
        }]
        previous = {"matches": [{"id": "future", "prediction": old_prediction}], "predictionHistory": []}
        finalize_prediction_history(matches, previous, teams, self.now)
        self.assertEqual(matches[0]["prediction"]["model"], "competition-gated-poisson-v4-1x2")
        self.assertNotEqual(matches[0]["prediction"], old_prediction)
        self.assertNotIn("predictionUnavailable", matches[0])

    def test_future_fixture_with_insufficient_data_loses_old_prediction(self):
        old_prediction = {
            "model": "form-aware-poisson-v2",
            "score": {"home": 1, "away": 0},
            "probabilities": {"home": 50, "draw": 25, "away": 25},
        }
        matches = [{
            **self.match, "id": "cup-future", "competitionCode": "CUP", "type": "Cup",
            "status": "TIMED", "score": {"home": None, "away": None},
            "prediction": old_prediction,
        }]
        previous = {"matches": [{"id": "cup-future", "prediction": old_prediction}], "predictionHistory": []}
        finalize_prediction_history(matches, previous, self.teams, self.now)
        self.assertNotIn("prediction", matches[0])
        self.assertEqual(matches[0]["predictionUnavailable"]["status"], "unavailable")

    def test_finished_fixture_keeps_frozen_old_prediction(self):
        old_prediction = {"model": "form-aware-poisson-v2", "score": {"home": 1, "away": 0}}
        matches = [{
            **self.match, "id": "finished", "status": "FINISHED",
            "score": {"home": 1, "away": 1}, "prediction": old_prediction,
        }]
        previous = {"matches": [{"id": "finished", "prediction": old_prediction}], "predictionHistory": []}
        finalize_prediction_history(matches, previous, {}, self.now)
        self.assertEqual(matches[0]["prediction"], old_prediction)


    def test_correct_1x2_gets_full_score_even_when_scoreline_differs(self):
        prediction = {"model": "competition-gated-poisson-v4-1x2", "predictedResult": "H", "score": {"home": 2, "away": 1}}
        matches = [{**self.match, "id": "result-only", "status": "FINISHED", "score": {"home": 3, "away": 0}, "prediction": prediction}]
        history = finalize_prediction_history(matches, {"matches": [{"id": "result-only", "prediction": prediction}], "predictionHistory": []}, {}, self.now)
        self.assertEqual(history[0]["predictorScore"], 100)
        self.assertTrue(history[0]["resultCorrect"])
        self.assertFalse(history[0]["exactScore"])

    def test_wrong_1x2_gets_zero_score(self):
        prediction = {"model": "competition-gated-poisson-v4-1x2", "predictedResult": "A", "score": {"home": 1, "away": 2}}
        matches = [{**self.match, "id": "wrong-result", "status": "FINISHED", "score": {"home": 2, "away": 0}, "prediction": prediction}]
        history = finalize_prediction_history(matches, {"matches": [{"id": "wrong-result", "prediction": prediction}], "predictionHistory": []}, {}, self.now)
        self.assertEqual(history[0]["predictorScore"], 0)
        self.assertFalse(history[0]["resultCorrect"])

    def test_old_history_is_migrated_to_1x2_scoring(self):
        previous = {"matches": [], "predictionHistory": [{
            "matchId": "legacy", "utcDate": "2026-12-01T12:00:00Z",
            "prediction": {"model": "competition-gated-poisson-v3", "score": {"home": 2, "away": 1}},
            "actualScore": {"home": 3, "away": 0}, "predictorScore": 70,
            "exactScore": False, "resultCorrect": True,
        }]}
        history = finalize_prediction_history([], previous, {}, self.now)
        self.assertEqual(history[0]["predictorScore"], 100)
        self.assertTrue(history[0]["resultCorrect"])

if __name__ == "__main__":
    unittest.main()
