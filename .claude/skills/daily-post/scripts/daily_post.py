#!/usr/bin/env python3
"""daily-post: publish approved videos through the official Buffer API (run by GitHub Actions).  stdlib only.

Safety rules enforced IN CODE (not just in the docs):
  * dry run is the default; live needs LIVE=1 AND a manual workflow run AND schema_verified=true in config.json
  * the owner approves an exact batch: the preview prints a plan hash; live refuses unless --approved-plan equals the hash of the batch being posted
  * until live_test_passed=true only ONE video may be posted (then the owner confirms it is live before more are scheduled)
  * never post twice: the ledger entry is written BEFORE the request; an ambiguous failure marks it `unknown`, which blocks any retry until `reconcile` finds the post in Buffer
  * the Buffer key is read ONLY from the environment variable BUFFER_API_KEY; it is never printed, logged, or taken from argv
  * only videos with a manifest whose `approved_on` is set (created by `prepare` from videos/<id>/publish/APPROVED_TO_POST)
  * max 4 posts per channel per New York day; one post per (video, channel), ever (ledger)
  * Instagram needs --confirm-instagram <ids> that exactly matches the Instagram posts about to be made; never on a schedule trigger
  * a hosted video is removed from the site ONLY after Buffer reports that post as `sent`
  * no video is ever committed to git (tests + the workflow check this)

Commands:  prepare <id> | plan | fetch | stage | verify-urls | publish | cleanup
"""
import argparse, datetime as dt, hashlib, json, os, shutil, subprocess, sys, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(os.environ.get("DAILY_POST_ROOT") or Path(__file__).resolve().parents[4])
QDIR = ROOT / "queue" / "daily-post"
CONFIG, LEDGER, MANI = QDIR / "config.json", QDIR / "ledger.json", QDIR / "manifests"
CHANNELS = ("youtube", "tiktok", "instagram")
NY = ZoneInfo("America/New_York")
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v", ".mkv")


class Definite(Exception):
    """Buffer answered and refused: no post was created, so a retry is safe."""


class Refuse(Exception):
    """A safety rule stopped the run. Nothing was posted."""


def today(): return dt.datetime.now(NY).date().isoformat()
def load(p, default=None): return json.loads(Path(p).read_text()) if Path(p).exists() else default
def save(p, obj): Path(p).parent.mkdir(parents=True, exist_ok=True); Path(p).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")
def cfg(): return load(CONFIG, {})
def ledger(): return load(LEDGER, [])
def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ manifests
def manifests():
    out = {}
    for p in sorted(MANI.glob("*.json")):
        m = json.loads(p.read_text()); out[m["id"]] = m
    return out


HASHTAG_POOL = QDIR / "hashtag_pool.json"


def topic_tags(post_tags, pool):
    tags = [t.lower().lstrip("#") for t in post_tags]; gen = set(pool["generic"]); cats = [t for t in tags if t in pool["categories"]]
    topic = next((t for t in tags if t not in gen and t not in pool["categories"]), None) or (cats[0] if cats else "howitworks")
    cat = next((t for t in cats if t != topic), None) or ("howitworks" if topic != "howitworks" else "science")
    return topic, cat


def pick_hashtags(post_tags, pool, channel, ai_label=False):
    """Owner format 2026-11-29. YouTube: #fyp #viral + 1 topic tag. TikTok: #fyp #viral #aivoice + 2 topic tags (topic, category)."""
    topic, cat = topic_tags(post_tags, pool)
    if channel == "youtube": out = pool["youtube_fixed"] + [topic]
    else: out = pool["tiktok_fixed"] + [topic, cat]
    return list(dict.fromkeys(out))


def build_captions(post, ai_line, pool, ai_label=False):
    """One short hook line (under 80 characters), then the hashtags. Nothing else. If this video needs an AI label, YouTube also carries the disclosure line."""
    hook = " ".join(post["hook"].split()); out = {}
    for ch in ("youtube", "tiktok"):
        tags = pick_hashtags(post["hashtags"], pool, ch); extra = f"{ai_line}\n\n" if (ai_label and ch == "youtube") else ""
        out[ch] = {"tags": tags, "text": f"{hook}\n\n{extra}" + " ".join("#" + t for t in tags)}
    return out


def ai_label_needed(vid):
    """No label ONLY for clearly animated videos with a generic, non-cloned voice (channel.json). Anything else, or config.json `ai_label: true`, keeps the AI flag and disclosure line."""
    ch = load(ROOT / "channel.json", {}); cfgv = load(ROOT / "videos" / vid / "config.json", {})
    return bool(cfgv.get("ai_label")) or cfgv.get("voice") not in ch.get("generic_voices", []) or bool(cfgv.get("realistic_content"))


def cmd_captions(a, buf=None):
    """python daily_post.py captions --only <video folder names...>: write per-platform captions (with hashtags) into publish/post.json."""
    pool = load(HASHTAG_POOL); ai = load(ROOT / "channel.json", {}).get("ai_disclosure_line", "AI narration: the voiceover is synthetic.")
    for vid in a.only or []:
        pj = ROOT / "videos" / vid / "publish" / "post.json"; post = load(pj)
        if not post.get("hook"): raise Refuse(f"{vid}: publish/post.json needs a `hook` (one short line, under 80 characters)")
        label = ai_label_needed(vid); cap = build_captions(post, ai, pool, label); post["ai_label"] = label
        post["captions"] = {ch: v["text"] for ch, v in cap.items()}; post["hashtags_by_channel"] = {ch: v["tags"] for ch, v in cap.items()}; post["hashtag_pool_as_of"] = pool["as_of"]; save(pj, post)
        print(f"== {vid}\n-- YouTube description:\n{cap['youtube']['text']}\n-- TikTok caption:\n{cap['tiktok']['text']}\n")
    return 0


