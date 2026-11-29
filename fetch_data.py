import json
import os
import time
from datetime import datetime, timedelta, timezone
import urllib.request
import urllib.error

FD_API_KEY = os.environ.get("FOOTBALL_DATA_API_KEY", "").strip()
AF_API_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()

FD_BASE = "https://api.football-data.org/v4"
AF_BASE = "https://v3.football.api-sports.io"

DOMESTIC_LEAGUES = ["PL", "PD", "BL1", "SA", "FL1"]
EXTRA_COMPETITIONS = ["CL"]
ALL_COMPETITIONS = DOMESTIC_LEAGUES + EXTRA_COMPETITIONS

# API-Football major league IDs: EPL=39, UCL=2, LaLiga=140, Bundesliga=78, SerieA=135, Ligue1=61
AF_LEAGUES = [39, 2, 140, 78, 135, 61]


def parse_iso_dt(val: str) -> datetime:
    if not val:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def http_get_json(url: str, headers: dict, sleep_sec: float = 0.0, retries: int = 2):
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if sleep_sec > 0:
                    time.sleep(sleep_sec)
                return data
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                time.sleep(12)
                continue
            print(f"HTTP Error {e.code} on {url}: {e.reason}")
            return None
        except Exception as e:
            print(f"Error on {url}: {e}")
            return None
    return None


def fd_get(path: str):
    if not FD_API_KEY:
        return None
    headers = {"X-Auth-Token": FD_API_KEY}
    return http_get_json(f"{FD_BASE}{path}", headers, sleep_sec=6.5)


def af_get(path: str):
    if not AF_API_KEY:
        return None
    headers = {"x-apisports-key": AF_API_KEY}
    return http_get_json(f"{AF_BASE}{path}", headers, sleep_sec=0.4)


def normalize_name(name: str) -> str:
    s = (name or "").lower()
    for word in ["fc", "cf", "afc", "sc", "cd", "ud", "rc", "rcd", "ac", "as", "ssc", "us", "bv", "vfb", "fsv", "1", "05", "04", "united", "city", "albion", "athletic", "atletico", "real", "inter", "sporting", "club"]:
        s = s.replace(word, "")
    return "".join(ch for ch in s if ch.isalnum())


def find_team_match(name: str, teams_map: dict):
    norm = normalize_name(name)
    if not norm:
        return None
    for t in teams_map.values():
        t_norm = normalize_name(t.get("name", ""))
        if t_norm and (norm == t_norm or norm in t_norm or t_norm in norm):
            return t
    return None


