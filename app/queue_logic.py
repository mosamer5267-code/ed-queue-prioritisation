"""Queue ordering and wait-time estimates (pure functions, no database).

Ordering = "protected promote" from the thesis:
  ESI 1, ESI 2, then model-flagged ESI 3-5, then the rest by ESI, first come first served in each tier.

Wait estimates replay the queue forward in time: every doctor on duty takes the next patient in order
as soon as they are free, and each consultation lasts the average time for that ESI level. The average
times are ASSUMPTIONS (see SERVICE_MIN) and can be changed in one place.
"""
import heapq

# average doctor time per patient in minutes, by ESI level (thesis simulation assumptions)
SERVICE_MIN = {1: 40, 2: 30, 3: 22, 4: 14, 5: 10}
MIN_REMAINING = 5          # a consultation that has run past its average is assumed to need 5 more minutes
PROMOTED = 350             # between ESI 3 (300) and ESI 2 (400)

# target time from arrival to doctor, minutes, by ESI level (1 immediate, 2 within 10, 3 within 30, 4 within 60,
# 5 within 120). These are ASSUMED display targets, not taken from a verified source. They are display targets only,
# they do not change the queue order, and each hospital should replace them with its own policy.
TARGET_MIN = {1: 0, 2: 10, 3: 30, 4: 60, 5: 120}


def base_priority(esi):
    return 100 * (6 - esi)


def is_promoted(p, auto_apply):
    return bool(p["esi"] >= 3 and p["flag"] and p["flag_status"] != "dismissed"
                and (auto_apply or p["flag_status"] == "accepted"))


def effective_priority(p, auto_apply):
    return PROMOTED if is_promoted(p, auto_apply) else base_priority(p["esi"])


QUICK_LEVEL = 325          # quick-first mode: predicted-quick ESI 3-5, between promoted (350) and ordinary ESI 3 (300)
GUARDED = 330              # quick-first mode: ordinary ESI 3-5 that has waited GUARD_MIN or more goes ahead of quick ones
GUARD_MIN = 30


FT_ROUTING = ("off", "esi45", "quick")


def ft_route(esi, flag, quick, routing):
    """Stream at registration. ESI 1-2 and risk-flagged patients always stay in the main ED.
    esi45: ESI 4-5 go to fast track (the usual rule). quick: patients with the QUICK label go (ESI 3-5)."""
    if routing == "off" or esi is None or esi < 3 or flag:
        return "main"
    if routing == "esi45":
        return "ft" if esi >= 4 else "main"
    return "ft" if quick else "main"


def ft_order(waiting):
    """Fast-track queue: first come first served."""
    return sorted(waiting, key=lambda p: (p["arrival_ts"], p["id"]))


def quick_priority(p, auto_apply, quick_mode, now):
    pr = effective_priority(p, auto_apply)
    if not quick_mode or pr >= PROMOTED or p["esi"] < 3:
        return pr
    if p.get("quick"):
        return QUICK_LEVEL
    if now is not None and (now - p["arrival_ts"]) / 60 >= GUARD_MIN:
        return GUARDED
    return pr


def order(waiting, auto_apply=True, quick_mode=False, now=None):
    """Protected promote. With quick_mode: predicted-quick ESI 3-5 patients go after flagged patients and before ordinary
    ESI 3-5, except that ordinary ESI 3-5 patients who have waited GUARD_MIN minutes go first (the aging guard tested
    in the simulation; without it complex patients were starved)."""
    return sorted(waiting, key=lambda p: (-quick_priority(p, auto_apply, quick_mode, now), p["arrival_ts"], p["id"]))


def baseline_order(waiting):
    return sorted(waiting, key=lambda p: (-base_priority(p["esi"]), p["arrival_ts"], p["id"]))


def estimate_waits(ordered_waiting, in_consult, doctors, now):
    """Minutes until each waiting patient starts, given `doctors` doctors on duty.

    Returns {patient_id: minutes}.
    """
    heap = []
    for c in in_consult:
        elapsed = (now - c["started_ts"]) / 60
        heapq.heappush(heap, max(SERVICE_MIN[c["esi"]] - elapsed, MIN_REMAINING))
    for _ in range(max(doctors - len(in_consult), 0)):
        heapq.heappush(heap, 0.0)
    while len(heap) > max(doctors, 1):          # fewer doctors on duty than consultations running
        heapq.heappop(heap)
    out = {}
    for p in ordered_waiting:
        start = heapq.heappop(heap)
        out[p["id"]] = start
        heapq.heappush(heap, start + SERVICE_MIN[p["esi"]])
    return out


def estimate_new_arrival(waiting, in_consult, doctors, now, auto_apply=True, levels=(2, 3, 4), quick_mode=False):
    """Expected wait (minutes) for an ordinary, unflagged patient arriving right now at each ESI level."""
    res = {}
    for e in levels:
        ghost = {"id": 10**12, "esi": e, "flag": False, "flag_status": "pending", "arrival_ts": now + 1, "quick": False}
        o = order(list(waiting) + [ghost], auto_apply, quick_mode, now)
        res[e] = estimate_waits(o, in_consult, doctors, now)[ghost["id"]]
    return res


def reason(p, auto_apply, moved_up, quick_mode=False, now=None):
    """One plain-language sentence saying why the patient sits where they do."""
    if p["esi"] <= 2:
        return f"ESI {p['esi']}: always seen before ESI 3-5. Model flags never move anyone above this band."
    if is_promoted(p, auto_apply):
        how = "accepted by staff" if p["flag_status"] == "accepted" else "applied automatically"
        gain = f", {moved_up} place{'s' if moved_up != 1 else ''} ahead of plain ESI order" if moved_up > 0 else ""
        return f"Moved up: risk flag (risk in the top 10% of ESI 3-5), {how}{gain}. Still behind every ESI 1-2 patient."
    qp = quick_priority(p, auto_apply, quick_mode, now)
    if qp == QUICK_LEVEL:
        return ("Quick-first: likely sent home without blood tests or scans, so seen ahead of ordinary ESI 3-5. "
                f"Anyone ordinary who has waited {GUARD_MIN} min still goes first.")
    if qp == GUARDED:
        return f"Waited over {GUARD_MIN} min: now ahead of quick patients (guard so complex patients are not left behind)."
    if p["flag"] and p["flag_status"] == "dismissed":
        return "Flag dismissed by staff: back in normal ESI order, first come first served."
    if p["flag"]:
        return "Flagged, waiting for a nurse or doctor to accept it. Normal ESI order until accepted."
    return f"Normal order: ESI {p['esi']}, first come first served."
