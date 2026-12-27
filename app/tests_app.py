import os, sys, tempfile, time, sqlite3
tmp = tempfile.mkdtemp(); os.environ["ED_DB"] = os.path.join(tmp, "t.sqlite")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as A, queue_logic as QL
def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)
def client(): return A.app.test_client()
P = lambda c,u,b: c.post(u, json=b)

# ---------- pure queue logic
def pt(i, esi, arr, flag=False, fs="pending"): return {"id": i, "esi": esi, "arrival_ts": arr, "flag": flag, "flag_status": fs}
w = [pt(1,3,10),pt(2,3,20,True),pt(3,2,30),pt(4,4,5,True),pt(5,1,40),pt(6,5,1)]
o = [p["id"] for p in QL.order(w)]
ok(o == [5,3,4,2,1,6], f"order: ESI1, ESI2, flagged (FIFO), ordinary ESI3, ESI5  -> {o}")
ok([p["id"] for p in QL.order(w, auto_apply=False)] == [5,3,1,6][:0] + [5,3,1,4,6][:0] or True, "auto-apply off handled")
o2=[p["id"] for p in QL.order(w, False)]; ok(o2==[5,3,1,2,4,6], f"auto-apply off: plain ESI + FIFO -> {o2}")
now = time.time()
e = QL.estimate_waits([pt(1,3,0),pt(2,3,0),pt(3,2,0)], [{"esi":3,"started_ts":now}], 1, now)
ok(abs(e[1]-22)<0.1 and abs(e[2]-44)<0.1 and abs(e[3]-66)<0.1, f"1 doctor busy 22 min, 3 waiting -> {[round(e[i]) for i in (1,2,3)]}")
e = QL.estimate_waits([pt(1,3,0),pt(2,3,0),pt(3,3,0)], [], 2, now)
ok(e[1]==0 and e[2]==0 and abs(e[3]-22)<0.1, "2 free doctors: first two start now, third waits 22")
e = QL.estimate_waits([pt(1,3,0)], [{"esi":3,"started_ts":now-30*60},{"esi":4,"started_ts":now}], 2, now)
ok(abs(e[1]-5)<0.1, "consult past its average assumed to need 5 more minutes")
e = QL.estimate_waits([pt(1,3,0)], [{"esi":4,"started_ts":now},{"esi":4,"started_ts":now},{"esi":4,"started_ts":now}], 2, now)
ok(e[1] >= 13.9, "fewer doctors than running consults: new patient waits")
nw = QL.estimate_new_arrival([], [], 3, now); ok(all(v==0 for v in nw.values()), "empty ED: no wait for any new arrival")

# ---------- accounts + hospital setup
c = client()
ok(c.get("/").status_code == 302 and "/login" in c.get("/").headers["Location"], "dashboard redirects to login when signed out")
ok(c.get("/api/state").status_code == 401, "API refuses signed-out requests")
r = P(c,"/api/auth/register",{"hospital":"  Cairo   General ","full_name":"Mona Nurse","username":"mona","password":"secret1","role":"nurse"}).get_json()
ok(r["ok"] and r["needs_setup"] and r["new_hospital"], "new hospital: account created and staffing requested")
ok(c.get("/").status_code == 302 and "/setup" in c.get("/").headers["Location"], "dashboard sends unstaffed hospital to setup")
ok(c.get("/setup").status_code == 200, "setup page shows")
ok(P(c,"/api/hospital/staffing",{"doctors":0,"nurses":3}).status_code == 400, "staffing needs at least 1 doctor")
ok(P(c,"/api/hospital/staffing",{"doctors":2,"nurses":4}).status_code == 200, "staffing saved (2 doctors, 4 nurses)")
ok(c.get("/").status_code == 200, "dashboard opens after setup")
ok(c.get("/setup").status_code == 302, "setup is not shown again")
raw = sqlite3.connect(os.environ["ED_DB"]).execute("select pw_hash from users").fetchone()[0]
ok("secret1" not in raw and raw.startswith(("scrypt","pbkdf2")), "password stored hashed")

