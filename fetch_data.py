import json
import os
import re
import time
import hashlib
import unicodedata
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
PREFERRED_COMPETITIONS = ["PL", "PD", "CDR", "BL1", "SA", "FL1", "CL"]
FD_MAX_COMPETITIONS = max(1, int(os.environ.get("FD_MAX_COMPETITIONS", "12")))
H2H_CACHE_DAYS = max(1, int(os.environ.get("H2H_CACHE_DAYS", "7")))
H2H_MAX_REQUESTS = max(0, int(os.environ.get("H2H_MAX_REQUESTS_PER_RUN", "8")))
FD_HISTORY_DAYS = max(30, int(os.environ.get("FD_HISTORY_DAYS", "365")) )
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
    """Normalize spelling conservatively and apply only explicit, reviewed aliases."""
    value = (name or "").lower().replace("&", " and ")
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"\b(fc|cf|afc|sc|club)\b", " ", value)
    value = re.sub(r"[^a-z0-9]", "", value)
    aliases = {
        "mancity": "manchestercity",
        "manutd": "manchesterunited",
        "manunited": "manchesterunited",
        "spurs": "tottenhamhotspur",
        "wolves": "wolverhamptonwanderers",
        "psg": "parissaintgermain",
        "inter": "intermilan",
        "acmilan": "milan",
        "atletico": "atleticodemadrid",
        "athleticbilbao": "athleticclub",
        "sportingcp": "sportingclubdeportugal",
        "bayern": "bayernmunich",
        "rbleipzig": "rasenballsportleipzig",
        "monchengladbach": "borussiamonchengladbach",
        # Explicit aliases for the LaLiga fixture clubs in football-data.org.
        "racingsantander": "santander",
        "racingdesantander": "santander",
        "deportivolacoruna": "deportivo",
        "deportivodelacoruna": "deportivo",
        "deportivocoruna": "deportivo",
        "rcdeportivo": "deportivo",
        "rcdeportivodelacoruna": "deportivo",
    }
    return aliases.get(value, value)


def build_team_name_index(teams_map):
    index = {}
    for team in teams_map.values():
        for candidate in (team.get("name"), team.get("shortName")):
            key = normalize_team_name(candidate)
            if key:
                index.setdefault(key, []).append(team)
    return index