def prepare(vid):
    """Local only. Build the manifest for an approved video. Refuses if it was not approved for posting."""
    vd = ROOT / "videos" / vid
    mark = vd / "publish" / "APPROVED_TO_POST"
    if not mark.exists(): raise Refuse(f"{vid}: no publish/APPROVED_TO_POST. The owner must say 'Approved for posting: {vid[:3]}' first.")
    post = load(vd / "publish" / "post.json"); mp4 = vd / "final.mp4"
    if not mp4.exists(): raise Refuse(f"{vid}: final.mp4 missing")
    if (vd / "HOLD").exists(): raise Refuse(f"{vid}: HELD ({(vd / 'HOLD').read_text().strip()})")
    qa = load(vd / "qa_gate.json")
    if not qa or not qa.get("passed"): raise Refuse(f"{vid}: the QA gate has not passed. Run: python tools/qa_gate.py videos/{vid}")
    if qa.get("final_sha256") != sha256(mp4): raise Refuse(f"{vid}: final.mp4 changed since the QA gate ran; run the gate again")
    pr = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name:format=duration",
                                             "-of", "json", str(mp4)]))
    w, h, dur = pr["streams"][0]["width"], pr["streams"][0]["height"], float(pr["format"]["duration"])
    if (w, h) != (1080, 1920): raise Refuse(f"{vid}: expected 1080x1920, got {w}x{h}")
    tags = " ".join("#" + t for t in post["hashtags"][:5])
    ai = load(ROOT / "channel.json", {}).get("ai_disclosure_line", "AI narration: the voiceover is synthetic.")
    m = {"id": vid, "approved_on": (mark.read_text().strip().splitlines() or [today()])[0][:40], "asset": f"{vid}.mp4", "sha256": sha256(mp4), "size": mp4.stat().st_size,
         "duration_s": round(dur, 2), "cover_offset_ms": int(float(post.get("cover_time_s", 1)) * 1000), "title": post["title"][:100],
         "captions": post["captions"], "caption": post["captions"]["youtube"], "ai_generated": bool(post.get("ai_label")), "channels": list(CHANNELS),
         "qa": {"passed": True, "final_sha256": qa["final_sha256"], "checked_at": qa["checked_at"], "checks": len(qa["checks"])}}
    save(MANI / f"{vid}.json", m)
    return m


# ------------------------------------------------------------------ planning (pure, no network)
def pending_ids(led):
    """videos that must stay hosted: any ledger entry Buffer has NOT confirmed as sent."""
    return sorted({e["id"] for e in led if e["status"] != "sent"})


def make_plan(c, mans, led, day=None, only=None):
    day = day or today(); cap = int(c.get("max_per_channel_per_day", 4)); plan, skipped = [], []
    count = {ch: sum(1 for e in led if e["channel"] == ch and e["day"] == day and e["status"] != "error") for ch in CHANNELS}
    for vid, m in mans.items():
        if only and vid not in only: continue
        if not m.get("approved_on"): skipped.append((vid, "*", "not approved for posting")); continue
        qa = m.get("qa") or {}
        if not qa.get("passed") or qa.get("final_sha256") != m["sha256"]: skipped.append((vid, "*", "QA gate not passed for this exact file")); continue
        hold = c.get("hold_from")
        if hold and vid[:3].isdigit() and int(vid[:3]) >= int(hold): skipped.append((vid, "*", f"HELD by owner: videos {hold} onward wait for the signature-sound decision")); continue
        for ch in m["channels"]:
            if c.get("channels", {}).get(ch, {}).get("paused"): skipped.append((vid, ch, "channel PAUSED after repeated platform flags")); continue
            if not c.get("channels", {}).get(ch, {}).get("enabled"): skipped.append((vid, ch, "channel disabled in config")); continue
            if any(e["id"] == vid and e["channel"] == ch and e["status"] != "error" for e in led): skipped.append((vid, ch, "duplicate: already in ledger")); continue
            if count[ch] >= cap: skipped.append((vid, ch, f"daily cap {cap} reached for {ch}")); continue
            count[ch] += 1; plan.append({"id": vid, "channel": ch})
    return plan, skipped


def public_url(c, m): return c["pages_base_url"].rstrip("/") + "/media/" + m["asset"]


def render_plan(c, mans, plan, skipped, live):
    L = [f"MODE: {'LIVE' if live else 'DRY RUN (nothing is sent; no network calls)'}  | day {today()} (New York)"]
    for p in plan:
        m = mans[p["id"]]
        L.append(f"  WOULD POST  {p['id']} -> {p['channel']}   url={public_url(c, m)}   cover@{m['cover_offset_ms']}ms   {m['duration_s']}s   sha256={m['sha256'][:12]}")
        L.append("      caption: " + m["caption"].replace("\n", " | ")[:160] + "...")
    for s in skipped: L.append(f"  SKIP        {s[0]} {s[1]}: {s[2]}")
    if not plan: L.append("  nothing to post")
    return "\n".join(L)


def caption_for(m, ch): return (m.get("captions") or {}).get(ch) or m["caption"]


def plan_hash(c, mans, plan):
    rows = [[p["id"], p["channel"], mans[p["id"]]["sha256"], hashlib.sha256(caption_for(mans[p["id"]], p["channel"]).encode()).hexdigest()[:12], mans[p["id"]].get("publish_at") or c["buffer"].get("mode", "")] for p in plan]
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()[:12]


VISIBILITY = {"youtube": "public (set explicitly in the post)", "instagram": "public (Instagram posts are always public; the account must be a professional account, not a personal profile)",
              "tiktok": "NOT CONFIRMED: Buffer's API has no visibility setting; depends on TikTok/Buffer app status and your account"}


def preview_text(c, mans, plan, skipped):
    mode = c["buffer"].get("mode", "shareNow"); L = []
    for vid in sorted({p["id"] for p in plan}):
        m = mans[vid]
        L += [f"=== {vid}: {m['title']} ({m['duration_s']} s) ===", f"video   : {m['asset']}  sha256 {m['sha256'][:12]}  ({m['size']//1048576} MB)",
              f"cover   : frame at {m['cover_offset_ms']/1000:.0f} s (Buffer picks a frame; it takes no cover image)", "captions: (per platform, exactly what is sent as `text`)"]
        for ch_ in sorted({p["channel"] for p in plan if p["id"] == vid}): L.append(f"  [{ch_}]\n    " + caption_for(m, ch_).replace("\n", "\n    "))
        for p in plan:
            if p["id"] != vid: continue
            ch = c["channels"][p["channel"]]
            when = {"shareNow": "publish now", "addToQueue": "next Buffer queue slot", "customScheduled": m.get("publish_at") or c["buffer"].get("due_at", "?")}.get(mode, mode)
            L.append(f"post to : {p['channel'].upper()} account '{ch.get('name', '?')}' | visibility: {VISIBILITY[p['channel']]} | when: {when} | automatic publishing")
        L.append("")
    for sk in skipped: L.append(f"(not included) {sk[0]} {sk[1]}: {sk[2]}")
    L.append(f"PLAN HASH {plan_hash(c, mans, plan)}   (live run posts exactly this and nothing else)")
    return "\n".join(L)


def cmd_preview(a, buf=None):
    c, mans, led = cfg(), manifests(), ledger(); plan, skipped = make_plan(c, mans, led, only=a.only)
    if not c.get("buffer", {}).get("live_test_passed"): plan = plan_first_video(plan)
    print(preview_text(c, mans, plan, skipped)); return 0


def plan_first_video(plan):
    if not plan: return plan
    first = sorted({p["id"] for p in plan})[0]; return [p for p in plan if p["id"] == first]


def instagram_ids(plan): return sorted({p["id"] for p in plan if p["channel"] == "instagram"})


# ------------------------------------------------------------------ Buffer (the only network code that uses the key)
class SchemaUnverified(Refuse): pass


