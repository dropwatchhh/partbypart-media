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
import argparse, datetime as dt, hashlib, json, os, shutil, subprocess, sys, urllib.error, urllib.request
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
         "caption": f'{post["caption"]}\n\n{ai}\n\n{tags}', "channels": list(CHANNELS),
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


def plan_hash(c, mans, plan):
    rows = [[p["id"], p["channel"], mans[p["id"]]["sha256"], hashlib.sha256(mans[p["id"]]["caption"].encode()).hexdigest()[:12], mans[p["id"]].get("publish_at") or c["buffer"].get("mode", "")] for p in plan]
    return hashlib.sha256(json.dumps(sorted(rows)).encode()).hexdigest()[:12]


VISIBILITY = {"youtube": "public (set explicitly in the post)", "instagram": "public (Instagram posts are always public; the account must be a professional account, not a personal profile)",
              "tiktok": "NOT CONFIRMED: Buffer's API has no visibility setting; depends on TikTok/Buffer app status and your account"}


def preview_text(c, mans, plan, skipped):
    mode = c["buffer"].get("mode", "shareNow"); L = []
    for vid in sorted({p["id"] for p in plan}):
        m = mans[vid]
        L += [f"=== {vid}: {m['title']} ({m['duration_s']} s) ===", f"video   : {m['asset']}  sha256 {m['sha256'][:12]}  ({m['size']//1048576} MB)",
              f"cover   : frame at {m['cover_offset_ms']/1000:.0f} s (Buffer picks a frame; it takes no cover image)", "caption :", "    " + m["caption"].replace("\n", "\n    ")]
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
    new = [] if a.no_new else [p["id"] for p in plan]; ids = sorted(set(pending_ids(led)) | set(new)); out = Path(a.out) / "media"; shutil.rmtree(Path(a.out), ignore_errors=True); out.mkdir(parents=True)
    for vid in ids:
        m = mans[vid]; src = Path(a.media_dir) / m["asset"]
        if not src.exists(): raise Refuse(f"{vid}: {m['asset']} not found in the release assets")
        if src.stat().st_size != m["size"] or sha256(src) != m["sha256"]: raise Refuse(f"{vid}: file does not match the approved manifest (size/sha256)")
        shutil.copy2(src, out / m["asset"])
    (Path(a.out) / "index.html").write_text("<!doctype html><title>media</title>")
    print("staged:", ids or "none"); return 0


def cmd_verify_urls(a, buf=None):
    c, mans, led = cfg(), manifests(), ledger(); plan, _ = make_plan(c, mans, led, only=a.only)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *x, **k): return None
    op = urllib.request.build_opener(NoRedirect)
    for vid in sorted({p["id"] for p in plan}):
        m = mans[vid]; u = public_url(c, m)
        try:
            with op.open(urllib.request.Request(u, headers={"Range": "bytes=0-0"}), timeout=60) as r:
                ct = r.headers.get("Content-Type", ""); total = (r.headers.get("Content-Range", "") or "").split("/")[-1]
                if r.status not in (200, 206) or not ct.startswith("video/") or (total.isdigit() and int(total) != m["size"]): raise Refuse(f"{vid}: URL answered {r.status} {ct} size {total}")
        except urllib.error.HTTPError as e: raise Refuse(f"{vid}: URL is not a direct public file (HTTP {e.code}; redirects are not allowed)")
        print("ok direct public URL:", u)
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
    Path(a.out).mkdir(parents=True, exist_ok=True); want = {m["asset"] for m in manifests().values()}
    for asset in rel["assets"]:
        if asset["name"] not in want: continue
        with api(f"/repos/{repo}/releases/assets/{asset['id']}", "application/octet-stream", raw=True) as r, open(Path(a.out) / asset["name"], "wb") as f: shutil.copyfileobj(r, f)
        print("downloaded", asset["name"])
    return 0


def tracked_videos():
    try: files = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split("\n")
    except Exception: return []
    return [f for f in files if f.lower().endswith(VIDEO_EXT)]


def main(argv=None):
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("prepare").add_argument("id", nargs="+")
    for n in ("plan", "summary", "preview", "channels", "flag", "reconcile", "publish", "stage", "verify-urls", "fetch", "cleanup", "check-git"):
        p = sp.add_parser(n); p.add_argument("--live", action="store_true"); p.add_argument("--only", nargs="*"); p.add_argument("--confirm-instagram")
        p.add_argument("--media-dir"); p.add_argument("--out"); p.add_argument("--no-new", action="store_true"); p.add_argument("--approved-plan"); p.add_argument("--reason")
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
        return {"plan": cmd_plan, "publish": cmd_publish, "reconcile": cmd_reconcile, "channels": cmd_channels, "flag": cmd_flag, "stage": cmd_stage, "verify-urls": cmd_verify_urls, "fetch": cmd_fetch, "cleanup": cmd_cleanup}[a.cmd](a) or 0
    except Refuse as e:
        print("REFUSED:", e, file=sys.stderr); return 2


if __name__ == "__main__": sys.exit(main())
