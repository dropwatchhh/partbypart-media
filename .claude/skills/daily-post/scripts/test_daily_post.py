import datetime as dt, json, os, subprocess, sys, tempfile, unittest, io, contextlib
from pathlib import Path
tmp = tempfile.mkdtemp(); os.environ["DAILY_POST_ROOT"] = tmp
sys.path.insert(0, str(Path(__file__).parent)); import daily_post as D

def mani(i, ok=True): return {"qa": {"passed": True, "final_sha256": "a" * 64}, "id": i, "approved_on": "2026-11-28" if ok else "", "asset": f"{i}.mp4", "sha256": "a" * 64, "size": 10, "duration_s": 75.0, "cover_offset_ms": 1000, "title": "t", "caption": "c #x", "channels": list(D.CHANNELS)}
C = {"pages_base_url": "https://a.github.io/r", "max_per_channel_per_day": 4, "channels": {c: {"enabled": True, "channelId": "X"} for c in D.CHANNELS}, "buffer": {"schema_verified": False}}

class T(unittest.TestCase):
    def test_unapproved_skipped(self):
        plan, sk = D.make_plan(C, {"001": mani("001", False)}, []); self.assertEqual(plan, []); self.assertTrue(sk)
    def test_duplicates_blocked(self):
        led = [{"id": "001", "channel": "tiktok", "day": D.today(), "status": "scheduled"}]
        plan, sk = D.make_plan(C, {"001": mani("001")}, led); self.assertEqual({p["channel"] for p in plan}, {"youtube", "instagram"})
    def test_error_can_retry(self):
        led = [{"id": "001", "channel": "tiktok", "day": "2020-01-01", "status": "error"}]
        plan, _ = D.make_plan(C, {"001": mani("001")}, led); self.assertIn("tiktok", {p["channel"] for p in plan})
    def test_cap_4(self):
        m = {f"00{i}": mani(f"00{i}") for i in range(1, 7)}; plan, sk = D.make_plan(C, m, [])
        for ch in D.CHANNELS: self.assertEqual(sum(1 for p in plan if p["channel"] == ch), 4)
        self.assertTrue(any("cap" in s[2] for s in sk))
    def test_pending_until_sent(self):
        led = [{"id": "001", "channel": "tiktok", "status": "sent"}, {"id": "001", "channel": "youtube", "status": "scheduled"}, {"id": "002", "channel": "tiktok", "status": "sent"}]
        self.assertEqual(D.pending_ids(led), ["001"])
    def test_default_is_dry_run_no_post(self):
        D.save(D.CONFIG, C); D.save(D.MANI / "001.json", mani("001")); D.save(D.LEDGER, [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out): rc = D.main(["publish"])
        self.assertEqual(rc, 0); self.assertIn("DRY RUN", out.getvalue()); self.assertEqual(D.ledger(), [])
    def test_live_refuses_without_verified_schema_and_without_ig_confirm(self):
        os.environ["LIVE"] = "1"
        try:
            self.assertEqual(D.main(["publish", "--live"]), 2)                                   # instagram not confirmed
            self.assertEqual(D.main(["publish", "--live", "--confirm-instagram", "001"]), 2)     # schema unverified
        finally: os.environ.pop("LIVE")
        self.assertEqual(D.ledger(), [])
    def test_schedule_trigger_never_posts_live(self):
        os.environ.update(LIVE="1", GITHUB_EVENT_NAME="schedule")
        try: self.assertEqual(D.main(["publish", "--live", "--confirm-instagram", "001"]), 2)
        finally: os.environ.pop("LIVE"); os.environ.pop("GITHUB_EVENT_NAME")
    def test_key_never_printed(self):
        os.environ["BUFFER_API_KEY"] = "SECRETKEY123"; out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): D.main(["plan"]); D.main(["publish", "--live"])
        os.environ.pop("BUFFER_API_KEY"); self.assertNotIn("SECRETKEY123", out.getvalue() + err.getvalue())
    def test_prepare_requires_approval_marker(self):
        (Path(tmp) / "videos" / "009-x" / "publish").mkdir(parents=True); self.assertEqual(D.main(["prepare", "009-x"]), 2)
    def test_cleanup_only_removes_after_sent(self):
        D.save(D.LEDGER, [{"id": "001", "channel": "tiktok", "day": D.today(), "status": "scheduled", "buffer_post_id": "p1"}])
        class FB:
            def post_status(s, i): return "sending"
        D.cmd_cleanup(None, FB()); self.assertEqual(json.loads((D.QDIR / "pending.json").read_text()), ["001"])
        class FB2:
            def post_status(s, i): return "sent"
        D.cmd_cleanup(None, FB2()); self.assertEqual(json.loads((D.QDIR / "pending.json").read_text()), [])
    def test_no_videos_tracked_helper(self):
        subprocess.run(["git", "init", "-q"], cwd=tmp); Path(tmp, "a.mp4").write_bytes(b"x"); subprocess.run(["git", "add", "-f", "a.mp4"], cwd=tmp)
        self.assertEqual(D.main(["check-git"]), 2)

class SchemaTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).parent)); import buffer_schema as S; self.S = S
        self.cfg = {"buffer": {"mode": "addToQueue", "save_to_draft": True, "ai_generated_flag": True}}
    def test_input_shapes(self):
        m = mani("001"); y = self.S.build_input(self.cfg, m, "youtube", "https://u/x.mp4", "c1"); t = self.S.build_input(self.cfg, m, "tiktok", "https://u/x.mp4", "c2"); i = self.S.build_input(self.cfg, m, "instagram", "https://u/x.mp4", "c3")
        self.assertEqual(y["metadata"]["youtube"]["type"], "short"); self.assertNotIn("metadata", y["assets"][0]["video"])
        self.assertEqual(t["assets"][0]["video"]["metadata"]["thumbnailOffset"], 1000); self.assertEqual(i["metadata"]["instagram"]["type"], "reel")
        for x in (y, t, i): self.assertEqual((x["schedulingType"], x["mode"], x["saveToDraft"]), ("automatic", "addToQueue", True))
    def test_create_and_status_with_fake_transport(self):
        calls = []
        def tr(doc, v):
            calls.append(doc)
            if "dailyPostingLimits" in doc: return {"data": {"dailyPostingLimits": [{"channelId": "c1", "isAtLimit": False, "scheduled": 0}]}}
            if "createPost" in doc: return {"data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "P1", "status": "draft"}}}}
            return {"data": {"post": {"id": "P1", "status": "sent"}}}
        c = {"buffer": {"schema_verified": True, "save_to_draft": True}}; b = D.Buffer(c, tr)
        self.assertEqual(b.create_post(mani("001"), "tiktok", "https://u/x.mp4", "c1"), "P1"); self.assertEqual(b.post_status("P1"), "sent")
    def test_limit_and_error_union_refuse(self):
        c = {"buffer": {"schema_verified": True}}
        b = D.Buffer(c, lambda d, v: {"data": {"dailyPostingLimits": [{"isAtLimit": True}]}})
        with self.assertRaises(D.Definite): b.create_post(mani("001"), "tiktok", "u", "c1")
        b = D.Buffer(c, lambda d, v: {"data": {"dailyPostingLimits": []}, "errors": [{"message": "x"}]})
        with self.assertRaises(D.Definite): b.create_post(mani("001"), "tiktok", "u", "c1")
        def tr(d, v): return {"data": {"dailyPostingLimits": []}} if "Limits" in d else {"data": {"createPost": {"__typename": "MutationError", "message": "Channel not found"}}}
        with self.assertRaises(D.Definite): D.Buffer(c, tr).create_post(mani("001"), "tiktok", "u", "c1")
if __name__ == "__main__" and False: pass

class ApprovalTests(unittest.TestCase):
    def test_summary_shows_ids_and_instagram(self):
        plan = [{"id": "020", "channel": c} for c in D.CHANNELS] + [{"id": "021", "channel": "youtube"}, {"id": "021", "channel": "tiktok"}]
        line = D.summary_text(plan); self.assertIn("VIDEOS 020,021", line); self.assertIn("INSTAGRAM (PUBLIC): 020", line); self.assertIn("YouTube: 020,021", line)
        self.assertIn("Instagram: none", D.summary_text([{"id": "021", "channel": "tiktok"}]))

class PublishSafety(unittest.TestCase):
    def setup_cfg(self, passed=False, two=True):
        c = json.loads(json.dumps(C)); c["buffer"] = {"schema_verified": True, "mode": "shareNow", "live_test_passed": passed}
        for ch in ("tiktok", "instagram"): c["channels"][ch]["enabled"] = False
        D.save(D.CONFIG, c)
        for f in D.MANI.glob("*.json"): f.unlink()
        D.save(D.MANI / "001.json", mani("001"))
        if two: D.save(D.MANI / "002.json", mani("002"))
        D.save(D.LEDGER, []); return c
    class FakeBuf:
        def __init__(s, mode="ok"): s.mode = mode; s.n = 0
        def create_post(s, m, ch, url, chid):
            s.n += 1
            if s.mode == "ambiguous": raise D.Refuse("Buffer request failed: TimeoutError")
            if s.mode == "definite": raise D.Definite("Channel not found")
            return f"P{s.n}"
        def find_post(s, chid, cap, url): return None
    def args(self, h, ig=""):
        import argparse; return argparse.Namespace(live=True, only=None, confirm_instagram=ig, approved_plan=h)
    def h(self, c):
        mans = D.manifests(); plan, _ = D.make_plan(c, mans, D.ledger()); return D.plan_hash(c, mans, D.plan_first_video(plan) if not c["buffer"]["live_test_passed"] else plan)
    def test_first_post_is_one_video_only(self):
        c = self.setup_cfg(passed=False); os.environ["LIVE"] = "1"
        try: self.assertEqual(D.cmd_publish(self.args(self.h(c)), self.FakeBuf()), 0)
        finally: os.environ.pop("LIVE")
        self.assertEqual({e["id"] for e in D.ledger()}, {"001"})
    def test_hash_mismatch_posts_nothing(self):
        self.setup_cfg(); os.environ["LIVE"] = "1"; fb = self.FakeBuf()
        try:
            with self.assertRaises(D.Refuse): D.cmd_publish(self.args("deadbeef0000"), fb)
        finally: os.environ.pop("LIVE")
        self.assertEqual(fb.n, 0)
    def test_ambiguous_failure_blocks_retry(self):
        c = self.setup_cfg(); os.environ["LIVE"] = "1"
        try:
            self.assertEqual(D.cmd_publish(self.args(self.h(c)), self.FakeBuf("ambiguous")), 3)
            self.assertEqual(D.ledger()[0]["status"], "unknown")
            fb = self.FakeBuf()
            with self.assertRaises(D.Refuse): D.cmd_publish(self.args("x"), fb)
            with self.assertRaises(D.Refuse): D.cmd_publish(self.args(self.h(c)), fb)
            self.assertEqual(fb.n, 0)
        finally: os.environ.pop("LIVE")
    def test_definite_failure_allows_retry_and_reconcile_finds_post(self):
        c = self.setup_cfg(two=False); os.environ["LIVE"] = "1"
        try: D.cmd_publish(self.args(self.h(c)), self.FakeBuf("definite"))
        finally: os.environ.pop("LIVE")
        self.assertEqual(D.ledger()[0]["status"], "error")
        plan, _ = D.make_plan(c, D.manifests(), D.ledger()); self.assertEqual(len(plan), 1)
        D.save(D.LEDGER, [{"id": "001", "channel": "youtube", "day": D.today(), "status": "unknown", "buffer_post_id": None}])
        class FB:
            def find_post(s, chid, cap, url): return {"id": "PX", "status": "sent"}
        D.cmd_reconcile(None, FB()); self.assertEqual((D.ledger()[0]["buffer_post_id"], D.ledger()[0]["status"]), ("PX", "sent"))
    def test_preview_shows_visibility_and_hash(self):
        c = self.setup_cfg(two=False); c["channels"]["instagram"]["enabled"] = True; c["channels"]["tiktok"]["enabled"] = True
        mans = D.manifests(); plan, sk = D.make_plan(c, mans, []); txt = D.preview_text(c, mans, plan, sk)
        self.assertIn("PLAN HASH", txt); self.assertIn("NOT CONFIRMED", txt); self.assertIn("public", txt); self.assertIn("automatic publishing", txt)

class HoldTest(unittest.TestCase):
    def test_hold_from_skips_016_onward(self):
        c = json.loads(json.dumps(C)); c["hold_from"] = 16
        plan, sk = D.make_plan(c, {"015-x": mani("015-x"), "016-x": mani("016-x")}, [])
        self.assertEqual({p["id"] for p in plan}, {"015-x"}); self.assertTrue(any("HELD" in s[2] for s in sk))

class ChannelsTest(unittest.TestCase):
    def test_lists_and_flags_personal_instagram(self):
        def tr(doc, v):
            if "organizations" in doc: return {"data": {"account": {"organizations": [{"id": "O1", "name": "Me"}]}}}
            return {"data": {"channels": [{"id": "c1", "name": "x", "displayName": "My IG", "service": "instagram", "type": "profile", "hasActiveMemberDevice": False},
                                          {"id": "c2", "name": "yt", "service": "youtube", "type": "channel", "hasActiveMemberDevice": False}]}}
        b = D.Buffer({"buffer": {"schema_verified": True}}, tr); out = io.StringIO()
        with contextlib.redirect_stdout(out): self.assertEqual(D.cmd_channels(None, b), 0)
        self.assertIn("REMINDER ONLY", out.getvalue()); self.assertIn("automatic publishing possible", out.getvalue())

class GateTests(unittest.TestCase):
    def test_qa_missing_or_for_other_file_blocks(self):
        m = mani("001"); del m["qa"]; plan, sk = D.make_plan(C, {"001": m}, []); self.assertEqual(plan, []); self.assertIn("QA", sk[0][2])
        m = mani("001"); m["qa"]["final_sha256"] = "b" * 64; plan, sk = D.make_plan(C, {"001": m}, []); self.assertEqual(plan, [])
    def test_same_flag_twice_pauses_channel_and_blocks_repost(self):
        c = json.loads(json.dumps(C)); D.save(D.CONFIG, c); D.save(D.LEDGER, [{"id": "001", "channel": "tiktok", "day": D.today(), "status": "sent", "buffer_post_id": "p"}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.main(["flag", "--only", "001", "tiktok", "--reason", "Unoriginal content"]); self.assertFalse(D.cfg()["channels"]["tiktok"].get("paused"))
            D.main(["flag", "--only", "002", "tiktok", "--reason", "unoriginal   content"])
        self.assertTrue(D.cfg()["channels"]["tiktok"]["paused"]); self.assertEqual(D.ledger()[0]["status"], "flagged")
        plan, sk = D.make_plan(D.cfg(), {"003": mani("003")}, []); self.assertNotIn("tiktok", {p["channel"] for p in plan})

class WorkflowPermissionTests(unittest.TestCase):
    """Run #6 failed because the job that reads the DRAFT release had contents: read. Pin the permissions of every job."""
    def setUp(self):
        try: import yaml
        except ImportError: self.skipTest("PyYAML not installed")
        wf = Path(__file__).resolve().parents[4] / ".github" / "workflows" / "daily-post.yml"
        if not wf.exists(): self.skipTest("workflow not found")
        self.jobs = yaml.safe_load(wf.read_text())["jobs"]
    def steps_text(self, job): return "\n".join(str(s.get("run", "")) for s in job.get("steps", []))
    def test_jobs_that_fetch_the_draft_release_have_contents_write(self):
        fetchers = [n for n, j in self.jobs.items() if "$PY fetch" in self.steps_text(j)]
        self.assertEqual(sorted(fetchers), ["auto-stage", "cleanup-check", "stage"])                    # every job that reads the draft release
        for n in fetchers: self.assertEqual(self.jobs[n]["permissions"].get("contents"), "write", n)
    def test_contents_write_only_where_needed(self):
        allowed = {"stage": "reads the draft release", "publish": "pushes the ledger", "reconcile": "pushes the ledger", "cleanup-check": "reads the draft release and pushes the ledger", "auto-plan": "lists the draft release, commits status", "auto-stage": "reads the draft release", "auto-publish": "pushes the ledger"}
        for n, j in self.jobs.items():
            if j.get("permissions", {}).get("contents") == "write": self.assertIn(n, allowed, f"{n} must not have contents: write")
    def test_other_permissions_stay_minimal(self):
        for n in ("deploy", "cleanup-deploy", "auto-deploy"): self.assertEqual(self.jobs[n]["permissions"], {"pages": "write", "id-token": "write"})
        for n in ("plan", "channels"): self.assertEqual(self.jobs[n]["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["stage"]["permissions"], {"contents": "write"})        # nothing else (no pages, no id-token)
    def test_jobs_that_read_the_plan_check_out_the_latest_main(self):
        # runs #15/#16: auto-stage used the trigger commit, so it saw a stale auto_plan.json, staged nothing, and verify-urls got HTTP 404
        for n in ("auto-stage", "auto-publish"):
            steps = self.jobs[n]["steps"]; co = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
            self.assertEqual((co.get("with") or {}).get("ref"), "main", n); self.assertTrue(any("git pull" in str(s.get("run", "")) for s in steps), n)
    def test_workflow_cannot_be_triggered_by_a_push_or_pr(self):
        import yaml
        wf = Path(__file__).resolve().parents[4] / ".github" / "workflows" / "daily-post.yml"; on = yaml.safe_load(wf.read_text()).get("on") or yaml.safe_load(wf.read_text()).get(True)
        self.assertEqual(sorted(on), ["schedule", "workflow_dispatch"])                  # no push / pull_request trigger, ever

class AutoPlanTests(unittest.TestCase):
    NY = D.ZoneInfo("America/New_York")
    def cfg(self, **kw):
        c = json.loads(json.dumps(C)); c["auto"] = {"enabled": True, "owner_approval": "x", "slots": ["12:00", "15:00", "18:00"], "daily_per_channel": 3, "start_number": 2, "plan_after": "06:00", "timezone": "America/New_York"}
        c["channels"] = {k: {"enabled": True, "daily_enabled": True, "channelId": "X"} for k in ("youtube", "tiktok")}; c.update(kw); return c
    def mans(self, *ids): return {f"{i:03d}": mani(f"{i:03d}") for i in ids}
    def assets(self, mans): return {m["asset"]: 10 for m in mans.values()}
    def now(self, h=7, m=0): return dt.datetime(2026, 12, 1, h, m, tzinfo=self.NY)
    def test_three_slots_number_order_same_video_on_both(self):
        mans = self.mans(2, 3, 4, 5); items, notes, days, _ = D.auto_plan(self.cfg(), mans, [], self.assets(mans), self.now(), {"youtube": 1, "tiktok": 1})
        by = {(i["slot"], i["channel"]): i["id"] for i in items}
        self.assertEqual([by[(f"2026-12-01T{s}", "youtube")] for s in ("12:00", "15:00", "18:00")], ["002", "003", "004"])
        self.assertEqual(by, {**by, **{(k[0], "tiktok"): v for k, v in by.items()}})
        self.assertTrue(all(i["due"].endswith(".000Z") for i in items)); self.assertEqual(items[0]["due"], "2026-12-01T17:00:00.000Z")      # 12:00 EST = 17:00 UTC
    def test_waits_for_001_confirmation_per_platform(self):
        mans = self.mans(2, 3, 4); items, notes, _, _ = D.auto_plan(self.cfg(), mans, [], self.assets(mans), self.now(), {"youtube": 1})
        self.assertEqual({i["channel"] for i in items}, {"youtube"}); self.assertTrue(any("waits for its 001" in n for n in notes))
    def test_skips_ineligible_and_does_not_fill(self):
        mans = self.mans(2, 3, 4); mans["002"]["qa"]["passed"] = False; assets = self.assets(mans); del assets["004.mp4"]
        items, notes, _, _ = D.auto_plan(self.cfg(), mans, [], assets, self.now(), {"youtube": 1, "tiktok": 1})
        self.assertEqual([i["id"] for i in items if i["channel"] == "youtube"], ["003"]); self.assertTrue(any("no eligible video" in n for n in notes))
    def test_past_or_close_slot_is_skipped_not_caught_up(self):
        mans = self.mans(2, 3, 4); items, notes, _, _ = D.auto_plan(self.cfg(), mans, [], self.assets(mans), self.now(11, 50), {"youtube": 1, "tiktok": 1})
        self.assertEqual(sorted({i["slot"][-5:] for i in items}), ["15:00", "18:00"]); self.assertTrue(any("skipped" in n for n in notes))
    def test_each_video_once_per_platform_and_failure_on_one_does_not_repost_other(self):
        mans = self.mans(2, 3, 4); led = [{"id": "002", "channel": "youtube", "day": "2026-11-30", "status": "sent", "slot": "2026-11-30T12:00"}, {"id": "002", "channel": "tiktok", "day": "2026-11-30", "status": "error", "slot": "2026-11-30T12:00"}]
        items, _, _, _ = D.auto_plan(self.cfg(), mans, led, self.assets(mans), self.now(), {"youtube": 1, "tiktok": 1})
        self.assertEqual([i["id"] for i in items if i["channel"] == "youtube"][0], "003")       # YouTube never gets 002 again
        self.assertEqual([i["id"] for i in items if i["channel"] == "tiktok"][0], "002")        # TikTok may retry its own failed 002, once
    def test_flag_paused_channel_and_hold_and_start_number(self):
        c = self.cfg(hold_from=5); c["channels"]["tiktok"]["paused"] = True; mans = self.mans(1, 2, 3, 4, 5, 6)
        items, notes, _, _ = D.auto_plan(c, mans, [], self.assets(mans), self.now(), {"youtube": 1, "tiktok": 1})
        self.assertEqual({i["channel"] for i in items}, {"youtube"}); self.assertEqual([i["id"] for i in items], ["002", "003", "004"]); self.assertTrue(any("PAUSED" in n for n in notes))
    def test_one_slot_never_posted_twice(self):
        mans = self.mans(2, 3, 4, 5); led = [{"id": "002", "channel": "youtube", "day": "2026-12-01", "status": "scheduled", "slot": "2026-12-01T12:00"}]
        items, _, _, _ = D.auto_plan(self.cfg(), mans, led, self.assets(mans), self.now(), {"youtube": 1, "tiktok": 1})
        self.assertNotIn(("2026-12-01T12:00", "youtube"), {(i["slot"], i["channel"]) for i in items})
    def test_owner_approved_tiktok_test_posts_immediately_once(self):
        c = self.cfg(); c["channels"]["tiktok"].update({"test_video": "001", "daily_enabled": False}); mans = self.mans(1)
        items, _, _, _ = D.auto_plan(c, mans, [], self.assets(mans), self.now(), {})
        self.assertEqual([(i["id"], i["channel"], i.get("test")) for i in items], [("001", "tiktok", True)])
        led = [{"id": "001", "channel": "tiktok", "day": "2026-12-01", "status": "scheduled"}]
        self.assertEqual(D.auto_plan(c, mans, led, self.assets(mans), self.now(), {})[0], [])
    def test_stock_days_and_low_stock_number(self):
        mans = self.mans(2, 3, 4, 5, 6, 7, 8); _, _, days, ready = D.auto_plan(self.cfg(), mans, [], self.assets(mans), self.now(), {"youtube": 1, "tiktok": 1})
        self.assertEqual(days, 2); self.assertEqual(len(ready["youtube"]), 7)
    def test_auto_publish_requires_enable_and_stops_on_unknown(self):
        c = self.cfg(); D.save(D.CONFIG, c); mans = self.mans(2); D.save(D.MANI / "002.json", mans["002"]); D.save(D.LEDGER, [])
        D.save(D.QDIR / "auto_plan.json", [{"id": "002", "channel": "youtube", "slot": "2026-12-01T12:00", "due": "2026-12-01T17:00:00.000Z"}])
        fb = PublishSafety.FakeBuf("ambiguous"); self.assertEqual(D.cmd_auto_publish(None, fb), 3); self.assertEqual(D.ledger()[0]["status"], "unknown")
        fb2 = PublishSafety.FakeBuf(); self.assertEqual(D.cmd_auto_publish(None, fb2), 0); self.assertEqual(fb2.n, 0)      # the unclear item is never re-sent
        c["auto"]["enabled"] = False; D.save(D.CONFIG, c); D.save(D.LEDGER, [])
        with self.assertRaises(D.Refuse): D.cmd_auto_publish(None, PublishSafety.FakeBuf())

class PackTests(unittest.TestCase):
    def test_pack_members_need_presence_size_and_verification(self):
        packs = {"p.zip": {"size": 100, "members": {"002.mp4": {"size": 10, "sha256": "a"}}, "verified": None}}
        self.assertEqual(D.merged_assets({"p.zip": 100}, packs), {"p.zip": 100})                      # not verified yet: members unusable
        packs["p.zip"]["verified"] = True
        self.assertEqual(D.merged_assets({"p.zip": 100}, packs)["002.mp4"], 10)
        self.assertNotIn("002.mp4", D.merged_assets({"p.zip": 99}, packs))                            # wrong size: pack ignored
        self.assertNotIn("002.mp4", D.merged_assets({}, packs))
    def test_build_extract_roundtrip_is_byte_identical(self):
        vd = Path(D.ROOT) / "videos" / "009-x"; vd.mkdir(parents=True, exist_ok=True); data = os.urandom(5000); (vd / "final.mp4").write_bytes(data)
        m = mani("009-x"); m["asset"] = "009-x.mp4"; m["sha256"] = D.sha256(vd / "final.mp4"); m["size"] = len(data); D.save(D.MANI / "009-x.json", m); D.save(D.PACKS, {})
        out = Path(tmp) / "packout"; out.mkdir(exist_ok=True); zp = D.build_pack("pack-t.zip", ["009-x"], out)
        got = D.extract_member(zp, "009-x.mp4", out / "ex") if (out / "ex").mkdir(exist_ok=True) is None else None
        self.assertEqual(got.read_bytes(), data); self.assertEqual(D.load(D.PACKS)["pack-t.zip"]["members"]["009-x.mp4"]["sha256"], m["sha256"])
        self.assertEqual(D.find_pack(D.load(D.PACKS), "009-x.mp4"), "pack-t.zip")
    def test_build_pack_refuses_a_changed_file(self):
        D.save(D.MANI / "009-x.json", {**mani("009-x"), "asset": "009-x.mp4", "sha256": "0" * 64})
        with self.assertRaises(D.Refuse): D.build_pack("p2.zip", ["009-x"], Path(tmp))

class CaptionTests(unittest.TestCase):
    POOL = {"generic": ["howitworks"], "categories": ["science", "physics", "chemistry", "engineering"], "banned": ["followme"], "youtube_fixed": ["fyp", "viral"], "tiktok_fixed": ["fyp", "viral", "aivoice"]}
    POST = {"hook": "Your microwave doesn't heat your food. Your food does.", "hashtags": ["microwave", "howitworks", "science", "physics"]}
    def test_youtube_is_hook_plus_fyp_viral_and_one_topic_tag(self):
        t = D.build_captions(self.POST, "AI narration: x", self.POOL)["youtube"]["text"]
        self.assertEqual(t, "Your microwave doesn't heat your food. Your food does.\n\n#fyp #viral #microwave")
    def test_tiktok_is_hook_plus_fyp_viral_aivoice_and_two_topic_tags(self):
        t = D.build_captions(self.POST, "AI narration: x", self.POOL)["tiktok"]["text"]
        self.assertEqual(t.splitlines()[-1], "#fyp #viral #aivoice #microwave #science"); self.assertEqual(len([w for w in t.split() if w.startswith("#")]), 5)
    def test_no_long_description_and_no_ai_line_unless_a_label_is_needed(self):
        c = D.build_captions(self.POST, "AI narration: x", self.POOL)
        for ch in c: self.assertNotIn("AI narration", c[ch]["text"]); self.assertEqual(len(c[ch]["text"].strip().split("\n\n")), 2)
        c2 = D.build_captions(self.POST, "AI narration: x", self.POOL, ai_label=True); self.assertIn("AI narration: x", c2["youtube"]["text"]); self.assertNotIn("AI narration", c2["tiktok"]["text"])
    def test_ai_label_rule_only_generic_voice_animated(self):
        vd = Path(D.ROOT) / "videos" / "007-x"; vd.mkdir(parents=True, exist_ok=True); (Path(D.ROOT) / "channel.json").write_text(json.dumps({"generic_voices": ["am_adam"]}))
        for cfgv, want in (({"voice": "am_adam"}, False), ({"voice": "cloned_me"}, True), ({"voice": "am_adam", "ai_label": True}, True), ({"voice": "am_adam", "realistic_content": True}, True)):
            (vd / "config.json").write_text(json.dumps(cfgv)); self.assertEqual(D.ai_label_needed("007-x"), want, cfgv)
    def test_hook_is_required(self):
        pj = Path(D.ROOT) / "videos" / "007-x" / "publish"; pj.mkdir(parents=True, exist_ok=True); (pj / "post.json").write_text(json.dumps({"hashtags": ["a"], "caption": "c"}))
        with self.assertRaises(D.Refuse): D.cmd_captions(type("A", (), {"only": ["007-x"]})())
    def test_the_text_sent_to_buffer_has_the_hashtags_and_the_flag_follows_the_manifest(self):
        import buffer_schema as S
        m = mani("001"); m["captions"] = {"youtube": "Hook\n\n#fyp #viral #a", "tiktok": "Hook\n\n#fyp #viral #aivoice #a #b"}; m["ai_generated"] = False
        for ch, n in (("youtube", 3), ("tiktok", 5)):
            inp = S.build_input({"buffer": {"ai_generated_flag": True}}, m, ch, "https://u/x.mp4", "c1"); self.assertEqual(len([w for w in inp["text"].split() if w.startswith("#")]), n)
            self.assertIs(inp["metadata"][ch]["isAiGenerated"], False)                                  # the AI toggle is OFF; TikTok keeps #aivoice in the caption
        m["ai_generated"] = True; self.assertIs(S.build_input({"buffer": {}}, m, "tiktok", "u", "c")["metadata"]["tiktok"]["isAiGenerated"], True)
    def test_status_flags_a_buffer_text_that_lost_its_hashtags(self):
        m = mani("001"); m["captions"] = {"youtube": "Body #a #b #c"}; D.save(D.MANI / "001.json", m); D.save(D.CONFIG, C)
        D.save(D.LEDGER, [{"id": "001", "channel": "youtube", "day": D.today(), "status": "scheduled", "buffer_post_id": "P", "text_sha": D.hashlib.sha256(b"Body #a #b #c").hexdigest()[:16]}])
        class FB:
            class S:
                @staticmethod
                def post_detail(b, i): return {"status": "sent", "text": "Body", "link": None}
        D.cmd_status(None, FB()); e = D.ledger()[0]; self.assertFalse(e["text_ok"]); self.assertEqual(e["hashtags_in_buffer"], 0)
    def test_001_confirmation_needs_the_read_back_ai_flag_to_equal_what_was_sent(self):
        D.save(D.CONFIG, {**C, "auto": {"first_video": "001-microwave"}}); D.save(D.QDIR / "confirmed.json", {})
        D.save(D.LEDGER, [{"id": "001-microwave", "channel": "youtube", "day": D.today(), "status": "sent", "buffer_post_id": "P", "link": "https://y", "public_check": True, "privacy": "public", "ai_flag": False, "ai_sent": False}])
        class FB:
            class S:
                @staticmethod
                def post_detail(b, i): return {"status": "sent", "text": None, "link": "https://y"}
        D.cmd_status(None, FB()); self.assertIn("youtube", D.load(D.QDIR / "confirmed.json"))

class SchemaTests2(unittest.TestCase):
    """Run #9 failed live with: Unknown type "PostSuccess". These tests check every Buffer document against Buffer's published schema."""
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).parent)); import schema_check as SC; cls.SC = SC
        cls.S = json.loads((Path(__file__).parent / "buffer_schema_snapshot.json").read_text())
    def test_every_document_is_valid_against_the_published_schema(self):
        self.assertEqual(D.validate_documents(self.S), [])
    def test_the_checker_catches_the_exact_run_9_mistake(self):
        bad = "query P($id: PostId!) { post(input: { id: $id }) { __typename ... on PostSuccess { post { id } } ... on ChannelReconnectRequired { message } } }"
        errs = self.SC.validate(bad, self.S); self.assertTrue(any('Unknown type "PostSuccess"' in e for e in errs)); self.assertTrue(any("ChannelReconnectRequired" in e for e in errs))
    def test_the_checker_catches_a_made_up_field_and_a_bad_input_field(self):
        self.assertTrue(self.SC.validate("query { account { nope } }", self.S))
        self.assertTrue(self.SC.validate_input({"text": "x", "channelId": "c", "schedulingType": "automatic", "mode": "shareNow", "bogus": 1}, "CreatePostInput", self.S))
    def test_post_query_reads_the_post_directly(self):
        calls = []
        def tr(doc, v): calls.append(doc); return {"data": {"post": {"id": "P", "status": "sent", "text": "t #a", "sentAt": "x", "externalLink": "https://l", "error": None, "metadata": {"privacy": "public", "isAiGenerated": True}}}}
        import buffer_schema as B; c = D.Buffer({"buffer": {"schema_verified": True}}, tr)
        d = B.post_detail(c, "P"); self.assertEqual((d["status"], d["link"], d["privacy"], d["ai"]), ("sent", "https://l", "public", True)); self.assertEqual(B.post_status(c, "P"), "sent")

class ResilienceTests(unittest.TestCase):
    def test_one_unreadable_post_does_not_stop_status_and_is_never_reposted(self):
        c = json.loads(json.dumps(C)); D.save(D.CONFIG, c); D.save(D.MANI / "001.json", mani("001"))
        D.save(D.LEDGER, [{"id": "001", "channel": "youtube", "day": D.today(), "status": "scheduled", "buffer_post_id": "BAD"}, {"id": "002", "channel": "youtube", "day": D.today(), "status": "scheduled", "buffer_post_id": "OK"}])
        class S:
            @staticmethod
            def post_detail(b, i):
                if i == "BAD": raise RuntimeError("Unknown type")
                return {"status": "sent", "text": None, "link": None}
        class FB: pass
        FB.S = S; D.cmd_status(None, FB()); led = D.ledger()
        self.assertEqual(led[0]["status"], "scheduled"); self.assertIn("status_error", led[0]); self.assertEqual(led[1]["status"], "sent")
        plan, _ = D.make_plan(c, {"001": mani("001")}, led); self.assertNotIn(("001", "youtube"), {(p["id"], p["channel"]) for p in plan})      # 001 on youtube is not planned again
    def test_ambiguous_result_stops_only_that_channel(self):
        c = json.loads(json.dumps(C)); c["auto"] = {"enabled": True, "owner_approval": "x"}; D.save(D.CONFIG, c); D.save(D.MANI / "002.json", mani("002")); D.save(D.MANI / "003.json", mani("003")); D.save(D.LEDGER, [])
        D.save(D.QDIR / "auto_plan.json", [{"id": "002", "channel": "youtube", "slot": "s1", "due": "d"}, {"id": "003", "channel": "youtube", "slot": "s2", "due": "d"}, {"id": "002", "channel": "tiktok", "slot": "s1", "due": "d"}])
        class FB:
            def create_post(s, m, ch, url, chid):
                if ch == "youtube": raise D.Refuse("Buffer request failed: TimeoutError")
                return "T1"
        self.assertEqual(D.cmd_auto_publish(None, FB()), 3); st = {(e["id"], e["channel"]): e["status"] for e in D.ledger()}
        self.assertEqual(st, {("002", "youtube"): "unknown", ("002", "tiktok"): "scheduled"})                    # 003 on youtube was not attempted

class VerifyUrlTests(unittest.TestCase):
    class R:
        def __init__(s, st, ct, rng): s.status = st; s.headers = {"Content-Type": ct, "Content-Range": rng}
        def __enter__(s): return s
        def __exit__(s, *a): return False
    class Op:
        def __init__(s, outcomes): s.o = list(outcomes); s.n = 0
        def open(s, req, timeout=0):
            s.n += 1; x = s.o.pop(0) if s.o else s.o_last
            if isinstance(x, Exception): raise x
            return x
    def setup_plan(self):
        c = json.loads(json.dumps(C)); c["pages_base_url"] = "https://x.github.io/r"; D.save(D.CONFIG, c); m = mani("002"); m["size"] = 10; D.save(D.MANI / "002.json", m); D.save(D.LEDGER, [])
        D.save(D.QDIR / "auto_plan.json", [{"id": "002", "channel": "youtube", "slot": "s", "due": "d"}])
    def args(self): return type("A", (), {"only": None, "auto": True})()
    def test_retries_until_pages_is_live_then_passes(self):
        import urllib.error as ue; self.setup_plan()
        op = self.Op([ue.HTTPError("u", 404, "nf", {}, None), ue.URLError("dns"), self.R(206, "video/mp4", "bytes 0-0/10")]); slept = []
        self.assertEqual(D.cmd_verify_urls(self.args(), opener=op, sleep=slept.append, tries=5, wait=15), 0); self.assertEqual((op.n, slept), (3, [15, 15]))
    def test_never_passes_a_redirect_or_wrong_size(self):
        self.setup_plan(); op = self.Op([]); op.o_last = self.R(206, "video/mp4", "bytes 0-0/999")
        with self.assertRaises(D.Refuse): D.cmd_verify_urls(self.args(), opener=op, sleep=lambda s: None, tries=3, wait=1)
        self.assertEqual(op.n, 3)

class PublicCheckTests(unittest.TestCase):
    class Op:
        def __init__(s, results): s.r = results; s.urls = []
        def open(s, req, timeout=0):
            s.urls.append(req.full_url); x = s.r.pop(0)
            if isinstance(x, Exception): raise x
            return x
    class R:
        status = 200
        def __enter__(s): return s
        def __exit__(s, *a): return False
    def test_tiktok_tries_the_canonical_www_form_too(self):
        import urllib.error as ue; op = self.Op([ue.HTTPError("u", 404, "nf", {}, None), self.R()])
        ok, code = D.public_check("tiktok", "https://tiktok.com/@a/video/1", op); self.assertEqual((ok, code), (True, 200)); self.assertIn("www.tiktok.com%2F%40a", op.urls[1])
    def test_a_private_video_stays_false_with_its_code(self):
        import urllib.error as ue; op = self.Op([ue.HTTPError("u", 400, "bad", {}, None), ue.HTTPError("u", 400, "bad", {}, None)])
        self.assertEqual(D.public_check("tiktok", "https://tiktok.com/@a/video/1", op), (False, 400))

class FourADayTests(unittest.TestCase):
    NY = D.ZoneInfo("America/New_York")
    def cfg(self):
        c = json.loads(json.dumps(C)); c["auto"] = {"enabled": True, "owner_approval": "x", "slots": ["12:00", "15:00", "18:00", "21:00"], "daily_per_channel": 4, "start_number": 2, "plan_after": "06:00", "timezone": "America/New_York", "low_stock_days": 3}
        c["max_per_channel_per_day"] = 4; c["channels"] = {k: {"enabled": True, "daily_enabled": True, "channelId": "X"} for k in ("youtube", "tiktok")}; return c
    def test_four_slots_in_number_order_on_both_platforms_with_exact_utc_times(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 9)}; assets = {m["asset"]: 10 for m in mans.values()}
        items, notes, days, ready = D.auto_plan(self.cfg(), mans, [], assets, dt.datetime(2026, 12, 1, 7, 0, tzinfo=self.NY), {"youtube": 1, "tiktok": 1})
        for ch in ("youtube", "tiktok"): self.assertEqual([i["id"] for i in items if i["channel"] == ch], ["002", "003", "004", "005"])
        self.assertEqual(sorted({i["due"] for i in items}), ["2026-12-01T17:00:00.000Z", "2026-12-01T20:00:00.000Z", "2026-12-01T23:00:00.000Z", "2026-12-02T02:00:00.000Z"])
        self.assertEqual(days, 1)      # 7 videos / 4 per day
    def test_never_more_than_four_a_day_even_if_called_again(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 12)}; assets = {m["asset"]: 10 for m in mans.values()}
        led = [{"id": f"00{i}", "channel": ch, "day": "2026-12-01", "status": "scheduled", "slot": f"2026-12-01T{s}"} for i, s in zip((2, 3, 4, 5), ("12:00", "15:00", "18:00", "21:00")) for ch in ("youtube", "tiktok")]
        items, _, _, _ = D.auto_plan(self.cfg(), mans, led, assets, dt.datetime(2026, 12, 1, 7, 30, tzinfo=self.NY), {"youtube": 1, "tiktok": 1}); self.assertEqual(items, [])
    def test_late_start_skips_passed_slots_and_does_not_dump_them(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 9)}; assets = {m["asset"]: 10 for m in mans.values()}
        items, notes, _, _ = D.auto_plan(self.cfg(), mans, [], assets, dt.datetime(2026, 12, 1, 17, 45, tzinfo=self.NY), {"youtube": 1, "tiktok": 1})       # 18:00 is under 20 min away
        self.assertEqual(sorted({i["slot"][-5:] for i in items}), ["21:00"]); self.assertTrue(any("skipped" in n for n in notes))
    def test_status_polls_only_after_the_post_was_due(self):
        e = {"slot": "2026-12-01T12:00", "status": "scheduled"}
        self.assertFalse(D.needs_poll(e, dt.datetime(2026, 12, 1, 12, 2, tzinfo=self.NY))); self.assertTrue(D.needs_poll(e, dt.datetime(2026, 12, 1, 12, 5, tzinfo=self.NY)))
        self.assertFalse(D.needs_poll({**e, "status_polls": 6, "link": "x"}, dt.datetime(2026, 12, 1, 13, 0, tzinfo=self.NY)))
        self.assertTrue(D.needs_poll({"slot": "test", "status": "scheduled"}, dt.datetime(2026, 12, 1, 1, 0, tzinfo=self.NY)))
    def test_api_budget_counts_and_alerts_near_the_free_cap(self):
        D.save(D.QDIR / "api_budget.json", {}); (D.QDIR / "alerts.md").write_text("")
        D.record_budget(10); D.record_budget(5); self.assertEqual(D.load(D.QDIR / "api_budget.json")[D.today()], 15)
        D.save(D.QDIR / "api_budget.json", {(dt.date.today() - dt.timedelta(days=3)).isoformat(): 2395}); D.record_budget(30)
        self.assertIn("API BUDGET", (D.QDIR / "alerts.md").read_text())
    def test_low_stock_alert_uses_four_a_day(self):
        (D.QDIR / "alerts.md").write_text(""); D.save(D.CONFIG, self.cfg()); mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 10)}
        for k, m in mans.items(): D.save(D.MANI / f"{k}.json", m)
        D.save(D.LEDGER, []); D.save(D.QDIR / "confirmed.json", {"youtube": 1, "tiktok": 1}); D.save(D.PACKS, {})
        os.environ.pop("GITHUB_TOKEN", None); D.cmd_auto_plan(None); self.assertIn("LOW STOCK", (D.QDIR / "alerts.md").read_text())