def enrich_with_api_football(teams_map: dict, all_matches: list, now: datetime):
    if not AF_API_KEY:
        print("API_FOOTBALL_KEY not set; skipping API-Football enrichment.")
        return

    season = now.year if now.month >= 7 else now.year - 1
    af_team_ids_to_check = set()

    # 1. Fetch injuries & suspensions per league
    for lid in AF_LEAGUES:
        data = af_get(f"/injuries?league={lid}&season={season}")
        if not data or not isinstance(data.get("response"), list):
            continue

        for item in data["response"]:
            team_info = item.get("team") or {}
            player_info = item.get("player") or {}
            t_name = team_info.get("name", "")
            af_tid = team_info.get("id")
            p_name = player_info.get("name", "")
            reason = (player_info.get("reason") or "").lower()
            p_type = (player_info.get("type") or "").lower()

            matched = find_team_match(t_name, teams_map)
            if not matched or not p_name:
                continue

            if af_tid:
                matched["_af_id"] = af_tid
                af_team_ids_to_check.add((matched["id"], af_tid))

            is_ban = ("suspend" in reason) or ("ban" in reason) or ("card" in reason) or ("suspend" in p_type)
            entry = {
                "name": p_name,
                "reason": player_info.get("reason") or player_info.get("type") or ("Suspension" if is_ban else "Injury"),
                "impact": 0.08 if is_ban else 0.07
            }

            if is_ban:
                if not any(x.get("name") == p_name for x in matched["suspensions"]):
                    matched["suspensions"].append(entry)
            else:
                if not any(x.get("name") == p_name for x in matched["injuries"]):
                    matched["injuries"].append(entry)

    # 2. Also map remaining teams via API-Football teams endpoint for exact Last 5 across all competitions (including cups)
    for lid in AF_LEAGUES:
        tdata = af_get(f"/teams?league={lid}&season={season}")
        if not tdata or not isinstance(tdata.get("response"), list):
            continue
        for row in tdata["response"]:
            t_info = row.get("team") or {}
            t_name = t_info.get("name", "")
            af_tid = t_info.get("id")
            matched = find_team_match(t_name, teams_map)
            if matched and af_tid:
                matched["_af_id"] = af_tid
                af_team_ids_to_check.add((matched["id"], af_tid))

    # 3. For teams that appear in upcoming displayed matches, fetch true last 5 across ALL competitions
    displayed_team_ids = set()
    for m in all_matches:
        if m.get("homeId"):
            displayed_team_ids.add(str(m["homeId"]))
        if m.get("awayId"):
            displayed_team_ids.add(str(m["awayId"]))

    api_calls_used = 0
    for tid, af_tid in sorted(af_team_ids_to_check):
        if tid not in displayed_team_ids:
            continue
        if api_calls_used >= 65:
            break
        fdata = af_get(f"/fixtures?team={af_tid}&last=5")
        api_calls_used += 1
        if not fdata or not isinstance(fdata.get("response"), list):
            continue

        fixtures_sorted = sorted(
            fdata["response"],
            key=lambda x: parse_iso_dt(((x.get("fixture") or {}).get("date")) or "")
        )
        form_seq = []
        for fx in fixtures_sorted:
            status_short = (((fx.get("fixture") or {}).get("status") or {}).get("short")) or ""
            if status_short not in ("FT", "AET", "PEN"):
                continue
            teams_fx = fx.get("teams") or {}
            goals_fx = fx.get("goals") or {}
            h_fx = teams_fx.get("home") or {}
            a_fx = teams_fx.get("away") or {}
            hg = goals_fx.get("home")
            ag = goals_fx.get("away")
            if hg is None or ag is None:
                continue

            is_home = (h_fx.get("id") == af_tid)
            my_goals = hg if is_home else ag
            opp_goals = ag if is_home else hg

            if my_goals > opp_goals:
                form_seq.append("W")
            elif my_goals < opp_goals:
                form_seq.append("L")
            else:
                form_seq.append("D")

        if len(form_seq) >= 1 and tid in teams_map:
            teams_map[tid]["last5"] = form_seq[-5:]


