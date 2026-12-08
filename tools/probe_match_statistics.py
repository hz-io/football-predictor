import json, os, re, unicodedata, urllib.request, urllib.parse
from datetime import datetime, timezone
KEY=os.environ.get("API_FOOTBALL_KEY","").strip()
BASE="https://v3.football.api-sports.io"
TARGETS=[("PD",140,"2026-12-07",2026,"Sevilla FC","Málaga"),("SA",135,"2026-12-07",2026,"Fiorentina","Cagliari"),("SA",135,"2026-12-07",2026,"Venezia FC","Sassuolo")]
def norm(s):\n s=unicodedata.normalize("NFKD",s or "").encode("ascii","ignore").decode().lower().replace("&","and")\n s=re.sub(r"\\b(fc|cf|afc|sc|club)\\b"," ",s)\n return re.sub(r"[^a-z0-9]","",s)
def get(path):
 r=urllib.request.Request(BASE+path,headers={"x-apisports-key":KEY})
 with urllib.request.urlopen(r,timeout=25) as x:return json.loads(x.read())
def main():
 if not KEY: raise SystemExit("API_FOOTBALL_KEY secret missing")
 report={"testedAt":datetime.now(timezone.utc).isoformat(),"seasonRange":"supported historical free-plan seasons","tests":[]}
 for code,lid,date,season,home,away in TARGETS:
  row={"competition":code,"date":date,"season":season,"home":home,"away":away}
  try:
   q=urllib.parse.urlencode({"date":date,"league":lid,"season":season})
   f=get("/fixtures?"+q); report.setdefault("apiCalls",0); report["apiCalls"]+=1
   candidates=f.get("response") if isinstance(f.get("response"),list) else []
   found=next((v for v in candidates if norm(v.get("teams",{}).get("home",{}).get("name"))==norm(home) and norm(v.get("teams",{}).get("away",{}).get("name"))==norm(away)),None)
   row["fixtureLookup"]="found" if found else "not_found"; row["fixturesReturned"]=len(candidates); row["fixtureErrors"]=f.get("errors")
   if found:
    fid=found.get("fixture",{}).get("id"); row["fixtureId"]=fid
    st=get("/fixtures/statistics?fixture="+str(fid)); report["apiCalls"]+=1
    sr=st.get("response") if isinstance(st.get("response"),list) else []
    row.update({"statisticsLookup":"success" if sr and not st.get("errors") else ("empty" if not st.get("errors") else "provider_error"),"teamsWithStatistics":len(sr),"statistics":sr,"statisticsErrors":st.get("errors")})
  except Exception as e: row["error"]=str(e)
  report["tests"].append(row)
  print(code,home,"vs",away,row.get("fixtureLookup"),row.get("statisticsLookup"),row.get("error",row.get("statisticsErrors",row.get("fixtureErrors"))))
 with open("match-statistics-probe-report.json","w",encoding="utf-8") as f:json.dump(report,f,ensure_ascii=False,indent=2)
 print("API_CALLS",report.get("apiCalls",0))
if __name__=="__main__":main()