class LookAheadTests(unittest.TestCase):
    NY = D.ZoneInfo("America/New_York")
    def cfg(self):
        c = FourADayTests().cfg(); c["auto"]["lookahead_days"] = 1; c["auto"]["plan_after"] = "00:00"; return c
    def test_evening_run_schedules_tomorrows_four_slots_in_order(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 12)}; assets = {m["asset"]: 10 for m in mans.values()}
        items, notes, _, _ = D.auto_plan(self.cfg(), mans, [], assets, dt.datetime(2026, 12, 1, 22, 0, tzinfo=self.NY), {"youtube": 1, "tiktok": 1})
        yt = [(i["slot"], i["id"]) for i in items if i["channel"] == "youtube"]
        self.assertEqual(yt, [("2026-12-02T12:00", "002"), ("2026-12-02T15:00", "003"), ("2026-12-02T18:00", "004"), ("2026-12-02T21:00", "005")])
    def test_two_day_window_never_exceeds_four_per_day_and_keeps_number_order(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 20)}; assets = {m["asset"]: 10 for m in mans.values()}
        items, _, _, _ = D.auto_plan(self.cfg(), mans, [], assets, dt.datetime(2026, 12, 1, 7, 0, tzinfo=self.NY), {"youtube": 1, "tiktok": 1})
        yt = [i for i in items if i["channel"] == "youtube"]; self.assertEqual(len(yt), 8)
        from collections import Counter; self.assertEqual(set(Counter(i["slot"][:10] for i in yt).values()), {4}); self.assertEqual([i["id"] for i in yt], [f"{n:03d}" for n in range(2, 10)])
    def test_already_planned_slots_are_not_planned_again_next_run(self):
        mans = {f"{i:03d}": mani(f"{i:03d}") for i in range(2, 20)}; assets = {m["asset"]: 10 for m in mans.values()}
        first, _, _, _ = D.auto_plan(self.cfg(), mans, [], assets, dt.datetime(2026, 12, 1, 7, 0, tzinfo=self.NY), {"youtube": 1, "tiktok": 1})
        led = [{"id": i["id"], "channel": i["channel"], "day": "2026-12-01", "slot": i["slot"], "status": "scheduled"} for i in first]
        again, _, _, _ = D.auto_plan(self.cfg(), mans, led, assets, dt.datetime(2026, 12, 1, 7, 30, tzinfo=self.NY), {"youtube": 1, "tiktok": 1}); self.assertEqual(again, [])
    def test_verify_failure_is_written_to_alerts(self):
        (D.QDIR / "alerts.md").write_text(""); VerifyUrlTests().setup_plan(); op = VerifyUrlTests.Op([]); op.o_last = VerifyUrlTests.R(404, "text/html", "")
        with self.assertRaises(D.Refuse): D.cmd_verify_urls(VerifyUrlTests().args(), opener=op, sleep=lambda s: None, tries=2, wait=1)
        self.assertIn("verify-urls FAILED", (D.QDIR / "alerts.md").read_text())