def find_team_match(name, teams_map, name_index=None):
    """Only accept a unique exact/explicit-alias match; ambiguous names are rejected."""
    key = normalize_team_name(name)
    if not key:
        return None
    index = name_index if name_index is not None else build_team_name_index(teams_map)
    matches = {str(x["id"]): x for x in index.get(key, [])}
    return next(iter(matches.values())) if len(matches) == 1 else None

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
        "injuryLookup": "not_checked",
        "injuryCheckedAt": None,        "dataCoverage": {            "standings": False,
            "recentResults": False,
            "homeAwayForm": False,
            "injuries": False,
            "injuriesChecked": False,
            "h2h": False,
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
        elif code == "CDR":
            # Try Copa del Rey directly even when the token's /competitions
            # catalogue omits it; the matches endpoint will report access errors.
            ordered.append({
                "code": "CDR",
                "name": "Copa del Rey",
                "type": "CUP",
                "area": "Spain",
            })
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
                standing_record = {
                    "competitionCode": code,
                    "competitionName": comp_name,
                    "rank": row.get("position"),
                    "points": row.get("points"),
                    "played": played,
                    "gfAvg": round(gf / played, 2) if played and isinstance(gf, (int, float)) else None,
                    "gaAvg": round(ga / played, 2) if played and isinstance(ga, (int, float)) else None,
                }
                item.setdefault("standingsByCompetition", {})[code] = standing_record
                # Keep primary team statistics domestic-league-only.
                if comp.get("type") == "LEAGUE":
                    item.update({
                        "leagueCode": code,
                        "leagueName": comp_name,
                        "leagueRank": standing_record["rank"],
                        "leaguePoints": standing_record["points"],
                        "played": played,
                        "gfAvg": standing_record["gfAvg"],
                        "gaAvg": standing_record["gaAvg"],
                    })
                    item["dataCoverage"]["standings"] = True



def preserve_previous_finished_result(match, previous_matches):
    """Keep a previously provider-confirmed final score if a later full sync regresses it."""
    previous = (previous_matches or {}).get(str(match.get("id")))
    if not isinstance(previous, dict) or previous.get("status") != "FINISHED":
        return False
    old_score = previous.get("score") or {}
    old_home, old_away = old_score.get("home"), old_score.get("away")
    if not isinstance(old_home, int) or not isinstance(old_away, int):
        return False

    current_score = match.get("score") or {}
    current_home, current_away = current_score.get("home"), current_score.get("away")
    if match.get("status") == "FINISHED" and isinstance(current_home, int) and isinstance(current_away, int):
        return False

    match["status"] = "FINISHED"
    match["score"] = {"home": old_home, "away": old_away}
    for key in ("resultUpdatedAt", "resultSource"):
        if previous.get(key):
            match[key] = previous[key]
    match["resultPreservedFromPreviousSync"] = True
    return True


def collect_matches(competitions, teams_map, now, previous_data=None):
    start_date = (now - timedelta(days=FD_HISTORY_DAYS)).strftime("%Y-%m-%d")
    end_date = (now + timedelta(days=FD_FUTURE_DAYS)).strftime("%Y-%m-%d")
    matches = []
    seen_ids = set()
    results_by_team = {}
    results_by_team_comp = {}
    schedule_by_team = {}
    previous_matches = {
        str(m.get("id")): m for m in (previous_data or {}).get("matches", [])
        if isinstance(m, dict) and m.get("id")
    }

    for comp in competitions:
        code = comp["code"]
        payload = fd_get(
            f"/competitions/{code}/matches?{urlencode({'dateFrom': start_date, 'dateTo': end_date})}"
        )
        if not payload or not isinstance(payload.get("matches"), list):
            continue
        comp_name = (payload.get("competition") or {}).get("name") or comp["name"]
        is_cup = (comp.get("type") == "CUP") or code in ("CL", "CDR")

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
                "stage": match.get("stage"),
                "matchday": match.get("matchday"),
                "homeId": home_id,
                "home": home_name,
                "awayId": away_id,
                "away": away_name,
                "score": full_time,
            }
            preserve_previous_finished_result(item, previous_matches)
            # Downstream form/H2H calculations must use the preserved final status and score.
            status = item["status"]
            full_time = item.get("score") or {}
            home_goals, away_goals = full_time.get("home"), full_time.get("away")
            matches.append(item)
            seen_ids.add(mid)

            dt = parse_iso_dt(utc_date)
            if status == "FINISHED" and home_goals is not None and away_goals is not None:
                h_result = "W" if home_goals > away_goals else "L" if home_goals < away_goals else "D"
                a_result = "W" if away_goals > home_goals else "L" if away_goals < home_goals else "D"
                results_by_team.setdefault(home_id, []).append((dt, h_result, "Home", mid, away_id))
                results_by_team.setdefault(away_id, []).append((dt, a_result, "Away", mid, home_id))
                results_by_team_comp.setdefault(home_id, {}).setdefault(code, []).append((dt, h_result, "Home"))
                results_by_team_comp.setdefault(away_id, {}).setdefault(code, []).append((dt, a_result, "Away"))

            if status in ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED") and dt >= now:
                schedule_by_team.setdefault(home_id, []).append((dt, utc_date, mid, away_name, comp_name, "Home"))
                schedule_by_team.setdefault(away_id, []).append((dt, utc_date, mid, home_name, comp_name, "Away"))

    matches_by_id = {str(match["id"]): match for match in matches}

    def result_detail(team_id, row):
        match = matches_by_id.get(str(row[3]))
        if not match:
            return None
        is_home = str(match.get("homeId")) == str(team_id)
        score = match.get("score") or {}
        goals_for = score.get("home") if is_home else score.get("away")
        goals_against = score.get("away") if is_home else score.get("home")
        return {
            "date": (match.get("utcDate") or "")[:10],
            "result": row[1],
            "venue": row[2],
            "opponent": match.get("away") if is_home else match.get("home"),
            "opponentId": row[4],
            "competition": match.get("competition"),
            "competitionCode": match.get("competitionCode"),
            "score": score,
            "goalsFor": goals_for,
            "goalsAgainst": goals_against,
            "matchId": str(match.get("id")),
        }

    for tid, team in teams_map.items():
        rows = sorted(results_by_team.get(tid, []), key=lambda x: x[0])
        home_rows = [r for r in rows if r[2] == "Home"]
        away_rows = [r for r in rows if r[2] == "Away"]
        team["last5"] = [r[1] for r in rows[-5:]]
        team["homeLast5"] = [r[1] for r in home_rows[-5:]]
        team["awayLast5"] = [r[1] for r in away_rows[-5:]]
        team["last5Details"] = [d for d in (result_detail(tid, r) for r in rows[-5:]) if d]
        team["homeLast5Details"] = [d for d in (result_detail(tid, r) for r in home_rows[-5:]) if d]
        team["awayLast5Details"] = [d for d in (result_detail(tid, r) for r in away_rows[-5:]) if d]
        team["last5ByCompetition"] = {}
        team["homeLast5ByCompetition"] = {}
        team["awayLast5ByCompetition"] = {}
        for comp_code, comp_rows in results_by_team_comp.get(tid, {}).items():
            comp_rows.sort(key=lambda x: x[0])
            team["last5ByCompetition"][comp_code] = [r[1] for r in comp_rows[-5:]]
            team["homeLast5ByCompetition"][comp_code] = [r[1] for r in comp_rows if r[2] == "Home"][-5:]
            team["awayLast5ByCompetition"][comp_code] = [r[1] for r in comp_rows if r[2] == "Away"][-5:]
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
        local_h2h = h2h_by_pair.get(pair, [])[:5]
        match["h2hRecent"] = local_h2h
        match["dataCoverage"] = match.get("dataCoverage") or {}
        match["dataCoverage"]["h2h"] = bool(local_h2h)
        if local_h2h:
            match["h2hSource"] = "football-data.org-history"
            match["h2hStatus"] = "found_local_history"
        else:
            match["h2hStatus"] = "not_found_in_available_window"

    return matches, start_date, end_date