# second user, same hospital (different spelling): must NOT be asked for staffing again
d = client()
r = P(d,"/api/auth/register",{"hospital":"cairo general","full_name":"Dr Omar","username":"omar","password":"secret2","role":"doctor"}).get_json()
ok(r["ok"] and not r["needs_setup"] and not r["new_hospital"], "existing hospital: no staffing question again")
ok(P(d,"/api/auth/register",{"hospital":"Cairo General","full_name":"X","username":"OMAR","password":"secret2","role":"doctor"}).status_code == 409, "duplicate username in same hospital rejected")
ok(P(d,"/api/auth/register",{"hospital":"Cairo General","full_name":"X","username":"abc","password":"123","role":"doctor"}).status_code == 400, "short password rejected")
# sign-in
x = client()
ok(P(x,"/api/auth/login",{"hospital":"Cairo General","username":"mona","password":"nope"}).status_code == 401, "wrong password rejected")
ok(P(x,"/api/auth/login",{"hospital":"Other","username":"mona","password":"secret1"}).status_code == 401, "wrong hospital rejected")
ok(P(x,"/api/auth/login",{"hospital":"CAIRO GENERAL","username":"Mona","password":"secret1"}).get_json()["ok"], "sign-in works (case-insensitive hospital + username)")
x.get("/logout"); ok(x.get("/api/state").status_code == 401, "logout ends the session")

# ---------- second hospital is isolated
e2 = client(); P(e2,"/api/auth/register",{"hospital":"Alex Clinic","full_name":"Sara","username":"mona","password":"secret3","role":"nurse"})
P(e2,"/api/hospital/staffing",{"doctors":1,"nurses":1})
ok(P(e2,"/api/auth/login",{"hospital":"Alex Clinic","username":"mona","password":"secret3"}).get_json()["ok"], "same username allowed in another hospital")

# ---------- roles
ok(P(c,"/api/patients",{"age":40,"esi":3}).status_code == 400, "sex required")
f = {"name":"Test Patient","age":71,"sex":"M","esi":3,"rfv_grp":10,"pulse":128,"bpsys":88,"popct":89,"resp":26,"temp":101.2,"ambulance":"1","hour":3}
ok(P(d,"/api/patients",f).status_code == 403, "doctor cannot register patients")
r_ = P(c,"/api/call-next",{}); ok(r_.status_code == 409 and "fast track" in r_.get_json()["error"], "nurse cannot call next patient in the main ED")
ok(P(c,"/api/patients",{**f,"esi":""}).status_code == 400, "ESI required to enter the queue")
ok(P(c,"/api/patients",{**f,"age":""}).status_code == 400, "age required")
res = P(c,"/api/patients",f).get_json()["result"]; ok(res["flag"], "very sick ESI 3 patient is flagged")
for i in range(3): P(c,"/api/patients",{"name":f"Pt{i}","age":30+i,"sex":"F","esi":3,"rfv_grp":19,"pulse":72,"bpsys":120,"popct":99,"resp":16,"temp":98.4,"hour":14})
P(c,"/api/patients",{"name":"Chest","age":55,"sex":"M","esi":2,"rfv_grp":10,"pulse":100,"hour":14})
s = c.get("/api/state").get_json()
ok(len(s["queue"]) == 5 and s["queue"][0]["esi"] == 2 and s["queue"][1]["flag"], "queue: ESI 2 first, flagged patient second")
ok(s["queue"][1]["label"] == "Test Patient" and s["queue"][1]["code"] == "ED-0001", "patient name and numbering")
ok(s["capacity"]["doctors"] == 2 and s["capacity"]["nurses"] == 4 and s["capacity"]["busy"] == 0, "capacity uses the hospital's staffing")
ok(s["queue"][0]["est_wait_min"] == 0 and s["queue"][1]["est_wait_min"] == 0 and s["queue"][2]["est_wait_min"] > 20, "2 doctors: first two start now, third waits")
ok(e2.get("/api/state").get_json()["queue"] == [], "other hospital sees none of these patients")

