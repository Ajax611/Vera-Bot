"""Vera challenge bot: rule-based, deterministic, no LLM key needed. State lives in memory."""
import os, re, time
from datetime import datetime, timezone
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Vera Bot")
START = time.time()
SCOPES = ("category", "merchant", "customer", "trigger")
ctx, convs, sent, auto_count, opted_out = {}, {}, set(), {}, set()


def get(scope, cid):
    return ctx.get((scope, cid), {}).get("payload") or {}

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def parse_time(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (AttributeError, ValueError):
        return None


@app.get("/v1/healthz")
def healthz():
    counts = {s: sum(1 for k in ctx if k[0] == s) for s in SCOPES}
    return {"status": "ok", "uptime_seconds": int(time.time() - START), "contexts_loaded": counts}

@app.get("/v1/metadata")
def metadata():
    return {"team_name": os.getenv("TEAM_NAME", "My Team"),
            "team_members": [os.getenv("MEMBER_NAME", "Your Name")],
            "model": "rule-based (no LLM)", "approach": "trigger-kind templates + reply state rules",
            "contact_email": os.getenv("CONTACT_EMAIL", "you@example.com"),
            "version": "1.0.0", "submitted_at": now_iso()}

@app.post("/v1/context")
async def context(req: Request):
    try:
        b = await req.json()
        scope, cid, ver, payload = b["scope"], b["context_id"], int(b["version"]), b["payload"]
        assert scope in SCOPES and isinstance(payload, dict)
    except Exception:
        return JSONResponse({"accepted": False, "reason": "invalid_scope",
                             "details": "need scope, context_id, version, payload"}, 400)
    cur = ctx.get((scope, cid))
    if cur and ver < cur["version"]:
        return JSONResponse({"accepted": False, "reason": "stale_version",
                             "current_version": cur["version"]}, 409)
    if not cur or ver > cur["version"]:
        ctx[(scope, cid)] = {"version": ver, "payload": payload}
    return {"accepted": True, "ack_id": f"ack_{cid}_v{ver}", "stored_at": now_iso()}


# ---------- composing proactive messages ----------
def short_name(m):
    name = m.get("identity", {}).get("name", "there")
    hit = re.match(r"(Dr\.? \w+?)(?:'s|’s|\s|$)", name)
    return hit.group(1) if hit else name

def active_offer(m):
    return next((o["title"] for o in m.get("offers", []) if o.get("status") == "active"), None)

def digest_item(cat, payload):
    if isinstance(payload.get("top_item"), dict):
        return payload["top_item"]
    items = cat.get("digest", [])
    wanted = payload.get("top_item_id") or payload.get("digest_item_id")
    if wanted:
        return next((d for d in items if d.get("id") == wanted), {})
    return items[-1] if items else {}

def customer_message(m, t, c):
    ident, p = c.get("identity", {}), t.get("payload", {})
    shop = m.get("identity", {}).get("name", "your clinic")
    hindi = "hi" in ident.get("language_pref", "")
    text = f"Hi {ident.get('name', 'there')}, {shop} here. "
    last = c.get("relationship", {}).get("last_visit")
    what = t.get("kind", "reminder").replace("_", " ")
    text += f"Your last visit was on {last}, so this is your {what}. " if last else f"A quick {what}. "
    if active_offer(m):
        text += f"Current offer: {active_offer(m)}. "
    slots = [s.get("label") if isinstance(s, dict) else s for s in p.get("available_slots", [])]
    slots = [str(s) for s in slots if s][:2]
    if slots:
        opts = ", ".join(f"{i} for {s}" for i, s in enumerate(slots, 1))
        return text + f"Reply {opts}, or STOP to opt out.", "multi_choice_slot"
    ask = "Slot book karna ho toh YES reply karein" if hindi else "Reply YES to book a slot"
    return text + f"{ask}, or STOP to opt out.", "binary_yes_stop"

def merchant_message(cat, m, t):
    kind, p = t.get("kind", "update"), t.get("payload", {})
    perf, peer = m.get("performance", {}), cat.get("peer_stats", {})
    name, offer = short_name(m), active_offer(m)
    hindi = "hi" in m.get("identity", {}).get("languages", [])
    ask = "Reply YES, main draft bhej deti hoon." if hindi else "Reply YES and I'll share a draft."
    item = digest_item(cat, p) if re.search("research|digest|regulation|compliance", kind) else {}

    if item.get("title"):
        fact = f"new item for your practice: {item['title']}"
        if item.get("trial_n"):
            fact += f" ({item['trial_n']:,}-patient trial)"
        if item.get("source"):
            fact += f". Source: {item['source']}"
    elif re.search("perf|dip|spike", kind) and perf.get("delta_7d"):
        d = perf.get("delta_7d", {})
        changes = [f"{k} {d[k + '_pct']:+.0%}" for k in ("views", "calls") if k + "_pct" in d]
        fact = f"your 7-day change: {', '.join(changes) or 'not available'}"
        if "ctr" in perf and peer.get("avg_ctr"):
            fact += f". CTR is {perf['ctr']:.1%} vs peer average {peer['avg_ctr']:.1%}"
    else:
        # Only quote values the judge actually sent; never invent.
        skip = ("merchant_id", "customer_id", "category")
        facts = [f"{k.replace('_', ' ')}: {v}" for k, v in p.items()
                 if k not in skip and not k.endswith("_id") and isinstance(v, (str, int, float))]
        fact = f"{kind.replace('_', ' ')}"
        if facts:
            fact += " (" + "; ".join(facts[:3]) + ")"
        if "views" in perf and "calls" in perf:
            fact += f". Last {perf.get('window_days', 30)} days: {perf['views']:,} views, {perf['calls']} calls"
    hook = f"I can turn this into a post featuring {offer}. " if offer else "I can turn this into a short post. "
    return f"{name}, {fact}. {hook}{ask}", "binary_yes_stop"


@app.post("/v1/tick")
async def tick(req: Request):
    b = await req.json()
    now = parse_time(b.get("now")) or datetime.now(timezone.utc)
    found = [(tid, get("trigger", tid)) for tid in b.get("available_triggers", [])]
    found.sort(key=lambda x: -int(x[1].get("urgency", 1)))
    actions, busy = [], set()
    for tid, t in found:
        p = t.get("payload", {})
        mid = t.get("merchant_id") or p.get("merchant_id")
        cid = t.get("customer_id") or p.get("customer_id")
        m = get("merchant", mid)
        key = t.get("suppression_key") or tid
        exp = parse_time(t.get("expires_at"))
        if not (t and m) or (mid, key) in sent or (mid, cid) in opted_out or (mid, cid) in busy:
            continue
        if exp and exp < now:
            continue
        cat = get("category", m.get("category_slug"))
        if cid:
            c = get("customer", cid)
            if not c or c.get("merchant_id", mid) != mid or not c.get("consent", {}).get("scope"):
                continue
            body, cta = customer_message(m, t, c)
        else:
            body, cta = merchant_message(cat, m, t)
        conv = f"conv_{mid}_{tid}"
        convs[conv] = {"bodies": [body], "mid": mid, "cid": cid}
        sent.add((mid, key))
        busy.add((mid, cid))
        kind = t.get("kind", "update")
        actions.append({"conversation_id": conv, "merchant_id": mid, "customer_id": cid,
                        "send_as": "merchant_on_behalf" if cid else "vera", "trigger_id": tid,
                        "template_name": f"vera_{kind}_v1", "template_params": [short_name(m), body],
                        "body": body, "cta": cta, "suppression_key": key,
                        "rationale": f"{kind} trigger (urgency {t.get('urgency', 1)}) using pushed facts only"})
        if len(actions) == 20:
            break
    return {"actions": actions}


# ---------- handling replies ----------
AUTO = r"thank you for (contacting|reaching)|will (respond|get back)|automated|auto[- ]?reply|team tak|jaankari ke liye"
STOP = r"\bstop\b|not interested|don'?t (message|contact)|unsubscribe|spam|useless|\bband karo\b|nahi chahiye"
LATER = r"\blater\b|\bbusy\b|tomorrow|baad mein|kal baat"
YES = r"\b(yes|yeah|ok|okay|sure|haan|confirm|send|chalega)\b|let'?s do|go ahead|judrna|join"

def decide(text, st, mid, cid):
    t = text.lower().strip()
    repeated = len(t) > 25 and t in st.get("seen", [])
    st.setdefault("seen", []).append(t)
    if re.search(STOP, t):
        opted_out.add((mid, cid))
        return {"action": "end", "rationale": "Opt-out or hostile message; stopping"}
    if re.search(AUTO, t) or repeated:
        n = auto_count[(mid, cid)] = auto_count.get((mid, cid), 0) + 1
        if n == 1:
            return {"action": "send", "cta": "binary_yes_stop", "rationale": "Likely auto-reply; one try for the owner",
                    "body": "Looks like an auto-reply. When the owner sees this, just reply YES to continue."}
        if n == 2:
            return {"action": "wait", "wait_seconds": 86400, "rationale": "Second auto-reply; back off a day"}
        return {"action": "end", "rationale": "Repeated auto-replies; no human present"}
    if re.search(LATER, t):
        return {"action": "wait", "wait_seconds": 14400, "rationale": "Asked for time"}
    offer = active_offer(get("merchant", mid))
    if cid and t in ("1", "2"):
        body = f"Got it, option {t} noted. The team will confirm your booking shortly."
    elif "gst" in t:
        body = "GST filing is outside what I can help with, so your CA is the right person. Here I can draft your next post; reply YES for it."
    elif re.search(YES, t):
        if cid:
            body = "Great, noted. Please share the day and time you prefer, and the team will confirm."
        elif st.get("drafted"):
            body = "Confirmed. Your draft above is final and ready to copy into your next post."
        else:
            st["drafted"] = True
            promo = offer or "Book your visit with us"
            body = f"Great, next step: here is your draft. \"{promo}. Message us to book your slot.\" Reply CONFIRM to finalise."
    else:
        body = "Noted. I can only work from your account details here. Reply YES for a ready draft, or STOP to end."
    return {"action": "send", "body": body, "cta": "open_ended", "rationale": "Acts on the reply and gives one next step"}

@app.post("/v1/reply")
async def reply(req: Request):
    b = await req.json()
    conv = b.get("conversation_id", "unknown")
    st = convs.setdefault(conv, {"bodies": [], "mid": b.get("merchant_id"), "cid": b.get("customer_id")})
    out = decide(b.get("message", ""), st, b.get("merchant_id") or st["mid"], b.get("customer_id") or st["cid"])
    if out["action"] == "send":
        if out["body"] in st["bodies"]:
            return {"action": "end", "rationale": "Nothing new to add; avoiding a repeat"}
        st["bodies"].append(out["body"])
    return out

@app.post("/v1/teardown")
def teardown():
    for store in (ctx, convs, sent, auto_count, opted_out):
        store.clear()
    return {"ok": True}
