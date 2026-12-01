import json
import os
import re
import time
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import urllib.request
import urllib.error

FD_API_KEY = os.environ.get("FOOTBALL_DATA_API_KEY", "").strip()
AF_API_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()

FD_BASE = "https://api.football-data.org/v4"
AF_BASE = "https://v3.football.api-sports.io"

# Preferred competitions are requested first. Additional competitions are discovered
# from football-data.org when the token has access to them.
PREFERRED_COMPETITIONS = ["PL", "PD", "BL1", "SA", "FL1", "CL"]
FD_MAX_COMPETITIONS = max(1, int(os.environ.get("FD_MAX_COMPETITIONS", "12")))
FD_HISTORY_DAYS = max(30, int(os.environ.get("FD_HISTORY_DAYS", "120")))
FD_FUTURE_DAYS = max(7, int(os.environ.get("FD_FUTURE_DAYS", "30")))

# Keep the total API-Football calls per workflow run predictable.
# With the current 6-hour workflow schedule, 20 calls/run is at most 80/day.
AF_MAX_REQUESTS = max(0, int(os.environ.get("AF_MAX_REQUESTS_PER_RUN", "20")))
AF_LEAGUES = [
    int(x.strip()) for x in os.environ.get("AF_LEAGUE_IDS", "39,2,140,78,135,61").split(",")
    if x.strip().isdigit()
]

REQUEST_STATS = {
    "footballData": {"calls": 0, "success": 0, "errors": 0},
    "apiFootball": {"calls": 0, "success": 0, "errors": 0, "skippedByBudget": 0},
}
SOURCE_ERRORS = []


def parse_iso_dt(value):
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def http_get_json(url, headers, source, sleep_sec=0.0, retries=2):
    stats = REQUEST_STATS[source]
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            stats["success"] += 1
            if sleep_sec:
                time.sleep(sleep_sec)
            return payload
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries:
                wait = min(30, 8 * (attempt + 1))
                print(f"{source}: rate limited; waiting {wait}s")
                time.sleep(wait)
                continue
            stats["errors"] += 1
            SOURCE_ERRORS.append({"source": source, "status": exc.code, "url": url})
            print(f"{source}: HTTP {exc.code} for {url}")
            return None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            stats["errors"] += 1
            SOURCE_ERRORS.append({"source": source, "error": str(exc)[:180], "url": url})
            print(f"{source}: request failed: {exc}")
            return None
    return None


def fd_get(path):
    if not FD_API_KEY:
        return None
    REQUEST_STATS["footballData"]["calls"] += 1
    return http_get_json(
        f"{FD_BASE}{path}",
        {"X-Auth-Token": FD_API_KEY},
        "footballData",
        sleep_sec=6.5,
    )


def af_get(path):
    if not AF_API_KEY:
        return None
    if REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
        REQUEST_STATS["apiFootball"]["skippedByBudget"] += 1
        return None
    REQUEST_STATS["apiFootball"]["calls"] += 1
    return http_get_json(
        f"{AF_BASE}{path}",
        {"x-apisports-key": AF_API_KEY},
        "apiFootball",
        sleep_sec=0.35,
    )


def normalize_team_name(name):
    """Conservative normalization: remove punctuation and common club suffixes only."""
    value = (name or "").lower()
    value = value.replace("&", " and ")
    value = re.sub(r"\b(fc|cf|afc|sc|club)\b", " ", value)
    return re.sub(r"[^a-z0-9]", "", value)


def build_team_name_index(teams_map):
    index = {}
    for team in teams_map.values():
        key = normalize_team_name(team.get("name"))
        if key:
            index.setdefault(key, []).append(team)
    return index


def find_team_match(name, teams_map, name_index=None):
    """Only accept a unique exact normalized-name match; never fuzzy-match City/United."""
    key = normalize_team_name(name)
    if not key:
        return None
    index = name_index if name_index is not None else build_team_name_index(teams_map)
    matches = index.get(key, [])
    return matches[0] if len(matches) == 1 else None


def empty_team(team_id, name, competition_code="", competition_name=""):
    return {
        "id": str(team_id),
        "name": name or "Unknown",
        "leagueCode": competition_code,
        "leagueName": competition_name,
        "leagueRank": None,
        "leaguePoints": None,
        "played": 0,
        "gfAvg": None,
        "gaAvg": None,
        "last5": [],
        "homeLast5": [],
        "awayLast5": [],
        "nextMatch": None,
        "injuries": [],
        "suspensions": [],
        "dataCoverage": {
            "standings": False,
            "recentResults": False,
            "homeAwayForm": False,
            "injuries": False,
        },
    }