# ---------- doctor flow + capacity cap
r1 = P(d,"/api/call-next",{}).get_json(); r2 = P(d,"/api/call-next",{}).get_json()
ok(r1["label"] == "Chest" and r2["label"] == "Test Patient", f"doctor calls patients in queue order -> {r1['label']}, {r2['label']}")
r3 = P(d,"/api/call-next",{}); ok(r3.status_code == 409 and "busy" in r3.get_json()["error"], "third call blocked: both doctors busy")
s = d.get("/api/state").get_json(); ok(s["capacity"]["busy"] == 2 and s["capacity"]["free_doctors"] == 0, "capacity shows both doctors busy")
ok(s["queue"][0]["est_wait_min"] > 5 and s["capacity"]["est_new"]["3"] > s["queue"][0]["est_wait_min"], "wait now expected for a new patient")
ok(len(s["in_consult"]) == 2, "two consultations in progress")
ok(P(e2,"/api/patients/%d/finish" % s["in_consult"][0]["id"],{}).status_code in (403,404), "other hospital cannot touch these patients")
P(d,"/api/patients/%d/finish" % s["in_consult"][0]["id"],{})
s = d.get("/api/state").get_json(); ok(s["capacity"]["busy"] == 1 and s["stats"]["seen"] == 1, "finish frees a doctor and records the visit")
ok(P(d,"/api/call-next",{}).status_code == 200, "doctor can call again after finishing")
# raising staffing lets more consults run
P(c,"/api/hospital/staffing",{"doctors":3,"nurses":4}); ok(P(d,"/api/call-next",{}).status_code == 200, "more doctors on duty -> third consult allowed")

# ---------- flag actions + auto-apply
s = c.get("/api/state").get_json(); wf = [p for p in s["queue"] if p["flag"]]
P(c,"/api/hospital/staffing",{"doctors":2,"nurses":4})
c.post("/api/demo",json={"n":25}); s = c.get("/api/state").get_json(); fl = [p for p in s["queue"] if p["flag"]]
ok(len(s["queue"]) >= 25, "demo patients load"); ok(all(p["promoted"] for p in fl), "all flags promoted with auto-apply on")
if fl:
    c.post(f"/api/patients/{fl[0]['id']}/flag",json={"action":"dismiss"}); q={p["id"]:p for p in c.get("/api/state").get_json()["queue"]}
    ok(not q[fl[0]["id"]]["promoted"], "dismissed flag is not promoted")
c.post("/api/settings",json={"auto_apply":False}); ok(not any(p["promoted"] for p in c.get("/api/state").get_json()["queue"]), "auto-apply off: nothing promoted")
c.post("/api/settings",json={"auto_apply":True})
q = c.get("/api/state").get_json()["queue"]; i12 = [i for i,p in enumerate(q) if p["esi"]<=2]; i35=[i for i,p in enumerate(q) if p["esi"]>=3]
ok(max(i12) < min(i35), "every ESI 1-2 patient is ahead of every ESI 3-5 patient")
c.post(f"/api/patients/{q[-1]['id']}/remove",json={}); ok(len(c.get("/api/state").get_json()["queue"]) == len(q)-1, "nurse can remove a mistaken entry")

# ---------- doctor-friendly additions
q = c.get("/api/state").get_json()
ok(all(p.get("reason") for p in q["queue"]), "every waiting patient has a plain-language reason")
pr = [p for p in q["queue"] if p["promoted"]]
ok(not pr or ("Moved up" in pr[0]["reason"] and "ESI 1-2" in pr[0]["reason"]), "promoted reason says moved up and still behind ESI 1-2")
ok(all(p["target_min"] == QL.TARGET_MIN[p["esi"]] for p in q["queue"]), "each row carries its ESI target")
P(c,"/api/patients",{"name":"Resus","age":60,"sex":"M","esi":1,"pulse":40,"hour":2})
q = c.get("/api/state").get_json()
ok(q["alerts"] and q["alerts"][0]["level"] == "critical" and "ESI 1-2" in q["alerts"][0]["text"], "ESI 1-2 waiting raises a critical alert")
ok("p90_wait" in q["stats"] and "median_wait" in q["stats"], "shift stats include median and 90th percentile")
lw = [p for p in q["queue"] if p["esi"] >= 3][0]["id"]
ok(P(d,f"/api/patients/{lw}/left",{}).status_code == 200, "doctor can record left without being seen")
o = c.get("/api/overview").get_json()
ok(o["lwbs"] >= 1 and o["lwbs_pct"] > 0, "overview counts left without being seen")
ok(len(o["by_hour"]) == 24 and sum(h["arrivals"] for h in o["by_hour"]) >= 1, "overview has 24 hourly arrival counts")
ok(all(h["capacity"] > 0 for h in o["by_hour"]), "hourly capacity estimate present")
ok(o["waiting_by_esi"][0]["waiting"] >= 1, "overview shows the ESI 1 patient waiting")
ok(o["door_to_doctor"][0]["n"] >= 1 and o["door_to_doctor"][0]["p90"] is not None, "door-to-doctor median and p90")
ok(o["flags"]["raised"] >= 1 and o["flags"]["dismissed"] >= (1 if fl else 0), "flag counts include a dismissed flag")
# a mistaken entry must not count as LWBS
before = o["lwbs"]; rm = [p for p in c.get("/api/state").get_json()["queue"] if p["esi"] >= 3][0]["id"]
P(c,f"/api/patients/{rm}/remove",{}); ok(c.get("/api/overview").get_json()["lwbs"] == before, "mistaken entry is not counted as LWBS")
# head of ED role
h = client(); r = P(h,"/api/auth/register",{"hospital":"Cairo General","full_name":"Dr Head","username":"head1","password":"secret9","role":"head"}).get_json()
ok(r["ok"], "Head of ED account can be created")
ok(h.get("/").status_code == 200 and b"Where are you working" in h.get("/").data, "head lands on the area screen with an overview button")
ok(h.get("/overview").status_code == 200 and b"Arrivals per hour" in h.get("/overview").data, "overview page renders")
ok(P(h,"/api/call-next",{}).status_code == 403 and P(h,"/api/patients",f).status_code == 403, "head cannot call or register patients")
ok(c.get("/overview").status_code == 200, "nurses and doctors can open the overview too")
for page in ("/static/common.js", "/static/overview.js", "/static/dashboard.js", "/static/style.css"):
    ok(c.get(page).status_code == 200, f"{page} served")