class Buffer:
    """Thin client. The GraphQL documents live in buffer_schema.py and MUST be filled in from Buffer's official docs
    (developers.buffer.com) and tested before schema_verified is set to true. Until then every call refuses."""
    def __init__(self, c, transport=None, read_only=False):
        self.c = c; self.transport = transport
        if not read_only and not c.get("buffer", {}).get("schema_verified"): raise SchemaUnverified("buffer.schema_verified is false: the Buffer GraphQL documents are not verified yet")
        import buffer_schema as S; self.S = S

    def _key(self):
        k = os.environ.get("BUFFER_API_KEY")
        if not k: raise Refuse("BUFFER_API_KEY is not set (add it as a GitHub Actions secret)")
        return k

    def call(self, doc, variables):
        self.calls = getattr(self, "calls", 0) + 1
        if self.transport: return self.transport(doc, variables)
        req = urllib.request.Request(self.c["buffer"]["endpoint"], json.dumps({"query": doc, "variables": variables}).encode(),
                                     {"Content-Type": "application/json", "Authorization": "Bearer " + self._key()})
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return json.load(r)
        except urllib.error.HTTPError as e: raise Refuse(f"Buffer HTTP {e.code}")          # body not echoed (could contain request data)
        except Exception as e: raise Refuse("Buffer request failed: " + type(e).__name__)

    def create_post(self, m, channel, url, channel_id):
        try: return self.S.create_post(self, m, channel, url, channel_id)      # returns Buffer post id
        except RuntimeError as e: raise Definite(str(e))                       # Buffer's typed refusal: nothing was created
        # any other failure (timeout, HTTP error) raises Refuse = ambiguous: the caller marks the entry `unknown`

    def find_post(self, channel_id, caption, url):
        try: return self.S.find_post(self, channel_id, caption, url)
        except RuntimeError as e: raise Refuse(str(e))

    def post_status(self, post_id):
        try: return self.S.post_status(self, post_id)   # draft | needs_approval | scheduled | sending | sent | error
        except RuntimeError as e: raise Refuse(str(e))


# ------------------------------------------------------------------ commands
def cmd_plan(a, buf=None):
    c, mans, led = cfg(), manifests(), ledger(); live = os.environ.get("LIVE") == "1" and a.live
    plan, skipped = make_plan(c, mans, led, only=a.only)
    print(render_plan(c, mans, plan, skipped, live)); return 0


def summary_text(plan):
    by = {ch: sorted(p["id"] for p in plan if p["channel"] == ch) for ch in CHANNELS}
    ig = by["instagram"]
    return ("NOTHING TO POST" if not plan else f"VIDEOS {','.join(sorted({p['id'] for p in plan}))} | YouTube: {','.join(by['youtube']) or '-'} | TikTok: {','.join(by['tiktok']) or '-'} | "
            + (f"INSTAGRAM (PUBLIC): {','.join(ig)}" if ig else "Instagram: none"))