def provider_error_summary(payload):
    errors = (payload or {}).get("errors") or {}
    if isinstance(errors, dict):
        return {str(key): str(value)[:180] for key, value in errors.items()}
    if isinstance(errors, list):
        return [str(value)[:180] for value in errors[:10]]
    return str(errors)[:500] if errors else {}


def enrich_with_api_football(teams_map, matches, now, previous_data=None):
    if not AF_API_KEY or AF_MAX_REQUESTS <= 0:
        print("API-Football enrichment disabled (missing key or zero request budget).")
        return

    season = now.year if now.month >= 7 else now.year - 1
    # The configured free API-Football plan only exposes seasons through 2024.
    # Use that supported season solely to map stable team IDs for H2H lookups.
    # Injury lookups must continue using the current season so stale records are
    # never presented as current injuries or suspensions.
    team_mapping_season = max(2022, min(2024, int(os.environ.get("AF_TEAM_MAPPING_SEASON", "2024"))))
    name_index = build_team_name_index(teams_map)
    af_team_map = {}
    af_team_leagues = {}
    league_team_ids = {}
    af_diagnostics = {
        "teamLookups": {},
        "injuryLookups": {},
        "teamMappingSeason": team_mapping_season,
        "injurySeason": season,
    }
    previous_matches = {
        str(m.get("id")): m for m in (previous_data or {}).get("matches", [])
        if m.get("id")
    }

    # Map provider team IDs using explicit aliases and unique exact names.
    for league_id in AF_LEAGUES:
        if REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
            break
        teams_payload = af_get(f"/teams?league={league_id}&season={team_mapping_season}")
        if teams_payload and isinstance(teams_payload.get("response"), list):
            league_team_ids[league_id] = set()
            provider_errors = provider_error_summary(teams_payload)
            af_diagnostics["teamLookups"][str(league_id)] = {
                "providerTeams": len(teams_payload["response"]),
                "matchedTeams": 0,
                "providerResults": teams_payload.get("results"),
                "providerErrors": provider_errors,
                "status": "provider_error" if provider_errors else ("empty_response" if not teams_payload["response"] else "ok"),
            }
            for row in teams_payload["response"]:
                info = row.get("team") or {}
                af_id = info.get("id")
                matched = find_team_match(info.get("name"), teams_map, name_index)
                if af_id and matched:
                    tid = str(matched["id"])
                    af_team_map[tid] = af_id
                    af_team_leagues.setdefault(tid, set()).add(league_id)
                    league_team_ids[league_id].add(tid)
                    af_diagnostics["teamLookups"][str(league_id)]["matchedTeams"] += 1
        elif teams_payload is not None:
            af_diagnostics["teamLookups"][str(league_id)] = {"providerTeams": None, "matchedTeams": 0, "invalidResponse": True}

    # Injury endpoint returns both injured and suspended / questionable players.
    # Track a successful empty response separately from an unsupported/failed lookup.
    for league_id in AF_LEAGUES:
        if REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
            break
        payload = af_get(f"/injuries?league={league_id}&season={season}")
        if payload is None:
            continue
        rows = payload.get("response")
        provider_errors = provider_error_summary(payload)
        if not isinstance(rows, list):
            af_diagnostics["injuryLookups"][str(league_id)] = {
                "validResponse": False,
                "matchedTeams": len(league_team_ids.get(league_id, set())),
                "providerResults": payload.get("results"),
                "providerErrors": provider_errors,
                "status": "invalid_response",
            }
            continue
        af_diagnostics["injuryLookups"][str(league_id)] = {
            "validResponse": not bool(provider_errors),
            "providerRecords": len(rows),
            "matchedTeams": len(league_team_ids.get(league_id, set())),
            "providerResults": payload.get("results"),
            "providerErrors": provider_errors,
            "status": "provider_error" if provider_errors else ("empty_response" if not rows else "ok"),
        }
        if provider_errors:
            continue
        for tid in league_team_ids.get(league_id, set()):
            team = teams_map[tid]
            team["injuryLookup"] = "checked_empty"
            team["injuryCheckedAt"] = now.isoformat()
            team["dataCoverage"]["injuriesChecked"] = True

        for row in rows:
            team_info = row.get("team") or {}
            player = row.get("player") or {}
            matched = find_team_match(team_info.get("name"), teams_map, name_index)
            if not matched or not player.get("name"):
                continue
            tid = str(matched["id"])
            if tid not in league_team_ids.get(league_id, set()):
                continue
            reason = player.get("reason") or player.get("type") or "Unavailable"
            lower_reason = reason.lower()
            is_suspension = any(word in lower_reason for word in ("suspend", "suspended", "ban", "red card"))
            bucket = "suspensions" if is_suspension else "injuries"
            entry = {
                "name": player["name"],
                "reason": reason,
                "type": player.get("type"),
                "status": player.get("type") or "Unavailable",
                "impact": None,
            }
            if not any(x.get("name") == player["name"] for x in matched[bucket]):
                matched[bucket].append(entry)
            matched["injuryLookup"] = "checked_with_records"
            matched["dataCoverage"]["injuries"] = True
    # H2H is queried per upcoming fixture, with a strict per-run sub-budget.
    # Reuse previous H2H records for seven days to avoid repeatedly spending requests.
    h2h_used = 0
    upcoming = sorted(
        [m for m in matches if m.get("status") in ("SCHEDULED", "TIMED")],
        key=lambda m: parse_iso_dt(m.get("utcDate")),
    )
    for match in upcoming:
        old = previous_matches.get(str(match.get("id")), {})
        old_h2h = old.get("h2hRecent") or []
        old_checked = parse_iso_dt(old.get("h2hCheckedAt"))
        if old.get("h2hCheckedAt") and old_checked > now - timedelta(days=H2H_CACHE_DAYS):
            match["h2hRecent"] = old_h2h[:5]
            match["h2hCheckedAt"] = old.get("h2hCheckedAt")
            match["h2hSource"] = old.get("h2hSource", "cache")
            match["h2hStatus"] = old.get("h2hStatus", "cached")
            match["dataCoverage"] = match.get("dataCoverage") or {}
            match["dataCoverage"]["h2h"] = bool(old_h2h)
            continue

        home_af = af_team_map.get(str(match.get("homeId")))
        away_af = af_team_map.get(str(match.get("awayId")))
        if not home_af or not away_af:
            # Keep verified H2H already assembled from football-data.org history.
            # A missing API-Football team mapping must not hide existing records.
            match["dataCoverage"] = match.get("dataCoverage") or {}
            has_local_h2h = bool(match.get("h2hRecent"))
            match["dataCoverage"]["h2h"] = has_local_h2h
            if has_local_h2h:
                match["h2hStatus"] = "found_local_history"
                match["h2hSource"] = match.get("h2hSource") or "football-data.org-history"
            else:
                match["h2hStatus"] = "team_mapping_unavailable"
            continue
        if h2h_used >= H2H_MAX_REQUESTS or REQUEST_STATS["apiFootball"]["calls"] >= AF_MAX_REQUESTS:
            match["h2hStatus"] = "request_budget_deferred"
            continue

        match["h2hAttemptedAt"] = now.isoformat()
        payload = af_get(f"/fixtures/headtohead?h2h={home_af}-{away_af}&last=5")
        h2h_used += 1
        if payload is None:
            # Preserve local H2H if the optional API-Football request fails.
            match["dataCoverage"] = match.get("dataCoverage") or {}
            has_local_h2h = bool(match.get("h2hRecent"))
            match["dataCoverage"]["h2h"] = has_local_h2h
            match["h2hProviderStatus"] = "provider_error"
            if has_local_h2h:
                match["h2hStatus"] = "found_local_history"
                match["h2hSource"] = match.get("h2hSource") or "football-data.org-history"
            else:
                match["h2hStatus"] = "provider_error"
            continue
        response = payload.get("response")
        if not isinstance(response, list):
            match["h2hStatus"] = "invalid_provider_response"
            continue
        match["h2hCheckedAt"] = now.isoformat()

        records = []
        for fixture in response:
            fixture_info = fixture.get("fixture") or {}
            status = ((fixture_info.get("status") or {}).get("short")) or ""
            if status not in ("FT", "AET", "PEN"):
                continue
            sides = fixture.get("teams") or {}
            goals = fixture.get("goals") or {}
            home = sides.get("home") or {}
            away = sides.get("away") or {}
            hg, ag = goals.get("home"), goals.get("away")
            if hg is None or ag is None:
                continue
            records.append({
                "date": fixture_info.get("date"),
                "home": home.get("name"),
                "away": away.get("name"),
                "score": {"home": hg, "away": ag},
                "competition": ((fixture.get("league") or {}).get("name")),
            })
        records.sort(key=lambda x: parse_iso_dt(x.get("date")), reverse=True)
        local_h2h = (match.get("h2hRecent") or [])[:5]
        # Combine verified provider records with local history when the provider
        # returns fewer than five. Deduplicate exact fixture records and retain
        # only the five most recent; never manufacture missing meetings.
        if records:
            combined = []
            seen = set()
            for row in records + local_h2h:
                score = row.get("score") or {}
                key = (
                    str(row.get("date") or "")[:10],
                    str(row.get("home") or "").strip().casefold(),
                    str(row.get("away") or "").strip().casefold(),
                    score.get("home"),
                    score.get("away"),
                )
                if key in seen:
                    continue
                seen.add(key)
                combined.append(row)
            combined.sort(key=lambda x: parse_iso_dt(x.get("date")), reverse=True)
            match["h2hRecent"] = combined[:5]
            match["h2hSource"] = (
                "api-football+football-data.org-history"
                if len(combined) > len(records)
                else "api-football"
            )
            match["h2hStatus"] = "found"
        elif local_h2h:
            match["h2hRecent"] = local_h2h
            match["h2hSource"] = match.get("h2hSource") or "football-data.org-history"
            match["h2hStatus"] = "found_local_history"
        else:
            match["h2hRecent"] = []
            match["h2hSource"] = "api-football"
            match["h2hStatus"] = "checked_no_history"
        match["dataCoverage"] = match.get("dataCoverage") or {}
        match["dataCoverage"]["h2h"] = bool(match.get("h2hRecent"))

    REQUEST_STATS["apiFootball"]["diagnostics"] = af_diagnostics
    print(
        f"API-Football enrichment: team mappings={len(af_team_map)}, "
        f"H2H calls={h2h_used}, injury leagues checked="
        f"{sum(1 for t in teams_map.values() if t['dataCoverage']['injuriesChecked'])}"
    )


