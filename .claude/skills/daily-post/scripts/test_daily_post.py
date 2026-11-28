import json, os, subprocess, sys, tempfile, unittest, io, contextlib
from pathlib import Path
tmp = tempfile.mkdtemp(); os.environ["DAILY_POST_ROOT"] = tmp
sys.path.insert(0, str(Path(__file__).parent)); import daily_post as D

def mani(i, ok=True): return {"id": i, "approved_on": "2026-11-28" if ok else "", "asset": f"{i}.mp4", "sha256": "a" * 64, "size": 10, "duration_s": 75.0, "cover_offset_ms": 1000, "title": "t", "caption": "c #x", "channels": list(D.CHANNELS)}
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
            return {"data": {"post": {"__typename": "PostSuccess", "post": {"id": "P1", "status": "sent"}}}}
        c = {"buffer": {"schema_verified": True, "save_to_draft": True}}; b = D.Buffer(c, tr)
        self.assertEqual(b.create_post(mani("001"), "tiktok", "https://u/x.mp4", "c1"), "P1"); self.assertEqual(b.post_status("P1"), "sent")
    def test_limit_and_error_union_refuse(self):
        c = {"buffer": {"schema_verified": True}}
        b = D.Buffer(c, lambda d, v: {"data": {"dailyPostingLimits": [{"isAtLimit": True}]}})
        with self.assertRaises(D.Refuse): b.create_post(mani("001"), "tiktok", "u", "c1")
        b = D.Buffer(c, lambda d, v: {"data": {"dailyPostingLimits": []}, "errors": [{"message": "x"}]})
        with self.assertRaises(D.Refuse): b.create_post(mani("001"), "tiktok", "u", "c1")
        def tr(d, v): return {"data": {"dailyPostingLimits": []}} if "Limits" in d else {"data": {"createPost": {"__typename": "MutationError", "message": "Channel not found"}}}
        with self.assertRaises(D.Refuse): D.Buffer(c, tr).create_post(mani("001"), "tiktok", "u", "c1")
if __name__ == "__main__" and False: pass

class ApprovalTests(unittest.TestCase):
    def test_summary_shows_ids_and_instagram(self):
        plan = [{"id": "020", "channel": c} for c in D.CHANNELS] + [{"id": "021", "channel": "youtube"}, {"id": "021", "channel": "tiktok"}]
        line = D.summary_text(plan); self.assertIn("VIDEOS 020,021", line); self.assertIn("INSTAGRAM (PUBLIC): 020", line); self.assertIn("YouTube: 020,021", line)
        self.assertIn("Instagram: none", D.summary_text([{"id": "021", "channel": "tiktok"}]))
    def test_non_draft_locked_until_test_passed(self):
        c = json.loads(json.dumps(C)); c["buffer"] = {"schema_verified": True, "save_to_draft": False}
        D.save(D.CONFIG, c); D.save(D.MANI / "001.json", mani("001")); D.save(D.LEDGER, [])
        os.environ["LIVE"] = "1"
        try: self.assertEqual(D.main(["publish", "--live", "--confirm-instagram", "001"]), 2)
        finally: os.environ.pop("LIVE")
        self.assertEqual(D.ledger(), [])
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