class LegacyConfirmTest(unittest.TestCase):
    def test_tiktok_001_is_confirmed_by_the_public_check_when_the_old_entry_has_no_ai_sent(self):
        D.save(D.CONFIG, {**C, "auto": {"first_video": "001-microwave"}}); D.save(D.QDIR / "confirmed.json", {}); (D.QDIR / "alerts.md").write_text("")
        D.save(D.LEDGER, [{"id": "001-microwave", "channel": "tiktok", "day": "2026-11-28", "slot": "test", "status": "sent", "buffer_post_id": "P", "link": "https://tiktok.com/@a/video/1", "public_check": True, "ai_flag": True}])
        class FB:
            class S:
                @staticmethod
                def post_detail(b, i): return {"status": "sent", "text": None, "link": "https://tiktok.com/@a/video/1"}
        D.cmd_status(None, FB()); self.assertIn("tiktok", D.load(D.QDIR / "confirmed.json"))
    def test_a_flag_that_differs_from_what_was_sent_is_not_confirmed(self):
        D.save(D.CONFIG, {**C, "auto": {"first_video": "001-microwave"}}); D.save(D.QDIR / "confirmed.json", {})
        D.save(D.LEDGER, [{"id": "001-microwave", "channel": "tiktok", "day": "2026-11-28", "slot": "test", "status": "sent", "buffer_post_id": "P", "link": "https://tiktok.com/@a/video/1", "public_check": True, "ai_flag": True, "ai_sent": False}])
        class FB:
            class S:
                @staticmethod
                def post_detail(b, i): return {"status": "sent", "text": None, "link": "https://tiktok.com/@a/video/1"}
        D.cmd_status(None, FB()); self.assertNotIn("tiktok", D.load(D.QDIR / "confirmed.json"))

class RootTest(unittest.TestCase):
    def test_default_root_is_repo_root(self):
        r = subprocess.run([sys.executable, "-c", "import os,sys;os.environ.pop('DAILY_POST_ROOT',None);sys.path.insert(0,%r);import daily_post as D;print(D.ROOT)" % str(Path(__file__).parent)], capture_output=True, text=True)
        self.assertTrue((Path(r.stdout.strip()) / ".claude" / "skills" / "daily-post").is_dir(), r.stdout)

class ExitCodes(unittest.TestCase):
    def test_commands_exit_zero(self):
        D.save(D.CONFIG, C); D.save(D.MANI / "001.json", mani("001")); D.save(D.LEDGER, [])
        for cmd in (["plan"], ["summary"], ["publish"]):
            with contextlib.redirect_stdout(io.StringIO()): self.assertEqual(D.main(cmd), 0, cmd)
if __name__ == "__main__": unittest.main()
