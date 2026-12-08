import json, os, urllib.request, urllib.parse
from datetime import datetime, timezone
KEY=os.environ.get("API_FOOTBALL_KEY","").strip(); BASE="https://v3.football.api-sports.io"
TARGETS=[("PD",140),("SA",135),("PL",39),("FL1",61),("BL1",78)]
SEASON=2024
DATE="2024-12-07"
def get(path):
 req=urllib.request.Request(BASE+path,headers={"x-apisports-key":KEY})
 with urllib.request.urlopen(req,timeout=25) as r:return json.loads(r.read())
def main():
 if not KEY:raise SystemExit("API_FOOTBALL_KEY secret missing")
 report={"testedAt":datetime.now(timezone.utc).isoformat(),"date":DATE,"season":SEASON,"tests":[],"apiCalls":0}
 for code,lid in TARGETS:
  item={"competition":code}
  try:
   q=urllib.parse.urlencode({"date":DATE,"league":lid,"season":SEASON})
   f=get("/fixtures?"+q);report["apiCalls"]+=1
   rows=f.get("response") if isinstance(f.get("response"),list) else []
   item.update({"fixturesReturned":len(rows),"fixtureErrors":f.get("errors")})
   done=[x for x in rows if x.get("fixture",{}).get("status",{}).get("short") in ("FT","AET","PEN")]
   item["finishedReturned"]=len(done)
   if done:
    x=done[0]; fid=x.get("fixture",{}).get("id")
    st=get("/fixtures/statistics?fixture="+str(fid));report["apiCalls"]+=1
    sr=st.get("response") if isinstance(st.get("response"),list) else []
    item.update({"sample":{"id":fid,"home":x.get("teams",{}).get("home",{}).get("name"),"away":x.get("teams",{}).get("away",{}).get("name")},"statisticsLookup":"success" if sr and not st.get("errors") else ("empty" if not st.get("errors") else "provider_error"),"teamsWithStatistics":len(sr),"statistics":sr,"statisticsErrors":st.get("errors")})
  except Exception as e:item["error"]=str(e)
  report["tests"].append(item)
  print(code,"fixtures",item.get("fixturesReturned"),"finished",item.get("finishedReturned"),"stats",item.get("statisticsLookup"),"teams",item.get("teamsWithStatistics"),"errors",item.get("error",item.get("statisticsErrors",item.get("fixtureErrors"))))
 with open("match-statistics-probe-report.json","w",encoding="utf-8") as f:json.dump(report,f,ensure_ascii=False,indent=2)
 print("API_CALLS",report["apiCalls"])
if __name__=="__main__":main()