def discover_competitions():
    """Discover competitions available to this football-data.org API token."""
    payload = fd_get("/competitions")
    if not payload or not isinstance(payload.get("competitions"), list):
        return [{"code": code, "name": code} for code in PREFERRED_COMPETITIONS]

    available = {}
    for comp in payload["competitions"]:
        code = comp.get("code")
        if code:
            available[code] = {
                "code": code,
                "name": comp.get("name") or code,
                "type": comp.get("type") or "",
                "area": (comp.get("area") or {}).get("name", ""),
            }

    ordered = []
    for code in PREFERRED_COMPETITIONS:
        if code in available:
            ordered.append(available.pop(code))
    remaining = sorted(
        available.values(),
        key=lambda x: (x.get("type") != "LEAGUE", x.get("name", "")),
    )
    ordered.extend(remaining)
    return ordered[:FD_MAX_COMPETITIONS]


def add_team(teams_map, team_id, name, code, comp_name):
    if not team_id:
        return
    tid = str(team_id)
    if tid not in teams_map:
        teams_map[tid] = empty_team(tid, name, code, comp_name)
    elif not teams_map[tid].get("name") or teams_map[tid]["name"] == "Unknown":
        teams_map[tid]["name"] = name or teams_map[tid]["name"]


def collect_standings(competitions, teams_map):
    for comp in competitions:
        code = comp["code"]
        payload = fd_get(f"/competitions/{code}/standings")
        if not payload or not isinstance(payload.get("standings"), list):
            continue
        comp_name = (payload.get("competition") or {}).get("name") or comp["name"]
        for standing in payload["standings"]:
            if standing.get("type") != "TOTAL":
                continue
            for row in standing.get("table", []):
                team = row.get("team") or {}
                tid = team.get("id")
                if not tid:
                    continue
                add_team(teams_map, tid, team.get("shortName") or team.get("name"), code, comp_name)
                item = teams_map[str(tid)]
                played = int(row.get("playedGames") or 0)
                gf = row.get("goalsFor")
                ga = row.get("goalsAgainst")
                item.update({
                    "leagueCode": code,
                    "leagueName": comp_name,
                    "leagueRank": row.get("position"),
                    "leaguePoints": row.get("points"),
                    "played": played,
                    "gfAvg": round(gf / played, 2) if played and isinstance(gf, (int, float)) else None,
                    "gaAvg": round(ga / played, 2) if played and isinstance(ga, (int, float)) else None,
                })
                item["dataCoverage"]["standings"] = True


