"""ED assistant: answers questions about the queue and proposes tasks for the doctor or nurse.

Two modes
* claude: when the environment variable ANTHROPIC_API_KEY is set, questions go to Claude through the Messages API with
  tools (read the queue, explain the order, propose actions). Model: ED_ASSISTANT_MODEL (default claude-sonnet-5-5).
* offline: without a key, a built-in helper understands common requests ("who is next", "why is ED-0012 here",
  "call next", "dismiss flag ED-0007", ...). Nothing leaves the computer.

Safety rules (both modes)
* Every action that changes the queue is only PROPOSED. The app shows Confirm / Cancel and runs it only after the user
  confirms, with the same role rules as the buttons.
* Patients are referred to by code (ED-0012). Names typed by nurses are never sent to the assistant.
* No diagnosis, treatment or dosing advice: it is an operations assistant, not a clinical decision tool.
"""
import json, os, re, urllib.error, urllib.request
from dataclasses import dataclass
from typing import Callable

MODEL = os.environ.get("ED_ASSISTANT_MODEL", "claude-sonnet-5-5")
API_URL = "https://api.anthropic.com/v1/messages"
MAX_STEPS = 6

ACTION_ROLES = {"call_next_patient": ["doctor"], "finish_my_patient": ["doctor"], "set_auto_next": ["doctor"],
                "accept_flag": ["nurse", "doctor"], "dismiss_flag": ["nurse", "doctor"], "mark_left": ["nurse", "doctor"]}

CLINICAL = re.compile(r"\b(dose|dosing|dosage|mg\b|mcg|prescri|antibiotic|diagnos|differential|treat|treatment|manage(ment)? of|"
                      r"what (should|do) i give|which drug|medication for|is it (an? )?(mi|stroke|sepsis))", re.I)
NO_CLINICAL = ("I can't give diagnosis, treatment or dosing advice. I'm an operations assistant for the queue. "
               "Please use your clinical judgement, local protocols or a senior colleague.")


@dataclass
class Context:
    user: dict
    state: Callable[[], dict]
    overview: Callable[[], dict]
    models: dict


def mode():
    return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "offline"


# ------------------------------------------------------------------ read tools (shared by both modes)
def _row(p):
    return {"position": p["position"], "code": p["code"], "esi": p["esi"], "waited_min": round(p["wait_min"]),
            "target_min": p["target_min"], "past_target": bool(p["over_target"]),
            "ml_flag": (p["flag_status"] if p["flag"] else None), "moved_up_by_flag": bool(p["promoted"]),
            "quick": bool(p.get("quick")), "est_start_in_min": round(p["est_wait_min"]), "why_here": p["reason"]}


def t_queue_summary(ctx, _):
    s = ctx.state(); c = s["capacity"]; q = s["queue"]
    by = {e: sum(p["esi"] == e for p in q) for e in range(1, 6)}
    return {"waiting": len(q), "waiting_by_esi": by, "doctors_on_duty": c["doctors"], "doctors_busy": c["busy"],
            "nurses_on_duty": c["nurses"], "longest_wait_min": round(max([p["wait_min"] for p in q], default=0)),
            "past_target": sum(p["over_target"] for p in q), "flagged_waiting": sum(p["flag"] for p in q),
            "quick_waiting": sum(bool(p.get("quick")) for p in q),
            "expected_wait_new_patient_min": {f"ESI {k}": v for k, v in c["est_new"].items()},
            "alerts": [a["text"] for a in s["alerts"]], "flags_applied_automatically": s["hospital"]["auto_apply"],
            "quick_first_mode": s["hospital"]["quick_mode"],
            "fast_track": {"staff": c["ft"]["staff"], "busy": c["ft"]["busy"], "waiting": c["ft"]["waiting"], "routing": c["ft"]["routing"],
                           "codes_waiting": [p["code"] for p in s.get("ft_queue", [])][:15]},
            "shift_median_wait_min": s["stats"]["median_wait"], "shift_p90_wait_min": s["stats"]["p90_wait"]}