def poisson_probability(lam, goals):
    """Poisson probability mass for a non-negative goal count."""
    import math
    if lam < 0 or goals < 0:
        return 0.0
    return (lam ** goals) * math.exp(-lam) / math.factorial(goals)


def prediction_data_quality(match, teams_map):
    """Require verified scoring data from the exact competition being predicted."""
    code = str(match.get("competitionCode") or "")
    is_cup = match.get("type") == "Cup"
    minimum_played = 3 if is_cup else 5
    missing = []
    profiles = {}

    if not code:
        missing.append("competition_code")

    for side, team_id in (("home", match.get("homeId")), ("away", match.get("awayId"))):
        team = teams_map.get(str(team_id), {})
        profile = (team.get("standingsByCompetition") or {}).get(code)
        if not profile and str(team.get("leagueCode") or "") == code:
            profile = team
        if not isinstance(profile, dict):
            missing.append(f"{side}_competition_stats")
            continue

        try:
            played = int(profile.get("played") or 0)
            gf_avg = float(profile.get("gfAvg"))
            ga_avg = float(profile.get("gaAvg"))
        except (TypeError, ValueError):
            missing.append(f"{side}_competition_stats")
            continue

        import math
        if played < minimum_played:
            missing.append(f"{side}_competition_sample")
        if not all(math.isfinite(value) and value >= 0 for value in (gf_avg, ga_avg)):
            missing.append(f"{side}_competition_goal_rates")
        profiles[side] = {"played": played, "gfAvg": gf_avg, "gaAvg": ga_avg}

    return {
        "status": "verified" if not missing else "unavailable",
        "competitionCode": code or None,
        "minimumPlayed": minimum_played,
        "homePlayed": profiles.get("home", {}).get("played", 0),
        "awayPlayed": profiles.get("away", {}).get("played", 0),
        "missingFields": missing,
        "reason": None if not missing else "Insufficient verified data for this competition.",
    }