def collect_matches(competitions, teams_map, now):
    start_date = (now - timedelta(days=FD_HISTORY_DAYS)).strftime("%Y-%m-%d")
    end_date = (now + timedelta(days=FD_FUTURE_DAYS)).strftime("%Y-%m-%d")
    matches = []
    seen_ids = set()
    results_by_team = {}
    schedule_by_team = {}

    for comp in competitions:
        code = comp["code"]
        payload = fd_get(
            f"/competitions/{code}/matches?{urlencode({'dateFrom': start_date, 'dateTo': end_date})}"
        )
        if not payload or not isinstance(payload.get("matches"), list):
            continue
        comp_name = (payload.get("competition") or {}).get("name") or comp["name"]
        is_cup = (comp.get("type") == "CUP") or code == "CL"

        for match in payload["matches"]:
            mid = str(match.get("id") or "")
            if not mid or mid in seen_ids:
                continue
            home = match.get("homeTeam") or {}
            away = match.get("awayTeam") or {}
            home_id, away_id = str(home.get("id") or ""), str(away.get("id") or "")
            home_name = home.get("shortName") or home.get("name") or "Home"
            away_name = away.get("shortName") or away.get("name") or "Away"
            add_team(teams_map, home_id, home_name, code, comp_name)
            add_team(teams_map, away_id, away_name, code, comp_name)

            utc_date = match.get("utcDate") or ""
            status = match.get("status") or "SCHEDULED"
            score = match.get("score") or {}
            full_time = score.get("fullTime") or {}
            home_goals, away_goals = full_time.get("home"), full_time.get("away")
            item = {
                "id": mid,
                "utcDate": utc_date,
                "status": status,
                "competition": comp_name,
                "competitionCode": code,
                "type": "Cup" if is_cup else "League",
                "homeId": home_id,
                "home": home_name,
                "awayId": away_id,
                "away": away_name,
                "score": full_time,
            }
            matches.append(item)
            seen_ids.add(mid)

            dt = parse_iso_dt(utc_date)
            if status == "FINISHED" and home_goals is not None and away_goals is not None:
                h_result = "W" if home_goals > away_goals else "L" if home_goals < away_goals else "D"
                a_result = "W" if away_goals > home_goals else "L" if away_goals < home_goals else "D"
                results_by_team.setdefault(home_id, []).append((dt, h_result, "Home", mid, away_id))
                results_by_team.setdefault(away_id, []).append((dt, a_result, "Away", mid, home_id))

            if status in ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED") and dt >= now:
                schedule_by_team.setdefault(home_id, []).append((dt, utc_date, mid, away_name, comp_name, "Home"))
                schedule_by_team.setdefault(away_id, []).append((dt, utc_date, mid, home_name, comp_name, "Away"))

    for tid, team in teams_map.items():
        rows = sorted(results_by_team.get(tid, []), key=lambda x: x[0])
        team["last5"] = [r[1] for r in rows[-5:]]
        team["homeLast5"] = [r[1] for r in rows if r[2] == "Home"][-5:]
        team["awayLast5"] = [r[1] for r in rows if r[2] == "Away"][-5:]
        team["dataCoverage"]["recentResults"] = bool(rows)
        team["dataCoverage"]["homeAwayForm"] = bool(rows)

        upcoming = sorted(schedule_by_team.get(tid, []), key=lambda x: x[0])
        if upcoming:
            nxt = upcoming[0]
            team["nextMatch"] = {
                "date": nxt[1][:10],
                "opponent": nxt[3],
                "comp": nxt[4],
                "venue": nxt[5],
            }

    # Build recent H2H from the historical matches already fetched in the date window.
    h2h_by_pair = {}
    for match in matches:
        if match["status"] != "FINISHED":
            continue
        pair = tuple(sorted([match["homeId"], match["awayId"]]))
        h2h_by_pair.setdefault(pair, []).append({
            "date": match["utcDate"],
            "home": match["home"],
            "away": match["away"],
            "score": match["score"],
            "competition": match["competition"],
        })
    for rows in h2h_by_pair.values():
        rows.sort(key=lambda x: parse_iso_dt(x["date"]), reverse=True)

    for match in matches:
        pair = tuple(sorted([match["homeId"], match["awayId"]]))
        match["h2hRecent"] = h2h_by_pair.get(pair, [])[:5]

    return matches, start_date, end_date


def enrich_with_api_football(teams_map, matches, now):
    if not AF_API_KEY or AF_MAX_REQUESTS <= 0:
        print("API-Football enrichment disabled (missing key or zero request budget).")
        return

    season = now.year if now.month >= 7 else now.year - 1
    name_index = build_team_name_index(teams_map)
    af_team_map = {}
    af_injury_leagues = set()

    # One teams lookup and one injuries lookup per configured league.
    for league_id in AF_LEAGUES:
        teams_payload = af_get(f"/teams?league={league_id}&season={season}")
        if teams_payload and isinstance(teams_payload.get("response"), list):
            for row in teams_payload["response"]:
                info = row.get("team") or {}
                af_id = info.get("id")
                matched = find_team_match(info.get("name"), teams_map, name_index)
                if af_id and matched:
                    af_team_map[str(matched["id"])] = af_id

        if REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
            break
        injuries_payload = af_get(f"/injuries?league={league_id}&season={season}")
        if injuries_payload and isinstance(injuries_payload.get("response"), list):
            af_injury_leagues.add(league_id)
            for row in injuries_payload["response"]:
                team_info = row.get("team") or {}
                player = row.get("player") or {}
                matched = find_team_match(team_info.get("name"), teams_map, name_index)
                player_name = player.get("name")
                if not matched or not player_name:
                    continue
                reason = player.get("reason") or player.get("type") or "Unavailable"
                is_suspension = any(word in reason.lower() for word in ("suspend", "ban", "card"))
                bucket = "suspensions" if is_suspension else "injuries"
                entry = {"name": player_name, "reason": reason, "impact": None}
                if not any(x.get("name") == player_name for x in matched[bucket]):
                    matched[bucket].append(entry)
                matched["dataCoverage"]["injuries"] = True

    # Fetch last-five form for teams in upcoming displayed fixtures, within remaining budget.
    upcoming_team_ids = set()
    for match in matches:
        if match["status"] in ("SCHEDULED", "TIMED"):
            upcoming_team_ids.update([match["homeId"], match["awayId"]])

    for team_id in sorted(upcoming_team_ids):
        if REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
            break
        af_team_id = af_team_map.get(str(team_id))
        if not af_team_id:
            continue
        payload = af_get(f"/fixtures?team={af_team_id}&last=5")
        if not payload or not isinstance(payload.get("response"), list):
            continue

        completed = []
        for fixture in payload["response"]:
            fixture_info = fixture.get("fixture") or {}
            status = ((fixture_info.get("status") or {}).get("short")) or ""
            if status not in ("FT", "AET", "PEN"):
                continue
            sides = fixture.get("teams") or {}
            goals = fixture.get("goals") or {}
            home, away = sides.get("home") or {}, sides.get("away") or {}
            hg, ag = goals.get("home"), goals.get("away")
            if hg is None or ag is None:
                continue
            is_home = str(home.get("id")) == str(af_team_id)
            mine, theirs = (hg, ag) if is_home else (ag, hg)
            result = "W" if mine > theirs else "L" if mine < theirs else "D"
            completed.append((parse_iso_dt(fixture_info.get("date")), result, "Home" if is_home else "Away"))

        completed.sort(key=lambda x: x[0])
        if completed:
            team = teams_map[str(team_id)]
            team["last5"] = [x[1] for x in completed[-5:]]
            team["homeLast5"] = [x[1] for x in completed if x[2] == "Home"][-5:]
            team["awayLast5"] = [x[1] for x in completed if x[2] == "Away"][-5:]
            team["dataCoverage"]["recentResults"] = True
            team["dataCoverage"]["homeAwayForm"] = True


