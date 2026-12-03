
const YANGON_TZ="Asia/Yangon";
function dateKeyInYangon(value){
 const d=value instanceof Date?value:new Date(value);
 if(Number.isNaN(d.getTime()))return "";
 const p=new Intl.DateTimeFormat("en-CA",{timeZone:YANGON_TZ,year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(d);
 const part=type=>p.find(x=>x.type===type)?.value||"";
 return part("year")+"-"+part("month")+"-"+part("day");
}
function addCalendarDays(key,days){
 const [y,m,d]=key.split("-").map(Number);
 return new Date(Date.UTC(y,m-1,d+days)).toISOString().slice(0,10);
}
let DATA=null,TEAMS={},MATCHES=[],selectedId=null,selectedလိဂ်="ALL",selectedDate=dateKeyInYangon(new Date());
const $=id=>document.getElementById(id);
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const COMPETITION_LABELS={PD:"LaLiga",BL1:"Bundesliga",SA:"Serie A",FL1:"Ligue 1",PL:"Premier လိဂ်",CL:"UEFA Champions လိဂ်"};
const competitionLabel=(code,name)=>COMPETITION_LABELS[String(code||"").toUpperCase()]||name||code||"Competition";
const teamFor=m=>TEAMS[String(m.homeId)]||{},awayFor=m=>TEAMS[String(m.awayId)]||{};
function renderDateStrip(){
 const todayKey=dateKeyInYangon(new Date()),dates=[];
 for(let i=-7;i<=8;i++)dates.push(addCalendarDays(todayKey,i));
 const fmt=(key,o)=>new Intl.DateTimeFormat("en-GB",{timeZone:YANGON_TZ,...o}).format(new Date(key+"T12:00:00Z"));
 $("dateStrip").innerHTML='<button class="date-item all-date '+(selectedDate==="ALL"?"active":"")+'" data-date="ALL">ရက်စွဲအားလုံး</button>'+dates.map(key=>{
 return '<button class="date-item '+(selectedDate===key?"active":"")+'" data-date="'+key+'"><span class="day">'+(key===todayKey?"ယနေ့":fmt(key,{weekday:"short"}))+'</span><span class="num">'+fmt(key,{day:"2-digit"})+'</span><span class="month">'+fmt(key,{month:"short"})+'</span></button>';
 }).join("");
 document.querySelectorAll("[data-date]").forEach(b=>b.addEventListener("click",()=>{selectedDate=b.dataset.date;$("dateFilter").value="all";renderDateStrip();renderMatches();}));
}
function crest(id,name,large=false){
 const initials=String(name||"?").trim().split(/\s+/).slice(0,2).map(x=>x[0]||"").join("").toUpperCase();
 const cls="team-badge"+(large?" large":"");
 const fallback='<span class="'+cls+' fallback">'+esc(initials)+'</span>';
 if(!id)return fallback;
 return fallback.replace(' fallback"',' fallback" style="display:none"')+'<img class="'+cls+'" src="https://crests.football-data.org/'+encodeURIComponent(id)+'.png" alt="'+esc(name)+' logo" loading="lazy" onerror="this.previousElementSibling.style.display=&quot;grid&quot;;this.remove()">';
}

function fmtDate(s,opts){if(!s)return "Date unavailable";const d=new Date(s);if(Number.isNaN(d.getTime()))return esc(s);return d.toLocaleString("en-GB",{timeZone:YANGON_TZ,...(opts||{weekday:"short",day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"})});}
function isFuture(m){return m.status!=="FINISHED"&&m.status!=="CANCELLED"&&new Date(m.utcDate)>=new Date(Date.now()-60*60*1000);}
function formHtml(arr){if(!Array.isArray(arr)||!arr.length)return '<span class="muted">မရရှိသေးပါ</span>';return '<span class="form-pills">'+arr.slice(-5).map(x=>'<span class="form-pill form-'+esc(x)+'">'+esc(x)+'</span>').join("")+'</span>';}
function formDetailsHtml(rows){if(!Array.isArray(rows)||!rows.length)return '';return '<details class="form-details"><summary>နောက်ဆုံး ၅ ပွဲ အသေးစိတ်ကြည့်ရန်</summary><div class="form-details-list">'+rows.slice().reverse().map(x=>'<div class="form-detail-row"><span>'+fmtDate(x.date)+' · '+(x.venue==="Home"?"vs ":"at ")+esc(x.opponent||"Unknown")+' <small>('+esc(x.competition||"") +')</small></span><strong>'+esc(x.goalsFor??"—")+'–'+esc(x.goalsAgainst??"—")+' · '+esc(x.result||"—")+'</strong></div>').join("")+'</div></details>';}
function hasStats(t){return Number.isFinite(Number(t.gfAvg))&&Number.isFinite(Number(t.gaAvg))&&Number(t.played)>0;}
function poisson(l,k){let f=1;for(let i=2;i<=k;i++)f*=i;return Math.pow(l,k)*Math.exp(-l)/f;}
function predict(m){
 const h=teamFor(m),a=awayFor(m);
 if(!hasStats(h)||!hasStats(a))return {available:false,reason:"Not enough verified scoring data for both teams."};
 const lh=Math.max(.15,(Number(h.gfAvg)+Number(a.gaAvg))/2*1.10);
 const la=Math.max(.15,(Number(a.gfAvg)+Number(h.gaAvg))/2*.94);
 let hw=0,dr=0,aw=0,over15=0,over25=0,over35=0,btts=0,best={hg:0,ag:0,p:0};
 for(let x=0;x<=7;x++)for(let y=0;y<=7;y++){const p=poisson(lh,x)*poisson(la,y);if(x>y)hw+=p;else if(x===y)dr+=p;else aw+=p;if(x+y>=2)over15+=p;if(x+y>=3)over25+=p;if(x+y>=4)over35+=p;if(x>0&&y>0)btts+=p;if(p>best.p)best={hg:x,ag:y,p};}
 const sum=hw+dr+aw||1;
 return {available:true,home:100*hw/sum,draw:100*dr/sum,away:100*aw/sum,over15:100*over15,over25:100*over25,over35:100*over35,btts:100*btts,best,modelHome:lh,modelAway:la};
}
function filteredMatches(){
 const q=$("searchInput").value.trim().toLowerCase(),date=$("dateFilter").value,type=$("typeFilter").value;
 return MATCHES.filter(m=>(selectedလိဂ်==="ALL"||m.competitionCode===selectedလိဂ်)&&(!q||[m.home,m.away,m.competition].some(x=>String(x||"").toLowerCase().includes(q)))&&(type==="ALL"||m.type===type)&&(selectedDate==="ALL"||dateKeyInYangon(m.utcDate)===selectedDate)&&(date==="all"||(date==="upcoming"?isFuture(m):m.status==="FINISHED"))).sort((a,b)=>new Date(a.utcDate)-new Date(b.utcDate));
}
function renderလိဂ်s(){
 const counts={};MATCHES.forEach(m=>{const k=m.competitionCode||m.competition||"Other";counts[k]=(counts[k]||0)+1;});
 const names={};MATCHES.forEach(m=>names[m.competitionCode||m.competition||"Other"]=m.competition||m.competitionCode||"Other");
 const keys=Object.keys(counts).sort((a,b)=>String(names[a]).localeCompare(String(names[b])));
 $("leagueList").innerHTML='<button class="league-option '+(selectedလိဂ်==="ALL"?"active":"")+'" data-league="ALL"><span>ပြိုင်ပွဲအားလုံး</span><span class="count">'+MATCHES.length+'</span></button>'+keys.map(k=>'<button class="league-option '+(selectedလိဂ်===k?"active":"")+'" data-league="'+esc(k)+'"><span>'+esc(names[k])+'</span><span class="count">'+counts[k]+'</span></button>').join("");
 document.querySelectorAll("[data-league]").forEach(b=>b.addEventListener("click",()=>{selectedလိဂ်=b.dataset.league;renderလိဂ်s();renderMatches();}));
}
function renderMatches(){
 const list=filteredMatches();$("matchCount").textContent=list.length+" matches";$("fixtureSub").textContent=list.length+" fixtures · select one for details";
 if(!list.some(m=>String(m.id)===String(selectedId)))selectedId=list.length?list[0].id:null;
 if(!list.length){$("matchList").innerHTML='<div class="empty">ရွေးချယ်ထားသော စစ်ထုတ်မှုနှင့် ကိုက်ညီသည့်ပွဲ မရှိပါ။</div>';$("detailPanel").innerHTML='<div class="empty">ပွဲရွေးချယ်ထားခြင်း မရှိသေးပါ။</div>';return;}
 $("matchList").innerHTML=list.map(m=>{const p=predict(m),active=String(m.id)===String(selectedId),label=m.status==="FINISHED"?(m.score?.home??"–")+" : "+(m.score?.away??"–"):(p.available?"Model "+p.best.hg+"–"+p.best.ag:"သုံးသပ်ချက် စောင့်ဆိုင်းနေသည်");return '<button class="match-card '+(active?"active":"")+'" data-match="'+esc(m.id)+'"><div class="match-meta"><span>'+fmtDate(m.utcDate)+'</span><span>'+esc(competitionLabel(m.competitionCode,m.competition))+'</span></div><div class="match-teams"><span class="team-inline home">'+crest(m.homeId,m.home)+'<span class="team-label">'+esc(m.home)+'</span></span><span class="vs">VS</span><span class="team-inline away">'+crest(m.awayId,m.away)+'<span class="team-label">'+esc(m.away)+'</span></span></div><div class="match-bottom"><span>'+esc(m.status||"SCHEDULED")+'</span><strong>'+esc(label)+'</strong></div></button>';}).join("");
 document.querySelectorAll("[data-match]").forEach(b=>b.addEventListener("click",()=>{selectedId=b.dataset.match;renderMatches();}));
 renderDetail();
}
function line(label,value){return '<div class="form-line"><span class="muted">'+label+'</span><span>'+value+'</span></div>';}
function teamPanel(name,t,venue,competitionCode,matchContext=null){
 const inj=Array.isArray(t.injuries)?t.injuries:[],sus=Array.isArray(t.suspensions)?t.suspensions:[];
 const standing=t.standingsByCompetition?.[competitionCode]||(t.leagueCode===competitionCode?{rank:t.leagueRank,points:t.leaguePoints,played:t.played,gfAvg:t.gfAvg,gaAvg:t.gaAvg}:null);
 // Recent form is the team's latest five completed matches across every competition.
 const last5=Array.isArray(t.last5)?t.last5:[];
 const home5=Array.isArray(t.homeLast5)?t.homeLast5:[];
 const away5=Array.isArray(t.awayLast5)?t.awayLast5:[];
 const isဖလားပြိုင်ပွဲ=matchContext?.type==="ဖလားပြိုင်ပွဲ";
 const competitionStanding=standing?.rank
   ? "#"+esc(standing.rank)+" · "+esc(standing.points??"—")+" pts"
   : isဖလားပြိုင်ပွဲ
     ? "ဖလားပြိုင်ပွဲ stage · "+esc(matchContext?.stage||matchContext?.matchday||"မရရှိသေးပါ")
     : "ဤပြိုင်ပွဲအတွက် မရရှိသေးပါ";
 const stats=standing&&Number(standing.played)>0&&Number.isFinite(Number(standing.gfAvg))&&Number.isFinite(Number(standing.gaAvg));
 let availability='<span class="status missing">မစစ်ဆေးရသေး / မရရှိသေးပါ</span>';
 if(t.injuryLookup==="checked"||t.dataCoverage?.injuriesChecked)availability='<span class="status ok">ဒေတာရင်းမြစ်မှ စစ်ဆေးပြီး</span>';
 if(inj.length||sus.length)availability='<span class="status missing">'+(inj.length+sus.length)+' unavailable records</span>';
 return '<div class="subpanel"><h4>'+esc(name)+' <span class="muted">· '+venue+'</span></h4>'+line("နောက်ဆုံး ၅ ပွဲ ခြေစွမ်း",formHtml(last5))+formDetailsHtml(t.last5Details)+line("အိမ်ကွင်းခြေစွမ်း",formHtml(home5))+line("အဝေးကွင်းခြေစွမ်း",formHtml(away5))+line(isဖလားပြိုင်ပွဲ?"ပြိုင်ပွဲအဆင့်":"Competition position",competitionStanding)+line("Goals for / against per game",stats?Number(standing.gfAvg).toFixed(2)+" / "+Number(standing.gaAvg).toFixed(2):"မရရှိသေးပါ")+line("ဒဏ်ရာ / ပွဲပယ်",availability)+(inj.length||sus.length?'<div class="muted small" style="margin-top:8px">'+inj.map(x=>esc(x.name||x)).concat(sus.map(x=>esc(x.name||x))).join(", ")+'</div>':"")+'</div>';
}

function predictorScoreHtml(m){
 const h=DATA?.predictionHistory?.find(x=>String(x.matchId)===String(m.id));
 if(!h)return '<div class="predictor-score-card"><strong>ခန့်မှန်းချက်အမှတ်</strong><div class="predictor-score-meta">ဤပွဲအတွက် မူလခန့်မှန်းချက်ကို မသိမ်းထားနိုင်ခဲ့ပါ။ နောက်လာမည့်ပွဲများမှ စတင်မှတ်တမ်းတင်ပါမည်။</div></div>';
 const p=h.prediction?.score||{}, a=h.actualScore||{};
 const label=h.exactScore?'ဂိုးရလဒ် အတိအကျမှန်':h.resultCorrect?'နိုင် / သရေ / ရှုံး မှန်':'ရလဒ် မမှန်';
 return '<div class="predictor-score-card"><div class="predictor-score-head"><div><strong>Predictor Score · ခန့်မှန်းချက်အမှတ်</strong><div class="predictor-score-meta">မူလခန့်မှန်းချက် '+(p.home??'—')+' – '+(p.away??'—')+'　|　ရလဒ်အမှန် '+(a.home??'—')+' – '+(a.away??'—')+'</div></div><div class="predictor-score-number">'+h.predictorScore+'/100</div></div><span class="predictor-score-badge">'+label+'</span></div>';
}
\nfunction renderDetail(){
 const m=MATCHES.find(x=>String(x.id)===String(selectedId));if(!m)return;
 const h=teamFor(m),a=awayFor(m),p=predict(m),finished=m.status==="FINISHED";
 $("selectedComp").textContent=m.competition||"Competition";
 const score=finished&&m.score?m.score.home+" – "+m.score.away:(p.available?p.best.hg+" – "+p.best.ag:"—");
 const homeStanding=h.standingsByCompetition?.[m.competitionCode]||(h.leagueCode===m.competitionCode?{rank:h.leagueRank}:null);
 const awayStanding=a.standingsByCompetition?.[m.competitionCode]||(a.leagueCode===m.competitionCode?{rank:a.leagueRank}:null);
 const homeRank=homeStanding?.rank?"#"+esc(homeStanding.rank):(m.type==="ဖလားပြိုင်ပွဲ"?"ဖလားပြိုင်ပွဲ stage · "+esc(m.stage||m.matchday||"မရရှိသေးပါ"):"အဆင့် မရရှိသေးပါ");
 const awayRank=awayStanding?.rank?"#"+esc(awayStanding.rank):(m.type==="ဖလားပြိုင်ပွဲ"?"ဖလားပြိုင်ပွဲ stage · "+esc(m.stage||m.matchday||"မရရှိသေးပါ"):"အဆင့် မရရှိသေးပါ");
 let prediction=p.available?'<div class="probabilities">'+[['Home',p.home],['Draw',p.draw],['Away',p.away]].map((x,i)=>'<div class="prob '+(x[1]===Math.max(p.home,p.draw,p.away)?"best":"")+'"><div class="prob-label">'+x[0]+'</div><div class="prob-value">'+x[1].toFixed(1)+'%</div></div>').join("")+'</div><div class="data-note">Model အခြေပြု ခန့်မှန်းချက်သာ ဖြစ်သည်။ ခန့်မှန်းဂိုး (Model λ): '+p.modelHome.toFixed(2)+' – '+p.modelAway.toFixed(2)+'. ဤတန်ဖိုးများသည် ဒေတာရင်းမြစ်မှ ရရှိသော အမှန်တကယ် xG မဟုတ်ပါ။</div>':'<div class="data-note">ခန့်မှန်းချက် မရရှိနိုင်ပါ: '+esc(p.reason)+' အသင်းပျမ်းမျှကိန်းဂဏန်းများကို အစားထိုးဖန်တီးမထားပါ။</div>';
 const cov=m.dataCoverage||{},h2hRows=Array.isArray(m.h2hRecent)?m.h2hRecent:(Array.isArray(m.h2h)?m.h2h:[]),h2hOk=Boolean(cov.h2h)||h2hRows.length>0;
 let h2h=h2hOk?h2hRows.slice(0,5).map(x=>line(fmtDate(x.date,{day:"2-digit",month:"short",year:"numeric"}),esc(x.home)+" "+esc(x.score?.home??"–")+" – "+esc(x.score?.away??"–")+" "+esc(x.away))).join(""):'<span class="status missing">H2H data unavailable</span>';
 const extra=p.available?line("Over 1.5",p.over15.toFixed(1)+"%")+line("Over 2.5",p.over25.toFixed(1)+"%")+line("Over 3.5",p.over35.toFixed(1)+"%")+line("Both teams to score",p.btts.toFixed(1)+"%"):'<span class="muted small">ဤခန့်မှန်းချက်များကို တွက်ချက်ရန် ဒေတာမလုံလောက်ပါ။</span>';
 $("detailPanel").innerHTML='<div class="match-hero"><div class="match-hero-top"><span>'+fmtDate(m.utcDate)+' · '+esc(competitionLabel(m.competitionCode,m.competition))+'</span><span class="status">'+esc(m.status||"SCHEDULED")+'</span></div><div class="teams-hero"><div>'+crest(m.homeId,m.home,true)+'<div class="team-name">'+esc(m.home)+'</div><div class="team-caption">HOME · '+homeRank+'</div></div><div><div class="versus">'+(finished?"FULL TIME":"VS")+'</div><div class="pred-score">'+esc(score)+'</div><div class="pred-caption">'+(finished?"Actual result":p.available?"Model scoreline":"ခန့်မှန်းချက်မရှိပါ")+'</div></div><div>'+crest(m.awayId,m.away,true)+'<div class="team-name">'+esc(m.away)+'</div><div class="team-caption">AWAY · '+awayRank+'</div></div></div>'+(!finished?prediction:predictorScoreHtml(m))+'</div><div class="tabbar"><button class="tab active" data-tab="overview">အသင်းခြေစွမ်း</button><button class="tab" data-tab="h2h">ထိပ်တိုက်တွေ့ဆုံမှု</button><button class="tab" data-tab="markets">ဂိုးအရေအတွက် ခန့်မှန်းချက်</button><button class="tab" data-tab="stats">ပွဲအချက်အလက်</button></div><div id="tabContent"><div class="detail-grid">'+teamPanel(m.home,h,"Home",m.competitionCode,m) + teamPanel(m.away,a,"Away",m.competitionCode,m)+'</div></div>';
 document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>{document.querySelectorAll("[data-tab]").forEach(x=>x.classList.toggle("active",x===b));const target=$("tabContent");if(b.dataset.tab==="overview")target.innerHTML='<div class="detail-grid">'+teamPanel(m.home,h,"Home",m.competitionCode,m)+teamPanel(m.away,a,"Away",m.competitionCode,m)+'</div>';else if(b.dataset.tab==="h2h")target.innerHTML='<div class="subpanel"><h4>နောက်ဆုံး ၅ ကြိမ် ထိပ်တိုက်တွေ့ဆုံမှု</h4>'+h2h+'</div>';else if(b.dataset.tab==="markets")target.innerHTML='<div class="subpanel"><h4>ဂိုးအရေအတွက် ခန့်မှန်းချက် · model probabilities</h4>'+extra+'<p class="muted small">ဖြစ်နိုင်ခြေများသည် ရရှိနိုင်သော သွင်းဂိုး / ပေးဂိုး ပျမ်းမျှများအပေါ် အခြေခံထားသည့် Model ခန့်မှန်းချက်များဖြစ်သည်။</p></div>';else target.innerHTML='<div class="subpanel"><h4>ဂိုးကန်ချက် · ထောင့်ကန်ဘော · ကတ် · အမှန်တကယ် xG</h4><span class="status missing">လက်ရှိဒေတာရင်းမြစ်တွင် ပွဲအချက်အလက် မရရှိသေးပါ</span><p class="muted small">These fields will appear when a connected source supplies match-level statistics. Model expected goals are shown separately above.</p></div>';}));
}
function renderCoverage(){
 const c=DATA.coverage||{},n=Number(c.matchesInDisplayWindow||MATCHES.length),rows=[
 ["Recent results",c.teamsWithRecentResults,c.teams,"teams"],
 ["Home / away form",c.teamsWithHomeAwayForm,c.teams,"teams"],
 ["လိဂ် standings",c.teamsWithStandings,c.teams,"teams"],
 ["Injury checks",c.teamsWithInjuryChecks,c.teams,"teams"],
 ["H2H checked",c.matchesWithH2HChecked,c.matchesInDisplayWindow,"matches"],
 ["H2H available",c.matchesWithH2H,c.matchesInDisplayWindow,"matches"]
 ];
 $("coverageList").innerHTML=rows.map(r=>{const v=Number(r[1]||0),total=Number(r[2]||0),pct=total?Math.min(100,v/total*100):0;return '<div><div class="coverage-row"><span>'+r[0]+'</span><strong>'+v+' / '+total+'</strong></div><div class="coverage-bar"><span style="width:'+pct+'%"></span></div></div>';}).join("");
}
async function loadData(){
 $("syncText").textContent="ဒေတာရယူနေသည်…";
 try{
 const res=await fetch("./data.json?ts="+Date.now(),{cache:"no-store"});if(!res.ok)throw new Error("HTTP "+res.status);
 DATA=await res.json();TEAMS=DATA.teams||{};MATCHES=Array.isArray(DATA.matches)?DATA.matches:[];
 $("syncText").textContent="ဒေတာချိတ်ဆက်ပြီးပါပြီ";
 if($("metricMatches")) $("metricMatches").textContent=MATCHES.filter(isFuture).length.toLocaleString();
 if($("metricလိဂ်s")) $("metricလိဂ်s").textContent=Number(DATA.coverage?.competitionsDiscovered||0).toLocaleString();
 if($("metricTeams")) $("metricTeams").textContent=Object.keys(TEAMS).length.toLocaleString();
 if($("metricInjuries")) $("metricInjuries").textContent=(DATA.coverage?.teamsWithInjuryChecks??0).toLocaleString();
 if($("injuryNote")) $("injuryNote").textContent="teams checked · not injury count";
 $("lastUpdated").textContent="Last sync: "+fmtDate(DATA.updatedAt,{day:"2-digit",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit"});
 $("todayLabel").textContent=new Date().toLocaleDateString("en-GB",{timeZone:YANGON_TZ,weekday:"long",day:"2-digit",month:"long"});
 renderDateStrip();renderလိဂ်s();renderMatches();renderCoverage();
 }catch(e){$("syncText").textContent="ဒေတာမရရှိနိုင်ပါ";$("matchList").innerHTML='<div class="empty">ဒေတာဖိုင်ကို ဖွင့်မရပါ။ GitHub Actions ၏ နောက်ဆုံး Sync အခြေအနေကို စစ်ဆေးပါ။</div>';$("detailPanel").innerHTML='<div class="empty">ဒေတာဖိုင် မရရှိမချင်း ပွဲသုံးသပ်ချက်ကို မပြသနိုင်ပါ။</div>';}
}
$("searchInput").addEventListener("input",renderMatches);$("dateFilter").addEventListener("change",renderMatches);$("typeFilter").addEventListener("change",renderMatches);$("refreshBtn").addEventListener("click",loadData);
document.querySelectorAll("[data-scroll]").forEach(b=>b.addEventListener("click",()=>{document.getElementById(b.dataset.scroll).scrollIntoView({behavior:"smooth",block:"start"});document.querySelectorAll(".nav-link").forEach(x=>x.classList.toggle("active",x===b));}));
loadData();