def _recent_goal_rates(team, venue_key, competition_code):
    """Return recent goals rates only from the same competition as the fixture."""
    rows = team.get(venue_key) or []
    valid = [
        row for row in rows
        if isinstance(row, dict)
        and str(row.get("competitionCode") or "") == str(competition_code)
        and isinstance(row.get("goalsFor"), (int, float))
        and isinstance(row.get("goalsAgainst"), (int, float))
    ][-5:]
    if not valid:
        return None
    weights = list(range(1, len(valid) + 1))
    total_weight = sum(weights)
    gf = sum(row["goalsFor"] * weight for row, weight in zip(valid, weights)) / total_weight
    ga = sum(row["goalsAgainst"] * weight for row, weight in zip(valid, weights)) / total_weight
    return gf, ga, len(valid)


def _blend_rate(season_rate, recent_rate, recent_weight=0.30):
    if recent_rate is None:
        return season_rate
    sample_count = recent_rate[2]
    # Reduce the recent-form influence when the sample is incomplete.
    weight = recent_weight * min(1.0, sample_count / 5.0)
    return season_rate * (1.0 - weight) + recent_rate[0] * weight


def build_prediction_snapshot(match, teams_map, created_at):
    """Build a form-aware Poisson snapshot from season and recent venue form.

    This is a model estimate, not provider xG. Recent form has deliberately
    limited weight so five matches cannot overwhelm the season sample.
    """
    quality = prediction_data_quality(match, teams_map)
    if quality["status"] != "verified":
        return None

    home = teams_map.get(str(match.get("homeId")), {})
    away = teams_map.get(str(match.get("awayId")), {})
    code = str(match.get("competitionCode") or "")
    home_profile = (home.get("standingsByCompetition") or {}).get(code) or home
    away_profile = (away.get("standingsByCompetition") or {}).get(code) or away
    hgf, hga = float(home_profile["gfAvg"]), float(home_profile["gaAvg"])
    agf, aga = float(away_profile["gfAvg"]), float(away_profile["gaAvg"])

    # Recent venue form is blended only when it belongs to this exact competition.
    home_recent = _recent_goal_rates(home, "homeLast5Details", code) or _recent_goal_rates(home, "last5Details", code)
    away_recent = _recent_goal_rates(away, "awayLast5Details", code) or _recent_goal_rates(away, "last5Details", code)
    home_attack = _blend_rate(hgf, home_recent)
    home_defence = _blend_rate(hga, (home_recent[1], home_recent[0], home_recent[2]) if home_recent else None)
    away_attack = _blend_rate(agf, away_recent)
    away_defence = _blend_rate(aga, (away_recent[1], away_recent[0], away_recent[2]) if away_recent else None)

    # Keep a modest home advantage, while allowing verified recent venue form to matter.
    lam_home = max(0.15, (home_attack + away_defence) / 2 * 1.08)
    lam_away = max(0.15, (away_attack + home_defence) / 2 * 0.96)

    home_win = draw = away_win = over15 = over25 = over35 = btts = 0.0
    best = {"home": 0, "away": 0, "probability": -1.0}
    score_grid = []
    for hg in range(10):
        for ag in range(10):
            probability = poisson_probability(lam_home, hg) * poisson_probability(lam_away, ag)
            score_grid.append((probability, hg, ag))
            if hg > ag:
                home_win += probability
            elif hg == ag:
                draw += probability
            else:
                away_win += probability
            if hg + ag >= 2:
                over15 += probability
            if hg + ag >= 3:
                over25 += probability
            if hg + ag >= 4:
                over35 += probability
            if hg > 0 and ag > 0:
                btts += probability
            if probability > best["probability"]:
                best = {"home": hg, "away": ag, "probability": probability}

    total = home_win + draw + away_win
    if total <= 0:
        return None
    # Choose the most likely 1X2 result, then the top scoreline within it.
    result_probabilities = {"H": home_win, "D": draw, "A": away_win}
    predicted_result = max(result_probabilities, key=result_probabilities.get)
    def score_result(home_goals, away_goals):
        return "H" if home_goals > away_goals else "A" if home_goals < away_goals else "D"
    compatible_scores = [row for row in score_grid if score_result(row[1], row[2]) == predicted_result]
    selected_score = max(compatible_scores, key=lambda row: row[0]) if compatible_scores else (best["probability"], best["home"], best["away"])
    # Grid probabilities are normalized to account for the tiny truncated tail.
    scale = 100.0 / total
    return {
        "createdAt": created_at,
        "model": "competition-gated-poisson-v4-1x2",
        "predictedResult": predicted_result,
        "score": {"home": selected_score[1], "away": selected_score[2]},
        "probabilities": {
            "home": round(home_win * scale, 3),
            "draw": round(draw * scale, 3),
            "away": round(away_win * scale, 3),
            "over15": round(over15 * scale, 3),
            "over25": round(over25 * scale, 3),
            "over35": round(over35 * scale, 3),            "btts": round(btts * scale, 3),
        },
        "modelExpectedGoals": {"home": round(lam_home, 3), "away": round(lam_away, 3)},
        "modelInputs": {
            "seasonGoalsPerMatch": {"homeFor": hgf, "homeAgainst": hga, "awayFor": agf, "awayAgainst": aga},
            "recentVenueMatchesUsed": {
                "home": home_recent[2] if home_recent else 0,
                "away": away_recent[2] if away_recent else 0,
            },
            "recentFormWeight": 0.30,
            "dataQuality": quality,
            "realXG": "unavailable",
        },
    }