def main():
    now = datetime.now(timezone.utc)
    teams_map = {}

    if not FD_API_KEY:
        print("WARNING: FOOTBALL_DATA_API_KEY is not configured.")

    competitions = discover_competitions() if FD_API_KEY else [
        {"code": code, "name": code, "type": "CUP" if code == "CL" else "LEAGUE"}
        for code in PREFERRED_COMPETITIONS
    ]
    print("Competitions selected:", ", ".join(x["code"] for x in competitions))

    if FD_API_KEY:
        collect_standings(competitions, teams_map)
    matches, history_from, future_to = collect_matches(competitions, teams_map, now)

    # Keep recent completed games for context, plus all upcoming games in the requested window.
    display_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    display_matches = [
        match for match in matches
        if (match.get("utcDate") or "")[:10] >= display_from
    ]
    display_matches.sort(key=lambda x: parse_iso_dt(x.get("utcDate")))

    enrich_with_api_football(teams_map, display_matches, now)

    # Ensure no internal provider identifiers leak into the public JSON.
    for team in teams_map.values():
        team.pop("_af_id", None)

    coverage = {
        "competitionsDiscovered": len(competitions),
        "competitions": [x["code"] for x in competitions],
        "teams": len(teams_map),
        "matchesInDisplayWindow": len(display_matches),
        "teamsWithStandings": sum(1 for t in teams_map.values() if t["dataCoverage"]["standings"]),
        "teamsWithRecentResults": sum(1 for t in teams_map.values() if t["dataCoverage"]["recentResults"]),
        "teamsWithHomeAwayForm": sum(1 for t in teams_map.values() if t["dataCoverage"]["homeAwayForm"]),
        "teamsWithInjuryData": sum(1 for t in teams_map.values() if t["dataCoverage"]["injuries"]),
    }

    output = {
        "schemaVersion": 2,
        "updatedAt": now.isoformat(),
        "dateRange": {"historyFrom": history_from, "from": display_from, "to": future_to},
        "sources": {
            "footballData": {
                "enabled": bool(FD_API_KEY),
                "requests": REQUEST_STATS["footballData"],
            },
            "apiFootball": {
                "enabled": bool(AF_API_KEY),
                "requests": REQUEST_STATS["apiFootball"],
                "configuredLeagueIds": AF_LEAGUES,
                "requestBudgetPerRun": AF_MAX_REQUESTS,
            },
        },
        "coverage": coverage,
        "sourceErrors": SOURCE_ERRORS[:20],
        "teams": teams_map,
        "matches": display_matches,
    }

    with open("data.json", "w", encoding="utf-8") as output_file:
        json.dump(output, output_file, ensure_ascii=False, indent=2)

    print(
        f"Saved {len(display_matches)} matches, {len(teams_map)} teams; "
        f"FD requests={REQUEST_STATS['footballData']['calls']}, "
        f"AF requests={REQUEST_STATS['apiFootball']['calls']}"
    )


if __name__ == "__main__":
    main()