def t_list_waiting(ctx, a):
    q = ctx.state()["queue"]; f = (a or {}).get("filter", "all"); e = (a or {}).get("esi")
    if e: q = [p for p in q if p["esi"] == int(e)]
    if f == "flagged": q = [p for p in q if p["flag"]]
    elif f == "quick": q = [p for p in q if p.get("quick")]
    elif f == "past_target": q = [p for p in q if p["over_target"]]
    elif f == "longest": q = sorted(q, key=lambda p: -p["wait_min"])
    lim = max(1, min(int((a or {}).get("limit", 8)), 30))
    return {"count": len(q), "patients": [_row(p) for p in q[:lim]]}


def _find(ctx, code):
    m = re.search(r"(\d+)", str(code or ""))
    if not m: return None, None
    n = int(m.group(1)); s = ctx.state()
    for p in s["queue"] + s.get("ft_queue", []):
        if p["number"] == n: return p, "waiting"
    for p in s["in_consult"]:
        if p["number"] == n: return p, "in consultation"
    return None, None


def t_patient_details(ctx, a):
    p, where = _find(ctx, (a or {}).get("code"))
    if p is None: return {"error": f"No waiting or in-consultation patient {(a or {}).get('code')}."}
    i = p["inputs"]
    d = {"code": p["code"], "status": where, "esi": p["esi"], "age": i.get("age"), "sex": i.get("sex"),
         "vitals": {k: i.get(k) for k in ("pulse", "resp", "bpsys", "bpdias", "popct", "temp", "pain") if i.get(k) not in (None, "")},
         "arrived_by_ambulance": bool(i.get("ambulance")), "notable_inputs": p["notable"], "ml_flag": p["flag_status"] if p["flag"] else None,
         "risk_percentile_among_esi3to5": round(p["pct"]) if p.get("pct") is not None and p["esi"] >= 3 else None,
         "quick": bool(p.get("quick"))}
    if where == "waiting": d.update(_row(p))
    else: d.update({"in_consultation_min": round(p["elapsed_min"]), "waited_min": round(p["waited_min"]), "doctor": p.get("doctor_name")})
    return d


def t_explain_order(ctx, a):
    a = a or {}; out = {"rule": ("ESI 1, then ESI 2, then risk-flagged ESI 3-5 (top 10% critical risk), then ESI 3, 4, 5; first come "
                                  "first served within each group. Flags never move anyone above ESI 1-2.")}
    if ctx.state()["hospital"]["quick_mode"]:
        out["rule"] += (" Quick-first is ON: patients labelled QUICK go after flagged patients and before ordinary ESI 3-5, "
                        f"but ordinary patients who have waited {ctx.models['guard_min']} min go ahead of quick ones.")
    for k in ("code", "other_code"):
        if a.get(k):
            p, where = _find(ctx, a[k])
            out[a[k]] = _row(p) if p is not None and where == "waiting" else f"not in the waiting list ({where or 'not found'})"
    return out


def t_who_is_next(ctx, _):
    q = ctx.state()["queue"]
    return _row(q[0]) if q else {"message": "Nobody is waiting."}


def t_ed_overview(ctx, _):
    o = ctx.overview(); d = o["door_to_doctor"]
    last3 = o["by_hour"][-3:]
    return {"window_hours": o["window_hours"], "door_to_doctor_all": d[0], "door_to_doctor_by_esi": d[1:],
            "arrivals": o["arrivals"], "left_without_being_seen": o["lwbs"], "lwbs_pct": o["lwbs_pct"], "flags": o["flags"],
            "last_3_hours": [{"arrivals": h["arrivals"], "doctors": h["doctors"], "capacity_per_hour_estimate": h["capacity"]} for h in last3]}