def cmd_summary(a, buf=None):
    """One line for the approval step: which video ids go where, and which go to Instagram. Writes GITHUB_OUTPUT when run in Actions."""
    plan, _ = make_plan(cfg(), manifests(), ledger(), only=a.only); line = summary_text(plan); print(line)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f: f.write(f"summary={line}\nig={','.join(instagram_ids(plan))}\ncount={len(plan)}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f: f.write("### Approval summary\n\n" + line + "\n")
    return 0


def cmd_publish(a, buf=None):
    c, mans, led = cfg(), manifests(), ledger()
    live = os.environ.get("LIVE") == "1" and a.live
    plan, skipped = make_plan(c, mans, led, only=a.only); b = c.get("buffer", {})
    if not b.get("live_test_passed"): plan = plan_first_video(plan)          # first real post: ONE video only
    if not live:
        print(render_plan(c, mans, plan, skipped, False)); print("PLAN HASH", plan_hash(c, mans, plan)); print("Dry run: no post was created."); return 0
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule": raise Refuse("live posting is not allowed on a schedule trigger; run the workflow manually")
    if a.approved_plan != plan_hash(c, mans, plan): raise Refuse(f"the batch changed since the owner approved it (hash {plan_hash(c, mans, plan)} != approved {a.approved_plan}); nothing was posted")
    if [e for e in led if e["status"] in ("creating", "unknown")]: raise Refuse("a previous post is unresolved (creating/unknown): run reconcile first; nothing was posted")
    need = instagram_ids(plan)
    if need and sorted(x for x in (a.confirm_instagram or "").split(",") if x) != need:
        raise Refuse(f"Instagram posts are always public. To post {need} pass --confirm-instagram {','.join(need)} (the owner must confirm in chat first)")
    buf = buf or Buffer(c)
    print(render_plan(c, mans, plan, skipped, True))
    for p in plan:
        m = mans[p["id"]]; ch = p["channel"]; chid = c["channels"][ch]["channelId"]
        if not chid or chid == "UNSET": raise Refuse(f"channelId for {ch} is not set in config.json")
        entry = {"id": p["id"], "channel": ch, "day": today(), "buffer_post_id": None, "status": "creating", "created": dt.datetime.now(NY).isoformat(timespec="seconds")}
        led.append(entry); save(LEDGER, led)                                  # written BEFORE the request: a crash can never lead to a blind retry
        entry["text_sha"] = hashlib.sha256(caption_for(m, ch).strip().encode()).hexdigest()[:16]; entry["hashtags_sent"] = len([w for w in caption_for(m, ch).split() if w.startswith("#")]); save(LEDGER, led)
        try: pid = buf.create_post(m, ch, public_url(c, m), chid)
        except Definite as e: entry["status"] = "error"; entry["note"] = str(e)[:200]; save(LEDGER, led); print(f"  FAILED {p['id']} -> {ch}: {e}"); continue
        except Refuse as e: entry["status"] = "unknown"; entry["note"] = str(e)[:200]; save(LEDGER, led); print(f"  UNKNOWN {p['id']} -> {ch}: {e}. Not retried."); return 3
        entry["buffer_post_id"] = pid; entry["status"] = "scheduled"; save(LEDGER, led); print(f"  created {p['id']} -> {ch} (Buffer post {pid})")
    return 0


def cmd_channels(a, buf=None):
    """Read-only: list organizations and channels (id, name, service, type) and say whether each can publish automatically. Never posts."""
    buf = buf or Buffer(cfg(), read_only=True); lines = []
    try: res = buf.S.list_channels(buf)
    except RuntimeError as e: raise Refuse(str(e))
    for oid, oname, chans in res:
        lines.append(f"ORG {oid}  {oname}")
        for ch in chans:
            svc, typ = ch.get("service"), ch.get("type")
            auto = "REMINDER ONLY (personal Instagram profile: switch to a Creator/Business account)" if (svc == "instagram" and typ == "profile") else "automatic publishing possible"
            lines.append(f"  {svc:10} id={ch['id']}  name={ch.get('displayName') or ch.get('name')}  type={typ}  mobile-app-device={ch.get('hasActiveMemberDevice')}  -> {auto}")
    print("\n".join(lines))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f: f.write("### Buffer channels (ids are not secret)\n```\n" + "\n".join(lines) + "\n```\n")
    return 0


# ------------------------------------------------------------------ automatic daily posting (owner standing approval, 2026-11-28)
def platform_ok(m, ch):
    """Per-platform rules on top of the QA gate (which must already have passed for this exact file)."""
    if ch == "youtube": return len(m["title"]) <= 100 and 3 <= m["duration_s"] <= 90
    if ch == "tiktok": return len(m["caption"]) <= 2200 and 3 <= m["duration_s"] <= 600
    if ch == "instagram": return len(m["caption"]) <= 2196 and 3 <= m["duration_s"] <= 90
    return False


def vnum(vid): return int(vid[:3])


def posted_on(led, vid, ch): return any(e["id"] == vid and e["channel"] == ch and e["status"] != "error" for e in led)


def eligible(c, m, ch, led, assets, confirmed):
    if not m.get("approved_on") or not (m.get("qa") or {}).get("passed") or m["qa"].get("final_sha256") != m["sha256"]: return "not approved / QA not passed for this file"
    hold = c.get("hold_from")
    if hold and vnum(m["id"]) >= int(hold): return "held (signature sound undecided)"
    if vnum(m["id"]) < int(c.get("auto", {}).get("start_number", 2)): return "before start number"
    if not platform_ok(m, ch): return f"fails {ch} platform rules"
    if posted_on(led, m["id"], ch): return "already posted on this platform"
    if assets is not None and assets.get(m["asset"]) != m["size"]: return "video file not in the release (or wrong size)"
    return None


def auto_plan(c, mans, led, assets, now, confirmed):
    """Pure. now = aware datetime. Returns (items, notes, days_ready). Each item: id, channel, slot, due (UTC ISO) or test=True (immediate)."""
    A = c.get("auto", {}); tz = ZoneInfo(A.get("timezone", "America/New_York")); now = now.astimezone(tz); items, notes = [], []
    # 1. owner-approved live test: one video, one channel, immediately
    for ch, cc in c["channels"].items():
        tv = cc.get("test_video")
        if tv and cc.get("enabled") and tv in mans and not posted_on(led, tv, ch) and (mans[tv].get("qa") or {}).get("passed") and platform_ok(mans[tv], ch):
            items.append({"id": tv, "channel": ch, "slot": "test", "test": True})
    # 2. daily slots, only for platforms whose 001 post is confirmed
    day = now.date(); plan_after = dt.time.fromisoformat(A.get("plan_after", "06:00")); cap = int(c.get("max_per_channel_per_day", 4)); per_day = int(A.get("daily_per_channel", 3))
    live_channels = [ch for ch, cc in c["channels"].items() if cc.get("enabled") and cc.get("daily_enabled") and not cc.get("paused") and confirmed.get(ch)]
    for ch in c["channels"]:
        if c["channels"][ch].get("paused"): notes.append(f"{ch}: PAUSED after repeated platform flags")
        elif c["channels"][ch].get("daily_enabled") and not confirmed.get(ch): notes.append(f"{ch}: daily posting waits for its 001 post to be confirmed")
    look = int(A.get("lookahead_days", 0))       # GitHub cron runs can be hours apart: plan tomorrow's slots too, so one missed run never loses a slot
    for off in range(look + 1):
        d = day + dt.timedelta(days=off)
        if off == 0 and now.time() < plan_after: continue
        for i, s in enumerate(A.get("slots", ["12:00", "15:00", "18:00"])[:per_day]):
            hh, mm = map(int, s.split(":")); due = dt.datetime.combine(d, dt.time(hh, mm), tz); key = f"{d}T{s}"
            for ch in live_channels:
                if any(e["channel"] == ch and e.get("slot") == key for e in led): continue                   # this slot is already done on this platform
                on_day = sum(1 for e in led if e["channel"] == ch and (e.get("slot", "")[:10] or e["day"]) == str(d) and e["status"] != "error") + sum(1 for x in items if x["channel"] == ch and not x.get("test") and x["slot"][:10] == str(d))
                if on_day >= min(cap, per_day): continue                                                      # never more than 4 a day per platform
                if due <= now + dt.timedelta(minutes=int(A.get("min_lead_minutes", 20))): notes.append(f"{ch} {key}: slot already too close or past; skipped (no catch-up posts)"); continue
                taken = {x["id"] for x in items if x["channel"] == ch}
                for vid in sorted(mans, key=vnum):
                    why = eligible(c, mans[vid], ch, led, assets, confirmed)
                    if vid in taken or why: continue
                    items.append({"id": vid, "channel": ch, "slot": key, "due": due.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}); break
                else: notes.append(f"{ch} {key}: no eligible video; slot skipped (no filler)")
    # 3. stock: eligible, unposted, in number order, per platform
    ready = {ch: [v for v in mans if eligible(c, mans[v], ch, led, assets, confirmed) is None] for ch in c["channels"] if c["channels"][ch].get("enabled")}
    days = min((len(v) // max(1, per_day) for v in ready.values()), default=0)
    return items, notes, days, ready


PACKS = QDIR / "packs.json"


def pack_members(packs, assets):
    """{member file name: size} of videos available through ZIP packs that are present in the release with the registered size AND were verified (test rule)."""
    out = {}
    for name, p in (packs or {}).items():
        if assets and assets.get(name) == p["size"] and p.get("verified") is True: out.update(p["members"])
    return out


def merged_assets(assets, packs):
    if assets is None: return None
    m = dict(assets)
    for fname, meta in pack_members(packs, assets).items(): m.setdefault(fname, meta["size"])
    return m


def find_pack(packs, fname):
    return next((n for n, p in (packs or {}).items() if fname in p["members"]), None)


def extract_member(zpath, member, out):
    with zipfile.ZipFile(zpath) as z:
        info = z.getinfo(member); dst = Path(out) / Path(member).name
        with z.open(info) as src, open(dst, "wb") as f: shutil.copyfileobj(src, f)
    return dst


def build_pack(name, ids, out_dir):
    """Local: store the final.mp4 of each id in <out_dir>/<name> (ZIP_STORED: videos do not compress) and register it. Never re-encodes a file."""
    mans = manifests(); packs = load(PACKS, {}); members = {}; zp = Path(out_dir) / name
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
        for vid in ids:
            m = mans[vid]; src = ROOT / "videos" / vid / "final.mp4"
            if sha256(src) != m["sha256"]: raise Refuse(f"{vid}: final.mp4 does not match its manifest")
            z.write(src, m["asset"]); members[m["asset"]] = {"size": m["size"], "sha256": m["sha256"]}
    packs[name] = {"size": zp.stat().st_size, "sha256": sha256(zp), "members": members, "verify": True, "verified": None}
    save(PACKS, packs); return zp


def cmd_pack(a, buf=None):
    ids = a.only or []; name = a.out or "pack.zip"
    if not ids: raise Refuse("usage: pack --out <pack-name.zip> --media-dir <dir> --only <video ids...>")
    zp = build_pack(name, ids, a.media_dir or "."); print(f"{zp}  {zp.stat().st_size} bytes  members: {len(ids)}  sha256 {sha256(zp)[:12]}"); return 0


def cmd_pack_verify(a, buf=None):
    """In Actions: for each registered pack that is in the release but not verified, download it, extract every member and check sizes and sha256."""
    c = cfg(); packs = load(PACKS, {}); assets = release_assets(c) or {}; changed = False
    for name, p in packs.items():
        if p.get("verified") is not None or assets.get(name) != p["size"]: continue
        tmp = Path("pack_tmp"); tmp.mkdir(exist_ok=True); ok = True
        try:
            zl = download_asset(c, name, tmp / name)
            for member, meta in p["members"].items():
                dst = extract_member(zl, member, tmp)
                if dst.stat().st_size != meta["size"] or sha256(dst) != meta["sha256"]: ok = False; print("MISMATCH", member)
                dst.unlink()
        except Exception as e: ok = False; print("pack verify failed:", type(e).__name__)
        p["verified"] = ok; p["verified_at"] = dt.datetime.now(NY).isoformat(timespec="minutes"); changed = True
        print(f"pack {name}: {'VERIFIED' if ok else 'FAILED'} ({len(p['members'])} members)")
        if not ok: alert(f"Pack {name} FAILED verification; its videos will not be used.")
        shutil.rmtree(tmp, ignore_errors=True)
    if changed: save(PACKS, packs)
    return 0


def _gh(path, accept="application/vnd.github+json", raw=False):
    tok, repo = os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"]
    r = urllib.request.urlopen(urllib.request.Request("https://api.github.com" + path.replace("{repo}", repo), headers={"Authorization": "Bearer " + tok, "Accept": accept}), timeout=300)
    return r if raw else json.load(r)


def download_asset(c, name, dst):
    rels = _gh("/repos/{repo}/releases?per_page=100"); rel = next((r for r in rels if r["name"] == c["release_name"] or r["tag_name"] == c["release_name"]), None)
    asset = next(x for x in rel["assets"] if x["name"] == name); Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with _gh(f"/repos/{{repo}}/releases/assets/{asset['id']}", "application/octet-stream", raw=True) as r, open(dst, "wb") as f: shutil.copyfileobj(r, f)
    return dst


def release_assets(c):
    """{asset name: size} of the private draft release. Needs GITHUB_TOKEN with contents: write (drafts are only listed to tokens with push access)."""
    tok, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not tok or not repo: return None
    rels = json.load(urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=100", headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"}), timeout=60))
    rel = next((r for r in rels if r["name"] == c["release_name"] or r["tag_name"] == c["release_name"]), None)
    return {a["name"]: a["size"] for a in rel["assets"]} if rel else {}