def finalize_prediction_history(display_matches, previous_data, teams_map, now):
    previous_by_id = {
        str(m.get("id")): m for m in (previous_data or {}).get("matches", [])
        if m.get("id")
    }
    history_by_id = {
        str(item.get("matchId")): item
        for item in (previous_data or {}).get("predictionHistory", [])
        if item.get("matchId")
    }

    for match in display_matches:
        mid = str(match.get("id") or "")
        old = previous_by_id.get(mid, {})
        prediction = old.get("prediction") or history_by_id.get(mid, {}).get("prediction")
        is_upcoming = match.get("status") in ("SCHEDULED", "TIMED")
        model_is_outdated = bool(prediction) and prediction.get("model") != "competition-gated-poisson-v4-1x2"
        if is_upcoming:
            # Every upcoming fixture must pass the competition-specific data gate,
            # including fixtures that already have an older saved prediction.
            quality = prediction_data_quality(match, teams_map)
            if quality["status"] != "verified":
                prediction = None
                match.pop("prediction", None)
                match["predictionUnavailable"] = quality
            elif not prediction or model_is_outdated:
                prediction = build_prediction_snapshot(match, teams_map, now.isoformat())
                if prediction:
                    match["prediction"] = prediction
                    match.pop("predictionUnavailable", None)
                else:
                    match.pop("prediction", None)
                    match["predictionUnavailable"] = quality
            else:
                match["prediction"] = prediction
                match.pop("predictionUnavailable", None)
        elif prediction:
            # In-play and finished fixtures retain their immutable pre-match snapshot.
            match["prediction"] = prediction
        elif match.get("status") not in ("FINISHED", "CANCELLED", "POSTPONED", "SUSPENDED", "IN_PLAY", "PAUSED"):
            prediction = build_prediction_snapshot(match, teams_map, now.isoformat())
            if prediction:
                match["prediction"] = prediction

        if match.get("status") == "FINISHED" and prediction:
            score = match.get("score") or {}
            actual_home, actual_away = score.get("home"), score.get("away")
            if actual_home is None or actual_away is None:
                continue
            predicted = prediction.get("score") or {}
            exact = predicted.get("home") == actual_home and predicted.get("away") == actual_away
            predicted_result = prediction.get("predictedResult") or ("H" if predicted.get("home", 0) > predicted.get("away", 0) else "A" if predicted.get("home", 0) < predicted.get("away", 0) else "D")
            actual_result = "H" if actual_home > actual_away else "A" if actual_home < actual_away else "D"
            result_correct = predicted_result == actual_result
            existing_grade = history_by_id.get(mid, {})
            actual_score = {"home": actual_home, "away": actual_away}
            grade_is_unchanged = (
                existing_grade.get("actualScore") == actual_score
                and existing_grade.get("prediction") == prediction
                and existing_grade.get("predictorScore") == (100 if result_correct else 0)
            )
            history_by_id[mid] = {
                "matchId": mid,                "utcDate": match.get("utcDate"),
                "competition": match.get("competition"),
                "home": match.get("home"),
                "away": match.get("away"),
                "prediction": prediction,
                "predictedResult": predicted_result,
                "actualResult": actual_result,
                "actualScore": actual_score,
                "predictorScore": 100 if result_correct else 0,
                "exactScore": exact,
                "resultCorrect": result_correct,
                "gradedAt": existing_grade.get("gradedAt") if grade_is_unchanged else now.isoformat(),
            }

    # Re-grade retained history using 1X2 only; preserve the original frozen prediction.
    for item in history_by_id.values():
        prediction = item.get("prediction") or {}
        predicted_score = prediction.get("score") or {}
        actual_score = item.get("actualScore") or {}
        ph, pa = predicted_score.get("home"), predicted_score.get("away")
        ah, aa = actual_score.get("home"), actual_score.get("away")
        if all(isinstance(value, (int, float)) for value in (ph, pa, ah, aa)):
            predicted_result = prediction.get("predictedResult") or ("H" if ph > pa else "A" if ph < pa else "D")
            actual_result = "H" if ah > aa else "A" if ah < aa else "D"
            item["predictedResult"] = predicted_result
            item["actualResult"] = actual_result
            item["resultCorrect"] = predicted_result == actual_result
            item["exactScore"] = ph == ah and pa == aa
            item["predictorScore"] = 100 if item["resultCorrect"] else 0

    return sorted(history_by_id.values(), key=lambda x: parse_iso_dt(x.get("utcDate")), reverse=True)