def main():
    now = datetime.now(timezone.utc)
    past_from = (now - timedelta(days=75)).strftime("%Y-%m-%d")
    future_to = (now + timedelta(days=30)).strftime("%Y-%m-%d")
    today_str = now.strftime("%Y-%m-%d")

    teams_map = {}
    all_matches = []
    seen_match_ids = set()
    team_schedule = {}
    team_finished_results = {}

    for code in DOMESTIC_LEAGUES:
        standings_data = fd_get(f"/competitions/{code}/standings")
        if standings_data and "standings" in standings_data:
            comp_name = standings_data.get("competition", {}).get("name", code)
            for st in standings_data["standings"]:
                if st.get("type") == "TOTAL":
                    for row in st.get("table", []):
                        t = row.get("team", {})
                        tid = str(t.get("id"))
                        if not tid:
                            continue
                        gf = row.get("goalsFor", 0)
                        ga = row.get("goalsAgainst", 0)
                        played = max(1, row.get("playedGames", 1))
                        teams_map[tid] = {
                            "id": tid,
                            "name": t.get("shortName") or t.get("name") or "Unknown",
                            "leagueCode": code,
                            "leagueName": comp_name,
                            "leagueRank": row.get("position", 0),
                            "leaguePoints": row.get("points", 0),
                            "played": played,
                            "gfAvg": round(gf / played, 2),
                            "gaAvg": round(ga / played, 2),
                            "last5": [],
                            "nextMatch": None,
                            "injuries": [],
                            "suspensions": []
                        }

    for code in ALL_COMPETITIONS:
        matches_data = fd_get(f"/competitions/{code}/matches?dateFrom={past_from}&dateTo={future_to}")
        if matches_data and "matches" in matches_data:
            comp_name = matches_data.get("competition", {}).get("name", code)
            is_cup = code in ("CL",)
            for m in matches_data["matches"]:
                mid = str(m.get("id"))
                home = m.get("homeTeam", {})
                away = m.get("awayTeam", {})
                hid = str(home.get("id", ""))
                aid = str(away.get("id", ""))
                utc_date = m.get("utcDate", "")
                dt_obj = parse_iso_dt(utc_date)
                status = m.get("status", "SCHEDULED")
                ft = m.get("score", {}).get("fullTime", {})
                hg = ft.get("home")
                ag = ft.get("away")

                for t_obj_raw, tid_str in [(home, hid), (away, aid)]:
                    if tid_str and tid_str not in teams_map:
                        teams_map[tid_str] = {
                            "id": tid_str,
                            "name": t_obj_raw.get("shortName") or t_obj_raw.get("name") or "Team",
                            "leagueCode": code,
                            "leagueName": comp_name,
                            "leagueRank": "-",
                            "leaguePoints": "-",
                            "played": 1,
                            "gfAvg": 1.45,
                            "gaAvg": 1.25,
                            "last5": [],
                            "nextMatch": None,
                            "injuries": [],
                            "suspensions": []
                        }

                item = {
                    "id": mid,
                    "utcDate": utc_date,
                    "status": status,
                    "competition": comp_name,
                    "competitionCode": code,
                    "type": "Cup" if is_cup else "League",
                    "homeId": hid,
                    "home": home.get("shortName") or home.get("name") or "Home",
                    "awayId": aid,
                    "away": away.get("shortName") or away.get("name") or "Away",
                    "score": ft
                }
                if mid not in seen_match_ids:
                    seen_match_ids.add(mid)
                    all_matches.append(item)

                if status == "FINISHED" and hg is not None and ag is not None:
                    if hg > ag:
                        h_res, a_res = "W", "L"
                    elif hg < ag:
                        h_res, a_res = "L", "W"
                    else:
                        h_res, a_res = "D", "D"
                    if hid:
                        team_finished_results.setdefault(hid, {})[mid] = (dt_obj, h_res)
                    if aid:
                        team_finished_results.setdefault(aid, {})[mid] = (dt_obj, a_res)

                if status in ("SCHEDULED", "TIMED") and utc_date[:10] >= today_str:
                    team_schedule.setdefault(hid, []).append((dt_obj, utc_date, item["id"], item["away"], item["competition"], "Home"))
                    team_schedule.setdefault(aid, []).append((dt_obj, utc_date, item["id"], item["home"], item["competition"], "Away"))

    for tid, t_obj in teams_map.items():
        res_dict = team_finished_results.get(tid, {})
        res_list = sorted(res_dict.values(), key=lambda x: x[0])
        t_obj["last5"] = [r[1] for r in res_list[-5:]]

    for tid, sched_list in team_schedule.items():
        sched_list.sort(key=lambda x: x[0])
        if tid in teams_map and len(sched_list) >= 1:
            nxt = sched_list[0]
            teams_map[tid]["nextMatch"] = {
                "date": nxt[1][:10],
                "opponent": nxt[3],
                "comp": nxt[4],
                "venue": nxt[5]
            }

    display_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    display_matches = [m for m in all_matches if (m.get("utcDate") or "")[:10] >= display_from]
    display_matches.sort(key=lambda x: parse_iso_dt(x.get("utcDate", "")))

    enrich_with_api_football(teams_map, display_matches, now)

    for t_obj in teams_map.values():
        t_obj.pop("_af_id", None)

    output = {
        "updatedAt": now.isoformat(),
        "dateRange": {"from": display_from, "to": future_to},
        "teams": teams_map,
        "matches": display_matches
    }

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Saved {len(display_matches)} matches and {len(teams_map)} teams to data.json")


if __name__ == "__main__":
    main()
