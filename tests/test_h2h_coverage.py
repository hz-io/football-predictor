import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import fetch_data


class H2HCoverageTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

    def test_collect_matches_marks_local_h2h_as_available(self):
        payload = {
            "competition": {"name": "Test League"},
            "matches": [
                {
                    "id": 1,
                    "utcDate": "2026-12-01T12:00:00Z",
                    "status": "FINISHED",
                    "homeTeam": {"id": 10, "shortName": "Home"},
                    "awayTeam": {"id": 20, "shortName": "Away"},
                    "score": {"fullTime": {"home": 2, "away": 0}},
                },
                {
                    "id": 2,
                    "utcDate": "2026-12-07T12:00:00Z",
                    "status": "TIMED",
                    "homeTeam": {"id": 10, "shortName": "Home"},
                    "awayTeam": {"id": 20, "shortName": "Away"},
                    "score": {"fullTime": {"home": None, "away": None}},
                },
            ],
        }
        teams = {}
        with patch.object(fetch_data, "fd_get", return_value=payload):
            matches, _, _ = fetch_data.collect_matches(
                [{"code": "TST", "name": "Test League", "type": "LEAGUE"}],
                teams,
                self.now,
            )

        upcoming = next(item for item in matches if item["id"] == "2")
        self.assertEqual(len(upcoming["h2hRecent"]), 1)
        self.assertTrue(upcoming["dataCoverage"]["h2h"])
        self.assertEqual(upcoming["h2hStatus"], "found_local_history")
        self.assertEqual(upcoming["h2hSource"], "football-data.org-history")

    def test_missing_api_team_mapping_does_not_hide_local_h2h(self):
        teams = {
            "10": {"id": "10", "name": "Home", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
            "20": {"id": "20", "name": "Away", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
        }
        local = [{"date": "2026-12-01T12:00:00Z", "home": "Home", "away": "Away",
                  "score": {"home": 2, "away": 0}, "competition": "Test League"}]
        matches = [{
            "id": "2", "homeId": "10", "awayId": "20", "status": "TIMED",
            "utcDate": "2026-12-07T12:00:00Z", "h2hRecent": local,
            "dataCoverage": {"h2h": True},
        }]
        stats = {
            "footballData": {"calls": 0, "success": 0, "errors": 0},
            "apiFootball": {"calls": 0, "success": 0, "errors": 0, "skippedByBudget": 0},
        }
        with patch.object(fetch_data, "AF_API_KEY", "test-key"), \
             patch.object(fetch_data, "AF_LEAGUES", [39]), \
             patch.object(fetch_data, "AF_MAX_REQUESTS", 5), \
             patch.object(fetch_data, "REQUEST_STATS", stats), \
             patch.object(fetch_data, "af_get", return_value={"response": []}):
            fetch_data.enrich_with_api_football(teams, matches, self.now, {})

        self.assertEqual(matches[0]["h2hRecent"], local)
        self.assertTrue(matches[0]["dataCoverage"]["h2h"])
        self.assertEqual(matches[0]["h2hStatus"], "found_local_history")

    def test_empty_api_h2h_response_does_not_erase_local_history(self):
        teams = {
            "10": {"id": "10", "name": "Home", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
            "20": {"id": "20", "name": "Away", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
        }
        local = [{"date": "2026-12-01T12:00:00Z", "home": "Home", "away": "Away",
                  "score": {"home": 2, "away": 0}, "competition": "Test League"}]
        matches = [{
            "id": "2", "homeId": "10", "awayId": "20", "status": "TIMED",
            "utcDate": "2026-12-07T12:00:00Z", "h2hRecent": local,
            "dataCoverage": {"h2h": True},
        }]
        stats = {
            "footballData": {"calls": 0, "success": 0, "errors": 0},
            "apiFootball": {"calls": 0, "success": 0, "errors": 0, "skippedByBudget": 0},
        }

        def fake_af_get(path):
            if path.startswith("/teams?"):
                return {"response": [
                    {"team": {"id": 100, "name": "Home"}},
                    {"team": {"id": 200, "name": "Away"}},
                ]}
            if path.startswith("/injuries?"):
                return {"response": []}
            if path.startswith("/fixtures/headtohead?"):
                return {"response": []}
            raise AssertionError("Unexpected API-Football path: " + path)

        with patch.object(fetch_data, "AF_API_KEY", "test-key"), \
             patch.object(fetch_data, "AF_LEAGUES", [39]), \
             patch.object(fetch_data, "AF_MAX_REQUESTS", 5), \
             patch.object(fetch_data, "H2H_MAX_REQUESTS", 5), \
             patch.object(fetch_data, "REQUEST_STATS", stats), \
             patch.object(fetch_data, "af_get", side_effect=fake_af_get):
            fetch_data.enrich_with_api_football(teams, matches, self.now, {})

        self.assertEqual(matches[0]["h2hRecent"], local)
        self.assertTrue(matches[0]["dataCoverage"]["h2h"])
        self.assertEqual(matches[0]["h2hStatus"], "found_local_history")



    def test_free_plan_team_mapping_uses_supported_season_and_h2h_merges_local_history(self):
        teams = {
            "10": {"id": "10", "name": "Home", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
            "20": {"id": "20", "name": "Away", "injuries": [], "suspensions": [], "dataCoverage": {"injuriesChecked": False, "h2h": False}},
        }
        local = [
            {"date": "2025-11-01T12:00:00Z", "home": "Home", "away": "Away",
             "score": {"home": 1, "away": 0}, "competition": "Test League"},
            {"date": "2024-10-01T12:00:00Z", "home": "Away", "away": "Home",
             "score": {"home": 2, "away": 2}, "competition": "Test League"},
        ]
        matches = [{
            "id": "3", "homeId": "10", "awayId": "20", "status": "TIMED",
            "utcDate": "2026-12-07T12:00:00Z", "h2hRecent": local[:1],
            "dataCoverage": {"h2h": True},
        }]
        stats = {
            "footballData": {"calls": 0, "success": 0, "errors": 0},
            "apiFootball": {"calls": 0, "success": 0, "errors": 0, "skippedByBudget": 0},
        }
        requested_paths = []

        def fake_af_get(path):
            requested_paths.append(path)
            if path.startswith("/teams?"):
                return {"response": [
                    {"team": {"id": 100, "name": "Home"}},
                    {"team": {"id": 200, "name": "Away"}},
                ]}
            if path.startswith("/injuries?"):
                return {"response": []}
            if path.startswith("/fixtures/headtohead?"):
                return {"response": [{
                    "fixture": {"date": "2026-01-01T12:00:00Z", "status": {"short": "FT"}},
                    "teams": {"home": {"name": "Away"}, "away": {"name": "Home"}},
                    "goals": {"home": 0, "away": 1},
                    "league": {"name": "Test Cup"},
                }]}
            raise AssertionError("Unexpected API-Football path: " + path)

        with patch.object(fetch_data, "AF_API_KEY", "test-key"), \
             patch.object(fetch_data, "AF_LEAGUES", [39]), \
             patch.object(fetch_data, "AF_MAX_REQUESTS", 20), \
             patch.object(fetch_data, "H2H_MAX_REQUESTS", 5), \
             patch.object(fetch_data, "REQUEST_STATS", stats), \
             patch.object(fetch_data, "af_get", side_effect=fake_af_get):
            fetch_data.enrich_with_api_football(teams, matches, self.now, {})

        self.assertIn("/teams?league=39&season=2024", requested_paths)
        self.assertIn("/injuries?league=39&season=2026", requested_paths)
        self.assertEqual(len(matches[0]["h2hRecent"]), 3)
        self.assertEqual(matches[0]["h2hStatus"], "found")
        self.assertEqual(matches[0]["h2hSource"], "api-football+football-data.org-history")
        self.assertTrue(matches[0].get("h2hCheckedAt"))
        self.assertTrue(matches[0].get("h2hAttemptedAt"))

if __name__ == "__main__":
    unittest.main()