def apply_match_result_refresh(previous_data, payload, now):
    """Apply provider-confirmed status/final scores to already-known fixtures.

    This deliberately does not rebuild fixtures, team form, standings or
    provider enrichments. It preserves the frozen pre-match prediction and
    grades it only when a FINISHED fixture has a complete full-time score.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise ValueError("Malformed football-data.org matches response")

    data = previous_data if isinstance(previous_data, dict) else {}
    matches = data.get("matches")
    if not isinstance(matches, list):
        matches = []
        data["matches"] = matches
    teams = data.get("teams") if isinstance(data.get("teams"), dict) else {}
    known = {str(item.get("id")): item for item in matches if isinstance(item, dict) and item.get("id")}
    updated = 0

    for provider_match in payload["matches"]:
        if not isinstance(provider_match, dict):
            continue
        match_id = str(provider_match.get("id") or "")
        current = known.get(match_id)
        if not current:
            continue

        status = provider_match.get("status")
        score = provider_match.get("score") or {}
        full_time = score.get("fullTime") or {}
        home_goals, away_goals = full_time.get("home"), full_time.get("away")

        # Do not mark a fixture FINISHED until both final scores are present.
        if status == "FINISHED" and (
            not isinstance(home_goals, int) or not isinstance(away_goals, int)
        ):
            continue

        changed = False
        if status and current.get("status") != status:
            current["status"] = status
            changed = True

        if isinstance(home_goals, int) and isinstance(away_goals, int):
            final_score = {"home": home_goals, "away": away_goals}
            if current.get("score") != final_score:
                current["score"] = final_score
                changed = True

        if changed:
            current["resultUpdatedAt"] = now.isoformat()
            current["resultSource"] = "football-data.org"
            updated += 1

    old_history = data.get("predictionHistory") if isinstance(data.get("predictionHistory"), list) else []
    history = finalize_prediction_history(matches, data, teams, now)
    history_changed = history != old_history
    data["predictionHistory"] = history

    # Avoid rewriting data.json on every poll when the provider has no new result.
    if updated or history_changed:
        data["updatedAt"] = now.isoformat()
        data["resultRefresh"] = {
            "checkedAt": now.isoformat(),
            "provider": "football-data.org",
            "providerFixturesReturned": len(payload["matches"]),
            "knownFixturesUpdated": updated,
            "mode": "results_only",
        }
    return data, updated


def refresh_results_only():
    """One-request result refresh for already published fixtures."""
    now = datetime.now(timezone.utc)
    try:
        with open("data.json", "r", encoding="utf-8") as previous_file:
            previous_data = json.load(previous_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot load existing data.json: {exc}") from exc

    if not FD_API_KEY:
        raise RuntimeError("FOOTBALL_DATA_API_KEY is not configured; refusing to overwrite data")

    date_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    date_to = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    payload = fd_get(f"/matches?{urlencode({'dateFrom': date_from, 'dateTo': date_to})}")
    if payload is None:
        raise RuntimeError("football-data.org result refresh request failed; existing data.json kept")

    updated_data, updated_count = apply_match_result_refresh(previous_data, payload, now)
    sources = updated_data.setdefault("sources", {})
    fd_source = sources.setdefault("footballData", {})
    fd_source["enabled"] = True
    fd_source["lastResultRefreshRequests"] = REQUEST_STATS["footballData"]
    with open("data.json", "w", encoding="utf-8") as output_file:
        json.dump(updated_data, output_file, ensure_ascii=False, indent=2)

    print(
        f"Result-only refresh complete: provider fixtures={len(payload.get('matches', []))}, "
        f"known fixtures updated={updated_count}, "
        f"prediction history={len(updated_data.get('predictionHistory', []))}"
    )


def main():
    now = datetime.now(timezone.utc)
    teams_map = {}
    try:
        with open("data.json", "r", encoding="utf-8") as previous_file:
            previous_data = json.load(previous_file)
    except (OSError, json.JSONDecodeError):
        previous_data = {}
    if not FD_API_KEY:
        print("WARNING: FOOTBALL_DATA_API_KEY is not configured.")

    competitions = discover_competitions() if FD_API_KEY else [
        {"code": code, "name": code, "type": "CUP" if code in ("CL", "CDR") else "LEAGUE"}
        for code in PREFERRED_COMPETITIONS
    ]
    print("Competitions selected:", ", ".join(x["code"] for x in competitions))

    if FD_API_KEY:
        collect_standings(competitions, teams_map)
    matches, history_from, future_to = collect_matches(competitions, teams_map, now, previous_data)

    # Keep recent completed games for context, plus all upcoming games in the requested window.
    display_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    display_matches = [
        match for match in matches
        if (match.get("utcDate") or "")[:10] >= display_from
    ]
    display_matches.sort(key=lambda x: parse_iso_dt(x.get("utcDate")))

    enrich_with_api_football(teams_map, display_matches, now, previous_data)
    prediction_history = finalize_prediction_history(display_matches, previous_data, teams_map, now)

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
        "teamsWithInjuryChecks": sum(1 for t in teams_map.values() if t["dataCoverage"]["injuriesChecked"]),
        "matchesWithH2H": sum(1 for m in display_matches if m.get("dataCoverage", {}).get("h2h")),
        "matchesWithH2HChecked": sum(1 for m in display_matches if m.get("h2hCheckedAt")),
        "matchesWithH2HAttempts": sum(1 for m in display_matches if m.get("h2hAttemptedAt")),
        "matchesWithH2HLocalChecked": sum(1 for m in display_matches if m.get("h2hStatus")),
    }

    output = {
        "schemaVersion": 3,
        "updatedAt": now.isoformat(),
        "dateRange": {"historyFrom": history_from, "from": display_from, "to": future_to},
        "sources": {
            "footballData": {
                "enabled": bool(FD_API_KEY),
                "requests": REQUEST_STATS["footballData"],
            },
            "apiFootball": {                "enabled": bool(AF_API_KEY),
                "requests": REQUEST_STATS["apiFootball"],
                "configuredLeagueIds": AF_LEAGUES,
                "requestBudgetPerRun": AF_MAX_REQUESTS,
                "h2hRequestBudgetPerRun": H2H_MAX_REQUESTS,
            },
        },
        "coverage": coverage,
        "sourceErrors": SOURCE_ERRORS[:20],
        "teams": teams_map,
        "matches": display_matches,
        "predictionHistory": prediction_history,
    }

    with open("data.json", "w", encoding="utf-8") as output_file:
        json.dump(output, output_file, ensure_ascii=False, indent=2)

    print(
        f"Saved {len(display_matches)} matches, {len(teams_map)} teams; "
        f"FD requests={REQUEST_STATS['footballData']['calls']}, "
        f"AF requests={REQUEST_STATS['apiFootball']['calls']}"
    )


if __name__ == "__main__":
    if os.environ.get("RESULTS_ONLY", "").strip().lower() in ("1", "true", "yes"):
        refresh_results_only()
    else:
        main()