def t_model_info(ctx, _):
    f, q = ctx.models["flag"], ctx.models["quick"]
    return {"ml_flag": {"meaning": "Risk of a critical outcome (ICU, operating room, cath lab or death in the ED) in the top 10% of ESI 3-5.",
                        "share_of_critical_esi3to5_caught_2022": f["critical_esi35_caught"], "precision": f["precision_of_flag"],
                        "auroc_within_esi3to5": f["auroc_esi35"], "esi_only_auroc": f["esi_only_auroc_esi35"],
                        "note": "Most flagged patients are not critical: a flag means look again."},
            "quick_label": {"meaning": q["definition"], "auroc_esi3to5_2022": q["test_auroc_esi35"], "esi_only_auroc": q["esi_only_auroc_esi35"],
                            "precision_esi3to5": q["precision_esi35"], "precision_within_esi3": q["precision_esi3"]},
            "targets_min_to_doctor": ctx.models["targets"], "wait_estimates_use_assumed_consult_min": ctx.models["service_min"],
            "data": "US national survey (NHAMCS); not validated in this hospital; prototype, not for clinical use."}


def t_my_status(ctx, _):
    s = ctx.state(); me = ctx.user["id"]
    mine = [p for p in s["in_consult"] if p["doctor_id"] == me]
    return {"role": ctx.user["role"], "auto_call_next": bool(ctx.user.get("auto_next")),
            "my_patient": ({"code": mine[0]["code"], "esi": mine[0]["esi"], "in_consultation_min": round(mine[0]["elapsed_min"])} if mine else None)}


READ = {"queue_summary": t_queue_summary, "list_waiting": t_list_waiting, "patient_details": t_patient_details,
        "explain_order": t_explain_order, "who_is_next": t_who_is_next, "ed_overview": t_ed_overview,
        "model_info": t_model_info, "my_status": t_my_status}

CODE = {"type": "string", "description": "Patient code, e.g. ED-0012"}
SCHEMAS = [
    ("queue_summary", "Counts waiting by ESI, doctors busy, longest wait, patients past target, expected waits, current alerts.", {}),
    ("list_waiting", "List waiting patients in queue order, optionally filtered.", {
        "filter": {"type": "string", "enum": ["all", "flagged", "quick", "past_target", "longest"]},
        "esi": {"type": "integer", "minimum": 1, "maximum": 5}, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}),
    ("patient_details", "Triage details, position and reason for one patient.", {"code": CODE}),
    ("explain_order", "Explain the queue rule and why one or two patients are where they are.", {"code": CODE, "other_code": CODE}),
    ("who_is_next", "The next patient a free doctor will get, with the reason.", {}),
    ("ed_overview", "Shift KPIs: door-to-doctor median and 90th percentile, left without being seen, flags, recent arrivals vs capacity.", {}),
    ("model_info", "What the scoring module's risk flag and QUICK label mean and how accurate they were on held-out data.", {}),
    ("my_status", "The signed-in user's role, current patient and whether automatic call-next is on.", {}),
    ("call_next_patient", "PROPOSE giving the next patient in queue order to the signed-in doctor (needs user confirmation).", {}),
    ("finish_my_patient", "PROPOSE finishing the signed-in doctor's current consultation (needs user confirmation).", {}),
    ("accept_flag", "PROPOSE accepting a patient's risk flag (needs user confirmation).", {"code": CODE}),
    ("dismiss_flag", "PROPOSE dismissing a patient's risk flag (needs user confirmation).", {"code": CODE}),
    ("mark_left", "PROPOSE recording that a waiting patient left without being seen (needs user confirmation).", {"code": CODE}),
    ("set_auto_next", "PROPOSE switching automatic call-next on or off for the signed-in doctor (needs user confirmation).",
     {"on": {"type": "boolean"}}),
]
REQUIRED = {"patient_details": ["code"], "accept_flag": ["code"], "dismiss_flag": ["code"], "mark_left": ["code"], "set_auto_next": ["on"]}


def tools_for(role):
    out = []
    for name, desc, props in SCHEMAS:
        if name in ACTION_ROLES and role not in ACTION_ROLES[name]:
            continue
        out.append({"name": name, "description": desc,
                    "input_schema": {"type": "object", "properties": props, "required": REQUIRED.get(name, [])}})
    return out