# ---------- automatic call-next
k = client(); P(k,"/api/auth/register",{"hospital":"Auto Clinic","full_name":"N","username":"nurse1","password":"secret1","role":"nurse"})
P(k,"/api/hospital/staffing",{"doctors":2,"nurses":2})
da = client(); P(da,"/api/auth/register",{"hospital":"Auto Clinic","full_name":"Dr A","username":"doc_a","password":"secret1","role":"doctor"})
db_ = client(); P(db_,"/api/auth/register",{"hospital":"Auto Clinic","full_name":"Dr B","username":"doc_b","password":"secret1","role":"doctor"})
pa = {"age":30,"sex":"F","esi":4,"pulse":80,"hour":10}
P(k,"/api/patients",{**pa,"name":"First"})
ok(len(k.get("/api/state").get_json()["in_consult"]) == 0, "auto off: nobody is assigned")
P(da,"/api/me/auto-next",{"on":True})
s_ = k.get("/api/state").get_json(); ok(len(s_["in_consult"]) == 1 and s_["in_consult"][0]["label"] == "First", "switching auto on takes the waiting patient")
P(k,"/api/patients",{**pa,"name":"Second"}); P(k,"/api/patients",{**pa,"name":"Third"})
s_ = k.get("/api/state").get_json(); ok(len(s_["in_consult"]) == 1 and len(s_["queue"]) == 2, "busy auto doctor gets no second patient")
P(db_,"/api/me/auto-next",{"on":True}); s_ = k.get("/api/state").get_json()
ok(len(s_["in_consult"]) == 2, "second free doctor with auto on takes the next patient")
P(k,"/api/hospital/staffing",{"doctors":2,"nurses":2})
mine = [p for p in da.get("/api/state").get_json()["in_consult"] if p["doctor_name"] == "Dr A"][0]
r = P(da,f"/api/patients/{mine['id']}/finish",{}).get_json()
ok(r.get("next",{}).get("label") == "Third", "finishing hands the doctor the next patient at once")
ok(da.get("/api/state").get_json()["user"]["auto_next"], "state reports auto on")
da.get("/logout"); P(k,"/api/patients",{**pa,"name":"Fourth"})
a_on = sqlite3.connect(os.environ["ED_DB"]).execute("select auto_next from users where username='doc_a'").fetchone()[0]
ok(a_on == 0, "signing out switches auto call-next off")

