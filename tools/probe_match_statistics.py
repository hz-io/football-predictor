import json, os, urllib.request, urllib.parse
from datetime import datetime, timezone
KEY=os.environ.get("API_FOOTBALL_KEY","").strip()
BASE="https://v3.football.api-sports.io"
def get(path):
 req=urllib.request.Request(BASE+path,headers={"x-apisports-key":KEY})
 with urllib.request.urlopen(req,timeout=25) as r:return json.loads(r.read())
def main():
 if not KEY: raise SystemExit("API_FOOTBALL_KEY secret missing")
 report={"testedAt":datetime.now(timezone.utc).isoformat(),"date":"2026-12-08","tests":[],"apiCalls":0}
 q=urllib.parse.urlencode({"date":"2026-12-08"})
 f=get("/fixtures?"+q);report["apiCalls"]+=1
 rows=f.get("response") if isinstance(f.get("response"),list) else []
 report["fixtureErrors"]=f.get("errors");report["fixturesReturned"]=len(rows)
 finished=[x for x in rows if x.get("fixture",{}).get("status",{}).get("short")=="FT"]
 report["finishedFixturesReturned"]=len(finished)
 for fixture in finished[:3]:
  fid=fixture.get("fixture",{}).get("id")
  item={"fixtureId":fid,"home":fixture.get("teams",{}).get("home",{}).get("name"),"away":fixture.get("teams",{}).get("away",{}).get("name"),"status":fixture.get("fixture",{}).get("status",{}).get("short")}
  try:
   st=get("/fixtures/statistics?fixture="+str(fid));report["apiCalls"]+=1
   stats=st.get("response") if isinstance(st.get("response"),list) else []
   item.update({"statisticsLookup":"success" if stats and not st.get("errors") else ("empty" if not st.get("errors") else "provider_error"),"teamsWithStatistics":len(stats),"statistics":stats,"errors":st.get("errors")})
  except Exception as e:item["error"]=str(e)
  report["tests"].append(item)
 with open("match-statistics-probe-report.json","w",encoding="utf-8") as out:json.dump(report,out,ensure_ascii=False,indent=2)
 print("FIXTURES",len(rows),"FINISHED",len(finished),"API_CALLS",report["apiCalls"])
 for x in report["tests"]:print(x.get("home"),"vs",x.get("away"),x.get("statisticsLookup"),x.get("teamsWithStatistics"),x.get("error",x.get("errors")))
if __name__=="__main__":main()