def describe_action(ctx, name, a):
    a = a or {}
    if name == "call_next_patient":
        n = t_who_is_next(ctx, {})
        return f"Call the next patient: {n['code']} (ESI {n['esi']}, waited {n['waited_min']} min)." if "code" in n else "Call the next patient (nobody is waiting now)."
    if name == "finish_my_patient":
        m = t_my_status(ctx, {})["my_patient"]
        return f"Finish your consultation with {m['code']}." if m else "Finish your consultation (you have no patient now)."
    if name == "set_auto_next": return f"Switch automatic call-next {'ON' if a.get('on') else 'OFF'} for you."
    code = str(a.get("code", "?")).upper()
    return {"accept_flag": f"Accept the risk flag on {code}.", "dismiss_flag": f"Dismiss the risk flag on {code}.",
            "mark_left": f"Record {code} as left without being seen."}.get(name, name)


# ------------------------------------------------------------------ Claude mode
SYSTEM = """You are the ED Queue Assistant inside an emergency department queue app (a university thesis prototype).
You help {role}s with operational questions and tasks: who is waiting, why patients are in their order, waits, KPIs,
the scoring module's risk flag and QUICK label, and queue actions. Use the tools to get facts; never invent numbers or patient codes.
Rules:
- You do not give diagnosis, treatment, investigation or dosing advice. If asked, say so in one sentence and point to
  clinical judgement, local protocols or a senior colleague. You may report triage data shown in the app.
- Actions (call next, finish, accept/dismiss flag, mark left, automatic call-next) are only PROPOSED by calling the tool;
  the user must press Confirm. Never say an action has happened. Propose at most one action per reply.
- Refer to patients only by code (ED-0012).
- The risk flag and QUICK label (the two outputs of the RAPID-Q scoring module) are estimates from US national survey data, not validated here; a flag means "look again".
- Wait estimates use assumed average consultation times.
- Be brief: a doctor reads this between patients. Lead with the answer; use short lists only when listing patients."""


def _post(payload, key):
    req = urllib.request.Request(API_URL, data=json.dumps(payload).encode(), method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.loads(r.read().decode())


POST = _post          # replaced in tests


def claude_answer(ctx, msgs):
    key = os.environ["ANTHROPIC_API_KEY"]; role = ctx.user["role"]
    conv = [{"role": m["role"], "content": m["content"]} for m in msgs]
    tools = tools_for(role); action = None; used = []
    for _ in range(MAX_STEPS):
        r = POST({"model": MODEL, "max_tokens": 1024, "system": SYSTEM.format(role=role), "tools": tools, "messages": conv}, key)
        conv.append({"role": "assistant", "content": r["content"]})
        if r.get("stop_reason") != "tool_use":
            text = "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text").strip()
            return {"reply": text or "(no answer)", "action": action, "mode": "claude", "tools_used": used}
        results = []
        for b in r["content"]:
            if b.get("type") != "tool_use": continue
            name, inp = b["name"], b.get("input") or {}; used.append(name)
            if name in ACTION_ROLES:
                if role not in ACTION_ROLES[name]:
                    res, err = {"error": "This user's role cannot do that."}, True
                elif action is None:
                    action = {"name": name, "input": inp, "summary": describe_action(ctx, name, inp)}
                    res, err = {"status": "PENDING_CONFIRMATION", "shown_to_user": action["summary"],
                                "note": "Not done yet. Tell the user briefly what will happen when they press Confirm."}, False
                else:
                    res, err = {"error": "Only one action per reply. Ask the user to confirm the first one."}, True
            elif name in READ:
                try: res, err = READ[name](ctx, inp), False
                except Exception as e: res, err = {"error": str(e)}, True
            else:
                res, err = {"error": f"unknown tool {name}"}, True
            results.append({"type": "tool_result", "tool_use_id": b["id"], "content": json.dumps(res, default=str), "is_error": err})
        conv.append({"role": "user", "content": results})
    return {"reply": "I could not finish that request. Please ask more simply.", "action": action, "mode": "claude", "tools_used": used}