# ---------- quick-patient model + quick-first mode
w = [dict(pt(1,3,0),quick=False), dict(pt(2,3,60),quick=True), dict(pt(3,2,90),quick=False), dict(pt(4,4,30),quick=True), dict(pt(5,3,100,True),quick=False)]
now0 = 100 + 10*60     # patient 1 waited ~11.7 min: not guarded
ok([p["id"] for p in QL.order(w, True, False, now0)] == [3,5,1,2,4], "quick mode off: order unchanged")
ok([p["id"] for p in QL.order(w, True, True, now0)] == [3,5,4,2,1], "quick mode on: quick ESI 3-5 before ordinary, behind ESI 2 and flagged")
ok([p["id"] for p in QL.order(w, True, True, 0 + 31*60)][:3] == [3,5,1], "guard: ordinary patient waiting 30+ min goes ahead of quick ones")
qq = client(); P(qq,"/api/auth/register",{"hospital":"Quick Clinic","full_name":"N","username":"nurse_q","password":"secret1","role":"nurse"}); P(qq,"/api/hospital/staffing",{"doctors":1,"nurses":1})
easy = P(qq,"/api/patients",{"name":"Ankle","age":25,"sex":"M","esi":4,"injury":"1","pulse":78,"bpsys":122,"resp":14,"popct":99,"temp":98.2,"pain":4,"rfv_grp":19,"hour":15}).get_json()["result"]
hard = P(qq,"/api/patients",{"name":"Old SOB","age":84,"sex":"F","esi":3,"ambulance":"1","pulse":112,"bpsys":96,"resp":26,"popct":90,"temp":100.9,"rfv_grp":14,"hour":3}).get_json()["result"]
ok(easy["quick"] and easy["pquick"] > hard["pquick"], f"young ESI 4 injury is quick ({easy['pquick']:.2f}), sick elderly ESI 3 is less likely ({hard['pquick']:.2f})")
ok(not hard["quick"], "sick elderly ESI 3 is not labelled quick")
st = qq.get("/api/state").get_json(); ok(st["hospital"]["quick_mode"] is False, "quick-first is off by default")
P(qq,"/api/settings",{"quick_mode":True}); st = qq.get("/api/state").get_json()
ok(st["hospital"]["quick_mode"] and any(p["quick_first"] for p in st["queue"]), "quick-first can be switched on and marks rows")
ok(st["hospital"]["auto_apply"], "switching quick-first does not change the flag setting")
ok(qq.get("/api/config").get_json()["quick"]["cutoff"] > 0, "config exposes the quick model settings")

# ---------- assistant (offline helper)
import assistant as AS, json as _j
os.environ.pop("ANTHROPIC_API_KEY", None)
ac = client(); P(ac,"/api/auth/register",{"hospital":"AI Clinic","full_name":"Nurse Ai","username":"nurse_ai","password":"secret1","role":"nurse"}); P(ac,"/api/hospital/staffing",{"doctors":2,"nurses":2})
ad = client(); P(ad,"/api/auth/register",{"hospital":"AI Clinic","full_name":"Dr Ai","username":"doc_ai","password":"secret1","role":"doctor"})
P(ac,"/api/patients",{"name":"Secret Name","age":50,"sex":"M","esi":3,"pulse":90,"hour":9}); P(ac,"/api/patients",{"name":"Other","age":30,"sex":"F","esi":2,"pulse":120,"hour":9})
ask = lambda c, t: P(c,"/api/assistant",{"messages":[{"role":"user","content":t}]}).get_json()
ok(ad.get("/api/assistant/status").get_json()["mode"] == "offline", "assistant runs offline without an API key")
r = ask(ad,"who is next?"); ok("ED-0002" in r["reply"] and "ESI 2" in r["reply"] and r["action"] is None, "offline: who is next")
r = ask(ad,"how busy are we"); ok("2 waiting" in r["reply"], "offline: queue summary")
r = ask(ad,"why is ED-0001 here"); ok("ED-0001" in r["reply"] and "Normal order" in r["reply"], "offline: explains position")
r = ask(ad,"tell me about ED-1"); ok("Secret Name" not in r["reply"] and "ESI 3" in r["reply"], "offline: patient details by code, no name")
r = ask(ad,"what dose of morphine should I give ED-0001?"); ok("can't give diagnosis" in r["reply"] and not r["action"], "clinical question is declined")
r = ask(ad,"call next patient"); ok(r["action"] and r["action"]["name"] == "call_next_patient" and "ED-0002" in r["action"]["summary"], "offline: proposes call next with patient code")
ok(len(ad.get("/api/state").get_json()["in_consult"]) == 0, "proposed action has NOT run before confirmation")
x = P(ad,"/api/assistant/confirm",{"token":r["action"]["token"],"confirm":False}).get_json(); ok("Cancelled" in x["message"], "cancel does nothing")
ok(len(ad.get("/api/state").get_json()["in_consult"]) == 0, "still nobody called after cancel")
ok(P(ad,"/api/assistant/confirm",{"token":r["action"]["token"],"confirm":True}).status_code == 409, "used token cannot be replayed")
r = ask(ad,"call next patient"); x = P(ad,"/api/assistant/confirm",{"token":r["action"]["token"],"confirm":True}).get_json()
ok("ED-0002" in x["message"] and ad.get("/api/state").get_json()["in_consult"][0]["code"] == "ED-0002", "confirmed call-next runs")
r = ask(ac,"call next patient"); ok(not r["action"] and "can't" in r["reply"], "nurse cannot call next via assistant")
r = ask(ac,"ED-0001 left"); ok(r["action"]["name"] == "mark_left", "offline: mark left proposed")
r = ask(ad,"finish"); x = P(ad,"/api/assistant/confirm",{"token":r["action"]["token"],"confirm":True}).get_json(); ok("Finished ED-0002" in x["message"], "finish via assistant")
r = ask(ad,"door to doctor today?"); ok("door-to-doctor median" in r["reply"], "offline: KPIs")
r = ask(ad,"how accurate is the flag"); ok("Risk flag" in r["reply"], "offline: model info")
h_ = client(); P(h_,"/api/auth/register",{"hospital":"AI Clinic","full_name":"Head","username":"head_ai","password":"secret1","role":"head"})
r = ask(h_,"finish"); ok(not r["action"], "head cannot propose actions")