def public_check(channel, link, opener=None):
    """Public evidence from the platform's own oEmbed endpoint: it answers 200 only for videos anyone can open. Returns (True/False/None, http code or error name).
    TikTok links come back as tiktok.com/...; oEmbed wants the canonical www.tiktok.com URL, so both forms are tried."""
    ep = {"youtube": "https://www.youtube.com/oembed?format=json&url=", "tiktok": "https://www.tiktok.com/oembed?url="}.get(channel)
    if not ep or not link: return None, "no endpoint"
    forms = [link] + ([link.replace("https://tiktok.com/", "https://www.tiktok.com/")] if channel == "tiktok" and "://tiktok.com/" in link else [])
    code = "?"
    for l in forms:
        try:
            with (opener or urllib.request.build_opener()).open(urllib.request.Request(ep + urllib.parse.quote(l, safe=""), headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                if r.status == 200: return True, 200
                code = r.status
        except urllib.error.HTTPError as e: code = e.code
        except Exception as e: code = type(e).__name__
    return False, code


def alert(msg):
    with open(QDIR / "alerts.md", "a") as f: f.write(f"- {dt.datetime.now(NY).isoformat(timespec='minutes')} {msg}\n")


def mans_for_status(e): return manifests().get(e["id"])


def slot_due(e):
    """Aware datetime a ledger entry is due (slot key 'YYYY-MM-DDTHH:MM' in New York time), or None for test posts."""
    sl = e.get("slot", "")
    if len(sl) == 16 and sl[10] == "T":
        try: return dt.datetime.fromisoformat(sl).replace(tzinfo=NY)
        except ValueError: return None
    return None


def needs_poll(e, now):
    """API budget (Buffer Free: 3,000 requests per 30 days): ask Buffer about a post only after it was due, and at most 6 times; test posts up to 12."""
    due = slot_due(e); n = e.get("status_polls", 0)
    if due is not None and now < due + dt.timedelta(minutes=3): return False
    return n < (12 if due is None else 6) or e.get("link") is None and n < 24


def record_budget(calls):
    """Track Buffer API calls per day (api_budget.json); alert at 80% of the 30-day Free-plan cap (3,000) or a heavy day."""
    if not calls: return
    p = QDIR / "api_budget.json"; b = load(p, {}); d = today(); b[d] = b.get(d, 0) + calls
    for k in sorted(b)[:-35]: b.pop(k)
    save(p, b); total = sum(v for k, v in b.items() if k >= (dt.date.fromisoformat(d) - dt.timedelta(days=29)).isoformat())
    if total > 2400: alert(f"API BUDGET: {total} Buffer requests in the last 30 days (Free plan cap 3,000). Slow down polling or ask Buffer for more.")
    if b[d] > 480: alert(f"API BUDGET: {b[d]} Buffer requests today (Free plan cap 600 per day).")


def cmd_status(a, buf=None):
    """Read-only against Buffer: refresh unconfirmed ledger entries that are due (status, link, errors) and confirm the 001 posts (live, public evidence, AI flag)."""
    c, led = cfg(), ledger(); buf = buf or Buffer(c, read_only=True); conf = load(QDIR / "confirmed.json", {}); now = dt.datetime.now(NY)
    for e in led:
        if e["status"] in ("creating", "unknown") or not e.get("buffer_post_id"): continue
        if not (e["status"] == "sent" and e.get("link") and e.get("public_check") is not True) and not (e["status"] != "sent" and needs_poll(e, now)) and e["status"] != "sent": continue
        if e["status"] == "sent" and (e.get("link") or e["channel"] not in ("youtube", "tiktok")) and (e.get("public_check") is True or e.get("public_checks", 0) >= 12): continue
        e["status_polls"] = e.get("status_polls", 0) + (0 if e["status"] == "sent" else 1)
        try: d = buf.S.post_detail(buf, e["buffer_post_id"]) if hasattr(buf.S, "post_detail") else {"status": buf.post_status(e["buffer_post_id"])}
        except (Refuse, RuntimeError, KeyError, TypeError) as err:                      # one unreadable post must not stop the others; its ledger entry is left as is, so it is never reposted
            msg = f"status check failed for {e['id']} on {e['channel']}: {str(err)[:160]}"; print("  " + msg)
            if e.get("status_error") != msg: e["status_error"] = msg; alert(msg)
            continue
        e.pop("status_error", None)
        old = e["status"]; e["status"] = d["status"] if d["status"] in ("sent", "error", "sending", "scheduled", "draft", "needs_approval") else old
        if d.get("text") is not None:
            e["hashtags_in_buffer"] = len([w for w in d["text"].split() if w.startswith("#")])
            if e.get("text_sha"): e["text_ok"] = hashlib.sha256(d["text"].strip().encode()).hexdigest()[:16] == e["text_sha"]          # compare with exactly what we sent
        for k_src, k in (("link", "link"), ("sent_at", "sent_at"), ("error", "error"), ("privacy", "privacy"), ("ai", "ai_flag")): 
            if d.get(k_src) is not None: e[k] = d[k_src]
        if e["status"] == "sent" and e.get("link") and e.get("public_check") is not True and e.get("public_checks", 0) < 12:
            e["public_check"], e["public_check_code"] = public_check(e["channel"], e["link"]); e["public_checks"] = e.get("public_checks", 0) + 1       # re-tested on later runs; a TikTok that stays False needs the owner to look
        if e.get("text_ok") is False: alert(f"CAPTION MISMATCH: Buffer holds different text than the manifest for {e['id']} on {e['channel']} ({e.get('hashtags_in_buffer')} hashtags in Buffer). Not reposted; the exact text to paste is in the manifest.")
        if e["status"] == "error" and old != "error": alert(f"Buffer reports an ERROR for {e['id']} on {e['channel']}: {e.get('error')}. Not reposted.")
        print(f"  {e['id']} {e['channel']}: {old} -> {e['status']} link={e.get('link')} public_check={e.get('public_check')} privacy={e.get('privacy')} ai={e.get('ai_flag')}")
    save(LEDGER, led); record_budget(getattr(buf, "calls", 0))
    first = c.get("auto", {}).get("first_video", "001-microwave")
    for ch in ("youtube", "tiktok"):
        e = next((x for x in led if x["id"] == first and x["channel"] == ch), None)
        ok = bool(e and e["status"] == "sent" and e.get("link") and e.get("public_check") is True and (e.get("ai_sent") is None or e.get("ai_flag") == bool(e["ai_sent"])) and (ch != "youtube" or e.get("privacy") == "public"))
        if ok and not conf.get(ch): conf[ch] = {"video": first, "link": e["link"], "at": dt.datetime.now(NY).isoformat(timespec="minutes")}; alert(f"{ch}: {first} CONFIRMED live and public ({e['link']}); daily posting may start.")
    save(QDIR / "confirmed.json", conf); return 0


def cmd_auto_plan(a, buf=None):
    c, mans, led = cfg(), manifests(), ledger(); A = c.get("auto", {})
    if not A.get("enabled") or not A.get("owner_approval"): print("auto posting is not enabled (config.auto.enabled / owner_approval)"); save(QDIR / "auto_plan.json", []); _out(count=0); return 0
    assets = merged_assets(release_assets(c), load(PACKS, {})); conf = load(QDIR / "confirmed.json", {}); now = dt.datetime.now(dt.timezone.utc)
    items, notes, days, ready = auto_plan(c, mans, led, assets, now, conf)
    save(QDIR / "auto_plan.json", items); save(QDIR / "stock.json", {"release_assets": sorted((assets or {}).keys()), "ready": ready, "days_ready": days})
    for n in notes: print("NOTE", n)
    for i in items: print("PLAN", i)
    print(f"stock: {days} day(s) ready; per platform: " + ", ".join(f"{k}={len(v)}" for k, v in ready.items()))
    if days < int(A.get("low_stock_days", 3)): alert(f"LOW STOCK: only {days} day(s) of ready videos ({', '.join(f'{k}={len(v)}' for k, v in ready.items())}). Need more rendered+uploaded.")
    _out(count=len(items)); return 0


def _out(**kw):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            for k, v in kw.items(): f.write(f"{k}={v}\n")


def cmd_auto_publish(a, buf=None):
    """Post exactly what auto_plan.json lists. Same safety as publish: ledger entry first, ambiguous failure => unknown and stop, never retry blindly."""
    c, mans, led = cfg(), manifests(), ledger(); items = load(QDIR / "auto_plan.json", [])
    if not c.get("auto", {}).get("enabled") or not c["auto"].get("owner_approval"): raise Refuse("auto posting is not enabled")
    buf = buf or Buffer(c); rc = 0; stopped = set()                       # an unresolved (creating/unknown) entry only blocks ITS OWN video+platform: the planner never re-plans it
    for it in items:
        if it["channel"] in stopped: print("skip (channel stopped after an unclear result):", it); continue
        m = dict(mans[it["id"]]); ch = it["channel"]; chid = c["channels"][ch]["channelId"]
        if posted_on(led, it["id"], ch) or any(e["channel"] == ch and e.get("slot") == it["slot"] and e["status"] != "error" for e in led): print("skip (already in ledger):", it); continue
        if it.get("test"): m["mode_override"] = "shareNow"
        else: m["publish_at"] = it["due"]
        entry = {"id": it["id"], "channel": ch, "day": today(), "slot": it["slot"], "buffer_post_id": None, "status": "creating", "created": dt.datetime.now(NY).isoformat(timespec="seconds"),
                 "text_sha": hashlib.sha256(caption_for(m, ch).strip().encode()).hexdigest()[:16], "hashtags_sent": len([w for w in caption_for(m, ch).split() if w.startswith("#")]), "ai_sent": bool(m.get("ai_generated", cfg().get("buffer", {}).get("ai_generated_flag", False)))}
        led.append(entry); save(LEDGER, led)
        try: entry["buffer_post_id"] = buf.create_post(m, ch, public_url(c, mans[it["id"]]), chid); entry["status"] = "scheduled"; print("created", it)
        except Definite as e: entry["status"] = "error"; entry["note"] = str(e)[:200]; alert(f"Buffer refused {it['id']} on {ch}: {e}. Not reposted on the other platform."); print("FAILED", it, e)
        except Refuse as e: entry["status"] = "unknown"; entry["note"] = str(e)[:200]; alert(f"UNCLEAR result posting {it['id']} on {ch}: {e}. Stopped; reconcile will check Buffer before any retry."); save(LEDGER, led); stopped.add(ch); rc = 3; continue
        save(LEDGER, led)
    record_budget(getattr(buf, "calls", 0)); return rc


def cmd_flag(a, buf=None):
    """Record a platform flag/removal: python daily_post.py flag <video-id> <channel> --reason "<stated reason>".
    Never reposts or appeals. The same reason twice on one channel pauses that channel (config.channels.<ch>.paused)."""
    vid, ch = a.only[0], a.only[1]; reason = " ".join((a.reason or "").lower().split())
    if ch not in CHANNELS or not reason: raise Refuse("usage: flag <video-id> <youtube|tiktok|instagram> --reason '<reason stated by the platform>'")
    flags = load(QDIR / "flags.json", []); flags.append({"id": vid, "channel": ch, "reason": reason, "at": dt.datetime.now(NY).isoformat(timespec="seconds")}); save(QDIR / "flags.json", flags)
    led = ledger()
    for e in led:
        if e["id"] == vid and e["channel"] == ch: e["status"] = "flagged"; e["note"] = reason[:200]      # blocks any automatic repost
    save(LEDGER, led)
    same = [f for f in flags if f["channel"] == ch and f["reason"] == reason]
    if len(same) >= 2:
        c = cfg(); c["channels"][ch]["paused"] = True; save(CONFIG, c); print(f"PAUSED {ch}: the same flag happened {len(same)} times ({reason}). The owner must review before it resumes.")
    else: print(f"flag recorded for {vid} on {ch}: {reason}. Fix the stated violation; do not repost or appeal without asking the owner.")
    return 0


INTROSPECTION = """
query Intro { __schema { queryType { name } mutationType { name }
  types { kind name
    fields { name args { name type { ...T } } type { ...T } }
    inputFields { name type { ...T } }
    possibleTypes { name } enumValues { name } } } }
fragment T on __Type { kind name ofType { kind name ofType { kind name ofType { kind name ofType { kind name } } } } }"""


def validate_documents(S):
    import schema_check as SC, buffer_schema as B
    errs = []
    for n in ("CREATE_POST", "POST_DETAIL", "POST_STATUS", "DAILY_LIMIT", "FIND_POSTS", "CHANNELS", "CHANNELS_OF"):
        errs += [f"{n}: {e}" for e in SC.validate(getattr(B, n), S)]
    m = {"title": "t", "caption": "c #a", "captions": {"youtube": "c #a #b #c", "tiktok": "c #a"}, "cover_offset_ms": 1000}
    for ch in CHANNELS: errs += [f"createPost input ({ch}): {e}" for e in SC.validate_input(B.build_input({"buffer": {"ai_generated_flag": True, "youtube_category_id": "28"}}, m, ch, "https://x/y.mp4", "id"), "CreatePostInput", S)]
    return errs


def cmd_validate_schema(a, buf=None):
    """Validate every Buffer document and the createPost input against the LIVE schema (introspection). Needs BUFFER_API_KEY; read-only."""
    import schema_check as SC
    here = Path(__file__).parent; stamp = hashlib.sha256((here / "buffer_schema.py").read_bytes() + (here / "buffer_schema_snapshot.json").read_bytes()).hexdigest()[:16]
    done = load(QDIR / "schema_check.json", {})
    if done.get("stamp") == stamp and done.get("day") == today() and not os.environ.get("FORCE_SCHEMA_CHECK"): print("schema already validated today for these documents"); return 0
    buf = buf or Buffer(cfg(), read_only=True)
    try: S = SC.from_introspection(buf.call(INTROSPECTION, {})["data"])
    except Exception as e: print("live introspection unavailable (" + type(e).__name__ + "); checking against the published reference snapshot only"); S = None
    errs = validate_documents(S or json.loads((Path(__file__).parent / "buffer_schema_snapshot.json").read_text()))
    for e in errs: print("SCHEMA ERROR:", e)
    if errs: alert(f"Buffer GraphQL documents do not match the {'live' if S else 'published'} schema: {errs[0]}"); return 2
    save(QDIR / "schema_check.json", {"stamp": stamp, "day": today(), "live": bool(S)}); record_budget(getattr(buf, "calls", 0))
    print("all Buffer documents and the createPost input match the " + ("LIVE" if S else "published") + " schema"); return 0


def cmd_reconcile(a, buf=None):
    """Resolve entries stuck in creating/unknown by asking Buffer for the channel's posts. Only a confirmed absence makes a retry possible."""
    c, led = cfg(), ledger(); mans = manifests(); stuck = [e for e in led if e["status"] in ("creating", "unknown")]
    if not stuck: print("nothing unresolved"); return 0
    buf = buf or Buffer(c)
    for e in stuck:
        found = buf.find_post(c["channels"][e["channel"]]["channelId"], mans[e["id"]]["caption"], public_url(c, mans[e["id"]]))
        if found: e["buffer_post_id"], e["status"] = found["id"], found["status"]; print(f"  {e['id']} {e['channel']}: found in Buffer as {found['id']} ({found['status']})")
        else: e["status"] = "error"; e["note"] = "reconcile: not in Buffer"; print(f"  {e['id']} {e['channel']}: NOT in Buffer; retry is now allowed")
    save(LEDGER, led); return 0


def cmd_cleanup(a, buf=None):
    """Ask Buffer about every unconfirmed post. A video leaves the pending set only when ALL its posts are `sent`."""
    led = ledger(); c = cfg()
    if not [e for e in led if e["status"] != "sent"]: print("nothing pending"); save(QDIR / "pending.json", []); return 0
    buf = buf or Buffer(c)
    for e in led:
        if e["status"] in ("sent", "creating", "unknown") or not e.get("buffer_post_id"): continue
        st = buf.post_status(e["buffer_post_id"]); e["status"] = st if st in ("sent", "error", "sending", "scheduled", "draft", "needs_approval") else e["status"]
    save(LEDGER, led); keep = pending_ids(led); save(QDIR / "pending.json", keep)
    print("still hosted (not confirmed sent):", keep or "none"); return 0


def cmd_stage(a, buf=None):
    """Copy the videos that must be hosted into <out>/media/. Source files come from --media-dir (downloaded from the private release by `fetch`)."""
    c, mans, led = cfg(), manifests(), ledger(); plan, _ = make_plan(c, mans, led, only=a.only)
    if a.auto: plan = load(QDIR / "auto_plan.json", [])
    new = [] if a.no_new else [p["id"] for p in plan]; ids = sorted(set(pending_ids(led)) | set(new)); out = Path(a.out) / "media"; shutil.rmtree(Path(a.out), ignore_errors=True); out.mkdir(parents=True)
    for vid in ids:
        m = mans[vid]; src = Path(a.media_dir) / m["asset"]
        if not src.exists(): raise Refuse(f"{vid}: {m['asset']} not found in the release assets")
        if src.stat().st_size != m["size"] or sha256(src) != m["sha256"]: raise Refuse(f"{vid}: file does not match the approved manifest (size/sha256)")
        shutil.copy2(src, out / m["asset"])
    (Path(a.out) / "index.html").write_text("<!doctype html><title>media</title>")
    print("staged:", ids or "none"); return 0


def check_url(op, u, m):
    try:
        with op.open(urllib.request.Request(u, headers={"Range": "bytes=0-0"}), timeout=60) as r:
            ct = r.headers.get("Content-Type", ""); total = (r.headers.get("Content-Range", "") or "").split("/")[-1]
            if r.status not in (200, 206) or not ct.startswith("video/") or (total.isdigit() and int(total) != m["size"]): raise Refuse(f"URL answered {r.status} {ct} size {total}")
    except urllib.error.HTTPError as e: raise Refuse(f"URL is not a direct public file yet (HTTP {e.code}; redirects are not allowed)")
    except (urllib.error.URLError, OSError) as e: raise Refuse("URL not reachable yet: " + type(e).__name__)


def cmd_verify_urls(a, buf=None, opener=None, sleep=None, tries=48, wait=15):
    """GitHub Pages can take a minute or two after `deploy` before the file answers (run #12 failed here once). Retry for ~12 minutes; never post unless the URL is direct, public and the right size."""
    import time
    c, mans, led = cfg(), manifests(), ledger(); plan, _ = make_plan(c, mans, led, only=a.only)
    if a.auto: plan = load(QDIR / "auto_plan.json", [])
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *x, **k): return None
    op = opener or urllib.request.build_opener(NoRedirect); sleep = sleep or time.sleep
    for vid in sorted({p["id"] for p in plan}):
        m = mans[vid]; u = public_url(c, m); last = None
        for i in range(tries):
            try: check_url(op, u, m); print(f"ok direct public URL: {u} (attempt {i + 1})"); last = None; break
            except Refuse as e: last = e; print(f"  waiting for Pages ({i + 1}/{tries}): {e}"); sleep(wait)
        if last: alert(f"verify-urls FAILED for {vid} after {tries} tries ({tries * wait // 60} min): {last}. Nothing was posted; the next run retries."); raise Refuse(f"{vid}: {last}. Nothing was posted.")
    return 0


def cmd_fetch(a, buf=None):
    """Download the approved video files from the (draft) release `release_tag` using the workflow's GITHUB_TOKEN. Nothing is stored in git."""
    c = cfg(); tok = os.environ.get("GITHUB_TOKEN"); repo = os.environ.get("GITHUB_REPOSITORY")
    if not tok or not repo: raise Refuse("fetch runs inside GitHub Actions (GITHUB_TOKEN / GITHUB_REPOSITORY)")
    def api(path, accept="application/vnd.github+json", raw=False):
        r = urllib.request.urlopen(urllib.request.Request("https://api.github.com" + path, headers={"Authorization": "Bearer " + tok, "Accept": accept}), timeout=120)
        return r if raw else json.load(r)
    rel = next((r for r in api(f"/repos/{repo}/releases?per_page=100") if r["name"] == c["release_name"] or r["tag_name"] == c["release_name"]), None)
    if not rel: raise Refuse(f"release '{c['release_name']}' not found (drafts need contents: write)")
    Path(a.out).mkdir(parents=True, exist_ok=True); mans = manifests(); led = ledger()
    plan = load(QDIR / "auto_plan.json", []) if a.auto else make_plan(c, mans, led, only=a.only)[0]
    want = {mans[v]["asset"] for v in set(pending_ids(led)) | {p["id"] for p in plan} if v in mans}       # only what must be hosted now
    packs = load(PACKS, {}); have = {x["name"]: x for x in rel["assets"]}; got = set()
    for fname in sorted(want):
        if fname in have:
            with api(f"/repos/{repo}/releases/assets/{have[fname]['id']}", "application/octet-stream", raw=True) as r, open(Path(a.out) / fname, "wb") as f: shutil.copyfileobj(r, f)
            print("downloaded", fname); got.add(fname); continue
        pk = find_pack(packs, fname)
        if pk and pk in have and packs[pk].get("verified") is True:
            zp = Path(a.out) / "_packs" / pk
            if not zp.exists():
                zp.parent.mkdir(parents=True, exist_ok=True)
                with api(f"/repos/{repo}/releases/assets/{have[pk]['id']}", "application/octet-stream", raw=True) as r, open(zp, "wb") as f: shutil.copyfileobj(r, f)
            extract_member(zp, fname, a.out); print("extracted", fname, "from", pk); got.add(fname)
    return 0


def tracked_videos():
    try: files = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split("\n")
    except Exception: return []
    return [f for f in files if f.lower().endswith(VIDEO_EXT)]


def main(argv=None):
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("prepare").add_argument("id", nargs="+")
    for n in ("plan", "summary", "preview", "channels", "captions", "validate-schema", "flag", "status", "auto-plan", "auto-publish", "pack", "pack-verify", "reconcile", "publish", "stage", "verify-urls", "fetch", "cleanup", "check-git"):
        p = sp.add_parser(n); p.add_argument("--live", action="store_true"); p.add_argument("--only", nargs="*"); p.add_argument("--confirm-instagram")
        p.add_argument("--media-dir"); p.add_argument("--out"); p.add_argument("--no-new", action="store_true"); p.add_argument("--approved-plan"); p.add_argument("--reason"); p.add_argument("--auto", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "prepare":
            for vid in a.id:
                m = prepare(vid); print(f"manifest written. Upload videos/{vid}/final.mp4 to the private release as '{m['asset']}'. sha256 {m['sha256'][:12]}")
            return 0
        if a.cmd == "summary": return cmd_summary(a)
        if a.cmd == "preview": return cmd_preview(a)
        if a.cmd == "check-git":
            bad = tracked_videos()
            if bad: raise Refuse("video files are tracked by git (never commit videos): " + ", ".join(bad))
            print("ok: no video files in git"); return 0
        return {"plan": cmd_plan, "publish": cmd_publish, "reconcile": cmd_reconcile, "channels": cmd_channels, "flag": cmd_flag, "captions": cmd_captions, "validate-schema": cmd_validate_schema, "status": cmd_status, "pack": cmd_pack, "pack-verify": cmd_pack_verify, "auto-plan": cmd_auto_plan, "auto-publish": cmd_auto_publish, "stage": cmd_stage, "verify-urls": cmd_verify_urls, "fetch": cmd_fetch, "cleanup": cmd_cleanup}[a.cmd](a) or 0
    except Refuse as e:
        print("REFUSED:", e, file=sys.stderr); return 2


if __name__ == "__main__": sys.exit(main())