# ------------------------------------------------------------------ offline helper
HELP = ("I can answer: **who is next**, **how busy are we**, **who has waited longest**, **who is past target**, "
        "**show flagged / quick patients**, **why is ED-0012 here**, **tell me about ED-0012**, **door-to-doctor / KPIs**, "
        "**how accurate is the flag**. Tasks (you confirm first): **call next**, **finish**, **accept flag ED-0012**, "
        "**dismiss flag ED-0012**, **ED-0012 left**, **auto call on / off**.")


def _fmt_rows(rows):
    return "\n".join(f"- {r['code']} ESI {r['esi']}, waited {r['waited_min']} min (target {r['target_min']})"
                     f"{' · FLAG' if r['ml_flag'] and r['ml_flag'] != 'dismissed' else ''}{' · QUICK' if r['quick'] else ''}"
                     for r in rows) or "- none"


def rule_answer(ctx, msgs):
    t = msgs[-1]["content"].strip(); lo = t.lower(); role = ctx.user["role"]
    code = re.search(r"\bed[-\s]?(\d{1,6})\b|#\s*(\d{1,6})\b", lo)
    code = f"ED-{int(code.group(1) or code.group(2)):04d}" if code else None
    say = lambda r: {"reply": r, "action": None, "mode": "offline"}
    def propose(name, inp=None):
        if role not in ACTION_ROLES[name]:
            return say(f"A {role} account can't do that.")
        return {"reply": "Please confirm:", "action": {"name": name, "input": inp or {}, "summary": describe_action(ctx, name, inp)}, "mode": "offline"}
    if CLINICAL.search(lo): return say(NO_CLINICAL)
    if re.search(r"\b(help|what can you do|commands?)\b", lo): return say(HELP)
    if re.search(r"\b(dismiss|reject|ignore)\b.*\bflag|\bflag\b.*\b(dismiss|reject)", lo):
        return propose("dismiss_flag", {"code": code}) if code else say("Which patient? e.g. *dismiss flag ED-0012*")
    if re.search(r"\b(accept|confirm|agree)\b.*\bflag|\bflag\b.*\baccept", lo):
        return propose("accept_flag", {"code": code}) if code else say("Which patient? e.g. *accept flag ED-0012*")
    if re.search(r"\b(left|walked out|lwbs|gone|leave)\b", lo) and code: return propose("mark_left", {"code": code})
    if re.search(r"\bauto", lo) and re.search(r"\b(on|start|enable)\b", lo): return propose("set_auto_next", {"on": True})
    if re.search(r"\bauto", lo) and re.search(r"\b(off|stop|disable)\b", lo): return propose("set_auto_next", {"on": False})
    if re.search(r"\b(finish|done with|discharge|end consult)", lo): return propose("finish_my_patient")
    if re.search(r"\b(call|take|see|give me)\b.*\bnext\b|\bnext patient please\b", lo): return propose("call_next_patient")
    if re.search(r"\bwhy\b", lo) and code:
        e = t_explain_order(ctx, {"code": code}); r = e.get(code)
        return say(f"{code}: position {r['position']}. {r['why_here']}" if isinstance(r, dict) else f"{code} is {r}.")
    if code:
        d = t_patient_details(ctx, {"code": code})
        if "error" in d: return say(d["error"])
        v = ", ".join(f"{k} {v}" for k, v in d["vitals"].items()) or "no vitals"
        extra = f"position {d['position']}, waited {d['waited_min']} min. {d['why_here']}" if d["status"] == "waiting" else \
                f"in consultation {d['in_consultation_min']} min with {d.get('doctor')}."
        return say(f"**{code}** ESI {d['esi']}, {float(d['age'] or 0):.0f}{d['sex'] or ''}, {v}. "
                   f"{'RISK FLAG. ' if d['ml_flag'] and d['ml_flag'] != 'dismissed' else ''}{'QUICK. ' if d['quick'] else ''}{extra}")
    if re.search(r"who('?s| is)? next|next in (line|queue)|^next\??$", lo):
        n = t_who_is_next(ctx, {})
        return say(f"Next: **{n['code']}** ESI {n['esi']}, waited {n['waited_min']} min. {n['why_here']}" if "code" in n else n["message"])
    if re.search(r"\b(past|over|beyond)\b.*\btarget|overdue|breach", lo):
        r = t_list_waiting(ctx, {"filter": "past_target", "limit": 10}); return say(f"{r['count']} past target:\n" + _fmt_rows(r["patients"]))
    if re.search(r"longest|waited (the )?most|oldest", lo):
        r = t_list_waiting(ctx, {"filter": "longest", "limit": 5}); return say("Longest waits:\n" + _fmt_rows(r["patients"]))
    if re.search(r"\bquick|fast[- ]?track", lo):
        r = t_list_waiting(ctx, {"filter": "quick", "limit": 10}); return say(f"{r['count']} labelled QUICK (likely home without blood tests or scans):\n" + _fmt_rows(r["patients"]))
    if re.search(r"accura|how good|how well|auroc|reliab|model|what does .*flag mean|what is (the|a) flag", lo):
        m = t_model_info(ctx, {}); f = m["ml_flag"]; q = m["quick_label"]
        return say(f"**Risk flag**: caught {f['share_of_critical_esi3to5_caught_2022']:.0%} of critical ESI 3-5 patients in 2022 test data; "
                   f"{f['precision']:.0%} of flagged turned out critical (a flag means look again). "
                   f"**QUICK**: {q['precision_esi3to5']:.0%} of labelled ESI 3-5 patients really went home without blood tests or scans. "
                   "US survey data, not validated here.")
    if re.search(r"\bflag", lo):
        r = t_list_waiting(ctx, {"filter": "flagged", "limit": 10}); return say(f"{r['count']} flagged waiting:\n" + _fmt_rows(r["patients"]))
    if re.search(r"door|kpi|lwbs|left without|overview|shift|today|performance", lo):
        o = t_ed_overview(ctx, {}); a = o["door_to_doctor_all"]
        return say(f"Last {o['window_hours']} h: door-to-doctor median {a['median'] or '-'} min, 90th percentile {a['p90'] or '-'} min (n={a['n']}); "
                   f"left without being seen {o['left_without_being_seen']} of {o['arrivals']} ({o['lwbs_pct']}%); "
                   f"{o['flags']['raised']} flags raised, {o['flags']['dismissed']} dismissed.")
    if re.search(r"how (many|busy)|status|summary|waiting|queue|capacity|doctors", lo):
        s = t_queue_summary(ctx, {}); by = ", ".join(f"ESI {k}: {v}" for k, v in s["waiting_by_esi"].items() if v)
        al = (" Alerts: " + " ".join(s["alerts"])) if s["alerts"] else ""
        return say(f"{s['waiting']} waiting ({by or 'none'}). Doctors busy {s['doctors_busy']}/{s['doctors_on_duty']}. "
                   f"Longest wait {s['longest_wait_min']} min; {s['past_target']} past target. "
                   f"A new ESI 3 would wait about {round(s['expected_wait_new_patient_min']['ESI 3'])} min.{al}")
    return say("I didn't catch that. " + HELP)


def answer(ctx, msgs):
    if mode() == "claude":
        if CLINICAL.search(msgs[-1]["content"]) and not re.search(r"\bflag|quick|queue|wait", msgs[-1]["content"], re.I):
            return {"reply": NO_CLINICAL, "action": None, "mode": "claude"}
        try:
            return claude_answer(ctx, msgs)
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
            out = rule_answer(ctx, msgs)
            out["reply"] = f"_(AI service unreachable: {type(e).__name__}. Offline helper answering.)_\n\n" + out["reply"]
            return out
    return rule_answer(ctx, msgs)