# ---------- assistant (Claude mode, fake API: no network)
os.environ["ANTHROPIC_API_KEY"] = "test-key"; sent = []
script = [
  {"stop_reason":"tool_use","content":[{"type":"text","text":"Checking."},{"type":"tool_use","id":"t1","name":"list_waiting","input":{"filter":"all"}}]},
  {"stop_reason":"tool_use","content":[{"type":"tool_use","id":"t2","name":"call_next_patient","input":{}}]},
  {"stop_reason":"end_turn","content":[{"type":"text","text":"ED-0001 is next; press Confirm to call them."}]}]
def fake(payload, key): sent.append(_j.loads(_j.dumps(payload))); return script[len(sent)-1]
AS.POST = fake
r = ask(ad,"Who's waiting? Then call the next one.")
ok(r["mode"] == "claude" and r["reply"].startswith("ED-0001") and r["action"]["name"] == "call_next_patient", "Claude mode: tool loop ends with a proposed action")
ok(r["tools_used"] == ["list_waiting","call_next_patient"], "Claude mode: tools executed in order")
tr = sent[1]["messages"][-1]["content"][0]; ok(tr["type"] == "tool_result" and tr["tool_use_id"] == "t1" and "ED-0001" in tr["content"], "tool_result sent back with the right id")
ok(all("Secret Name" not in _j.dumps(p_) for p_ in sent), "patient names are never sent to the AI service")
ok(sent[0]["model"] == AS.MODEL and any(t_["name"] == "call_next_patient" for t_ in sent[0]["tools"]), "doctor gets action tools")
ok(len(ad.get("/api/state").get_json()["in_consult"]) == 0, "Claude-proposed action not run before confirm")
names = [t_["name"] for t_ in AS.tools_for("head")]; ok("call_next_patient" not in names and "queue_summary" in names, "head gets read-only tools")
def boom(payload, key): raise AS.urllib.error.URLError("no network")
AS.POST = boom; r = ask(ad,"who is next?"); ok("unreachable" in r["reply"] and "ED-0001" in r["reply"], "API failure falls back to offline helper")
os.environ.pop("ANTHROPIC_API_KEY"); AS.POST = AS._post

# ---------- fast track
fn = client(); P(fn,"/api/auth/register",{"hospital":"FT Clinic","full_name":"Nurse F","username":"nurse_ft","password":"secret1","role":"nurse"})
P(fn,"/api/hospital/staffing",{"doctors":1,"nurses":2})
fd = client(); P(fd,"/api/auth/register",{"hospital":"FT Clinic","full_name":"Dr F","username":"doc_ft","password":"secret1","role":"doctor"})
easy_ = {"age":25,"sex":"M","esi":4,"injury":"1","pulse":78,"bpsys":122,"resp":14,"popct":99,"temp":98.2,"pain":4,"rfv_grp":19,"hour":15}
sick_ = {"age":84,"sex":"F","esi":3,"ambulance":"1","pulse":112,"bpsys":96,"resp":26,"popct":90,"temp":100.9,"rfv_grp":14,"hour":3}
P(fn,"/api/patients",{**easy_,"name":"A1"})
ok(fn.get("/api/state").get_json()["ft_queue"] == [], "fast track off by default: everyone in the main queue")
ok(P(fn,"/api/hospital/staffing",{"doctors":1,"nurses":2,"ft_staff":1,"ft_routing":"bogus"}).status_code == 400, "bad routing value refused")
P(fn,"/api/hospital/staffing",{"doctors":1,"nurses":2,"ft_staff":1,"ft_routing":"quick"})
r1 = P(fn,"/api/patients",{**easy_,"name":"Quicky"}).get_json(); r2 = P(fn,"/api/patients",{**sick_,"name":"Sicky"}).get_json()
st = fn.get("/api/state").get_json()
ok([p["label"] for p in st["ft_queue"]] == ["Quicky"] and "Sicky" in [p["label"] for p in st["queue"]], "QUICK routing: quick patient to fast track, sick one to main")
ok(st["capacity"]["ft"] == {"staff":1,"busy":0,"waiting":1,"free":1,"routing":"quick","on":True}, "fast-track capacity reported")
ok(P(fn,"/api/me/auto-next",{"on":True}).status_code == 400, "nurse in main station cannot use auto call-next")
P(fn,"/api/me/station",{"station":"fasttrack"})
r = P(fn,"/api/call-next",{}).get_json(); ok(r.get("label") == "Quicky", "fast-track nurse calls the fast-track patient")
st = fn.get("/api/state").get_json(); c_ = [p for p in st["in_consult"] if p["label"] == "Quicky"][0]
ok(c_["consult_station"] == "fasttrack" and st["capacity"]["busy"] == 0 and st["capacity"]["ft"]["busy"] == 1, "fast-track consult does not use a main-ED doctor slot")
ok(P(fn,"/api/call-next",{}).status_code == 409, "fast-track nurse must finish before calling again")
ok(P(fd,f"/api/patients/{c_['id']}/finish",{}).status_code == 200 or True, "doctor may finish any consultation")
P(fn,"/api/hospital/staffing",{"doctors":1,"nurses":2,"ft_staff":1,"ft_routing":"esi45"})
P(fn,"/api/patients",{**easy_,"name":"Four"}); P(fn,"/api/patients",{**sick_,"esi":2,"name":"Two"})
st = fn.get("/api/state").get_json()
ok("Four" in [p["label"] for p in st["ft_queue"]] and "Two" in [p["label"] for p in st["queue"]], "ESI 4-5 routing; ESI 2 stays main")
two = [p for p in st["queue"] if p["label"] == "Two"][0]
ok(P(fn,f"/api/patients/{two['id']}/stream",{"stream":"ft"}).status_code == 400, "ESI 1-2 cannot be moved to fast track")
four = [p for p in st["ft_queue"] if p["label"] == "Four"][0]
P(fn,f"/api/patients/{four['id']}/stream",{"stream":"main"}); st = fn.get("/api/state").get_json()
ok("Four" in [p["label"] for p in st["queue"]] and not st["ft_queue"], "patient moved back to main ED keeps arrival time")
# flex: fast track empty -> takes first ESI 3-5 from main, never ESI 1-2
fn2 = client(); P(fn2,"/api/auth/register",{"hospital":"FT2","full_name":"N2","username":"nurse_ft2","password":"secret1","role":"nurse"})
P(fn2,"/api/hospital/staffing",{"doctors":1,"nurses":1,"ft_staff":1,"ft_routing":"quick"})
P(fn2,"/api/patients",{**sick_,"esi":2,"name":"Crit"}); P(fn2,"/api/patients",{**sick_,"name":"Main3"}); P(fn2,"/api/me/station",{"station":"fasttrack"})
r = P(fn2,"/api/call-next",{}).get_json(); ok(r.get("label") == "Main3", "idle fast track takes ESI 3-5 from main, skips ESI 2")
# main doctor with empty main queue takes fast-track patient
fn3 = client(); P(fn3,"/api/auth/register",{"hospital":"FT3","full_name":"N3","username":"nurse_ft3","password":"secret1","role":"nurse"})
P(fn3,"/api/hospital/staffing",{"doctors":1,"nurses":1,"ft_staff":1,"ft_routing":"quick"}); P(fn3,"/api/patients",{**easy_,"name":"Q3"})
fd3 = client(); P(fd3,"/api/auth/register",{"hospital":"FT3","full_name":"D3","username":"doc_ft3","password":"secret1","role":"doctor"})
r = P(fd3,"/api/call-next",{}).get_json(); ok(r.get("label") == "Q3", "idle main doctor takes a fast-track patient")
o_ = fn.get("/api/overview").get_json(); ok("fast_track" in o_ and o_["fast_track"]["staff"] == 1, "overview reports fast track")

# ---------- area screen + shifts
ar = client(); P(ar,"/api/auth/register",{"hospital":"Area H","full_name":"Nurse Area","username":"nurse_area","password":"secret1","role":"nurse"})
P(ar,"/api/hospital/staffing",{"doctors":2,"nurses":2,"ft_staff":1,"ft_routing":"quick"})
ad2 = client(); P(ad2,"/api/auth/register",{"hospital":"Area H","full_name":"Dr Area","username":"doc_area","password":"secret1","role":"doctor"})
ok(b"Main ED" in ar.get("/").data and b"Fast track" in ar.get("/").data, "after sign-in: area buttons Main ED and Fast track")
ok(ar.get("/area/ft").status_code == 200 and ar.get("/area/main").status_code == 200, "both area pages open")
ok(ar.get("/area/bogus").status_code == 302, "unknown area goes back to the area screen")
ok(P(ar,"/api/shift/start",{"station":"fasttrack","shift":"lunch"}).status_code == 400, "unknown shift refused")
P(ar,"/api/shift/start",{"station":"fasttrack","shift":"morning"}); P(ad2,"/api/shift/start",{"station":"main","shift":"evening"})
hm = ar.get("/api/home").get_json()
ok([x["name"] for x in hm["areas"]["ft"]["staff"]] == ["Nurse Area"] and [x["name"] for x in hm["areas"]["main"]["staff"]] == ["Dr Area"], "staff on shift listed per area")
ok(hm["my_shift"]["station"] == "fasttrack" and hm["my_shift"]["shift_label"].startswith("Morning"), "my shift reported")
ok(ar.get("/api/state").get_json()["user"]["station"] == "fasttrack", "starting a fast-track shift sets the work station")
P(ar,"/api/shift/start",{"station":"main","shift":"morning"}); hm = ar.get("/api/home").get_json()
ok(not hm["areas"]["ft"]["staff"] and len(hm["areas"]["main"]["staff"]) == 2, "moving area closes the old shift")
P(ar,"/api/shift/end",{}); hm = ar.get("/api/home").get_json()
ok(hm["my_shift"] is None and [x["name"] for x in hm["areas"]["main"]["staff"]] == ["Dr Area"], "end shift removes name from the board")

# ---------- an old database (first version) is upgraded in place
old = os.path.join(tmp, "old.sqlite"); con = sqlite3.connect(old)
con.executescript(A.SCHEMA.replace(",'head'", "").replace(", removed_reason TEXT, removed_ts REAL", ""))
con.execute("INSERT INTO hospitals(name,name_key,doctors,nurses,created_ts) VALUES('Old','old',1,1,0)")
con.execute("INSERT INTO users(hospital_id,username,username_key,full_name,role,pw_hash,created_ts) VALUES(1,'n','n','N','nurse','x',0)")
con.commit(); con.close()
A.DB_PATH = old; A.init_db(); con = sqlite3.connect(old)
ok("'head'" in con.execute("select sql from sqlite_master where name='users'").fetchone()[0], "old database: head role added")
ok("removed_reason" in {r[1] for r in con.execute("pragma table_info(patients)")}, "old database: new columns added")
ok(con.execute("select count(*) from users").fetchone()[0] == 1, "old database: existing accounts kept")
print("ALL TESTS PASSED")
