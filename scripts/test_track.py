#!/usr/bin/env python3
"""Self-check for track.py. Run: python3 scripts/test_track.py"""
import datetime, hashlib, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, time, unittest
from pathlib import Path

TRACK = Path(__file__).resolve().parent / "track.py"
DOCS = ["STATE", "ROADMAP", "ARCHITECTURE", "RESEARCH", "CHANGELOG", "DECISIONS"]
GITIGNORE = [".track.lock", "*.md.*.tmp", ".claude/settings.local.json", ".claude/settings.local.json.bak"]

# Test runs start from a few named variables, never a copy of the whole environment
BASE_VARS = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ", "USER", "GH_CONFIG_DIR")


def base_env():
    return {k: os.environ[k] for k in BASE_VARS if k in os.environ}


def h(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "proj"
        self.dir.mkdir()
        self.glob = self.tmp / "settings.json"
        self.glob.write_text(json.dumps({
            "permissions": {"defaultMode": "auto"},
            "enabledPlugins": {"a@m": True, "b@m": False},
            "autoMode": {"environment": ["$defaults", f"**Trusted repo**: other mentions {self.dir} here"]},
        }))
        ch = self.tmp / "claude"
        for s in ("alpha", "track", "pause", "safe-commit"):  # "track": a leftover personal copy, ignored
            (ch / "skills" / s).mkdir(parents=True)
            (ch / "skills" / s / "SKILL.md").write_text("x")
        (ch / "skills" / "_archive").mkdir()
        (ch / "commands").mkdir()
        (ch / "commands" / "pause.md").write_text("x")
        (ch / "commands" / "ask.md").write_text("x")
        (ch / "workflows").mkdir()
        (ch / "workflows" / "deep-dive.js").write_text("x")
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.write_picks()
        (self.tmp / "home").mkdir()
        env = base_env()
        # HOME in tmp: a default path that slips past a seam lands here, never in the real config dir
        self.env = dict(env, HOME=str(self.tmp / "home"), TRACK_TEST="1", TRACK_GLOBAL_SETTINGS=str(self.glob),
                        TRACK_BACKUP_DIR=str(self.tmp / "backups"), TRACK_CLAUDE_HOME=str(ch),
                        TRACK_DATA_DIR=str(self.data),
                        TRACK_PROJECTS_DIR=str(self.tmp / "projects"), CLAUDE_CODE_SESSION_ID="me",
                        TRACK_PICK_TIMEOUT="2", TRACK_NO_BROWSER="1",
                        TRACK_MANAGED_SETTINGS=str(self.tmp / "managed-settings.json"))

    PICKS = {"schema_version": 1, "revision": 1,
             "skills": {"pause": "on", "safe-commit": "on", "sigma": "on", "kappa": "name-only",
                        "omega": "user-invocable-only", "notinstalled": "on"},
             "plugins": ["zed@zm", "ghost@zm"], "hooks_all_off": False, "trust_line": True, "session_end_writer": True}

    def write_picks(self, **over):
        (self.data / "picks.json").write_text(json.dumps({**self.PICKS, **over}))

    def run_t(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(TRACK), *map(str, args)], env=self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def snapshot(self):
        return {str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file() and ".lock" not in p.name}

    def trust_count(self):
        env = json.loads(self.glob.read_text())["autoMode"]["environment"]
        return sum(1 for e in env if e.startswith(f"**Trusted repo**: {self.dir.resolve()} "))


class TestInit(Base):
    def test_green_init_creates_all(self):
        self.run_t("init", self.dir)
        for d in DOCS:
            self.assertTrue((self.dir / f"{d}.md").read_text().startswith("updated: "))
        self.assertIn("<!-- track:v1 -->", (self.dir / "STATE.md").read_text().splitlines()[1])
        self.assertIn("<!-- track:start -->", (self.dir / "CLAUDE.md").read_text())
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertIs(s["disableAllHooks"], False)
        self.assertNotIn("disableBundledSkills", s)  # bundled skills stay on
        self.assertEqual(s["enabledPlugins"], {"a@m": False, "b@m": False, "track@track": True})
        self.assertEqual(s["skillOverrides"], {"alpha": "off", "ask": "off", "deep-dive": "off", "pause": "on", "safe-commit": "on"})
        self.assertEqual(self.trust_count(), 1)
        self.assertEqual(len(list((self.tmp / "backups").iterdir())), 1)
        self.run_t("check", self.dir)

    def test_green_init_flips_hooks_back_on(self):
        (self.dir / ".claude").mkdir(parents=True, exist_ok=True)
        (self.dir / ".claude/settings.local.json").write_text('{"disableAllHooks": true}\n')
        self.run_t("init", self.dir)
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertIs(s["disableAllHooks"], False)

    def test_green_settings_removes_old_bundled_skills_off(self):
        self.run_t("init", self.dir, "--no-global")
        p = self.dir / ".claude" / "settings.local.json"
        s = json.loads(p.read_text())
        p.write_text(json.dumps({**s, "disableBundledSkills": True}))
        r = self.run_t("settings", self.dir)
        self.assertIn("changed disableBundledSkills: True -> removed", r.stdout)
        self.assertEqual(json.loads(p.read_text()), s)

    def test_edge_bundled_skills_false_is_left_alone(self):
        self.run_t("init", self.dir, "--no-global")
        p = self.dir / ".claude" / "settings.local.json"
        p.write_text(json.dumps({**json.loads(p.read_text()), "disableBundledSkills": False}))
        r = self.run_t("settings", self.dir)
        self.assertIn("settings: unchanged", r.stdout)
        self.assertIs(json.loads(p.read_text())["disableBundledSkills"], False)
        self.assertIn("check: ok", self.run_t("check", self.dir).stdout)

    def test_red_check_fails_on_leftover_bundled_skills_off(self):
        self.run_t("init", self.dir, "--no-global")
        p = self.dir / ".claude" / "settings.local.json"
        p.write_text(json.dumps({**json.loads(p.read_text()), "disableBundledSkills": True}))
        r = self.run_t("check", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("disableBundledSkills is true", r.stdout)

    def test_red_existing_doc_untouched(self):
        (self.dir / "STATE.md").write_text("my own notes\n")
        before = h(self.dir / "STATE.md")
        r = self.run_t("init", self.dir)
        self.assertEqual(h(self.dir / "STATE.md"), before)
        self.assertIn("skipped STATE.md", r.stdout)

    def test_edge_merge_keeps_old_keys_and_overrides(self):
        p = self.dir / ".claude"
        p.mkdir()
        (p / "settings.local.json").write_text(json.dumps({
            "disabledMcpjsonServers": ["graft"], "permissions": {"allow": ["Bash(python3 *)"]},
            "skillOverrides": {"track": "off", "alpha": "on"}, "enabledPlugins": {"a@m": True}}))
        r = self.run_t("init", self.dir)
        s = json.loads((p / "settings.local.json").read_text())
        self.assertEqual(s["disabledMcpjsonServers"], ["graft"])
        self.assertEqual(s["permissions"], {"allow": ["Bash(python3 *)"]})
        self.assertNotIn("defaultMode", s["permissions"])
        self.assertNotIn("track", s["skillOverrides"])  # plugin skill now: the bare key goes
        self.assertEqual(s["skillOverrides"]["alpha"], "on")  # folder opt-in kept
        self.assertIs(s["enabledPlugins"]["a@m"], True)
        self.assertNotIn("changed skillOverrides.alpha", r.stdout)
        self.assertIn("kept on by folder choice: ['a@m', 'alpha']", r.stdout)

    def test_green_settings_rerun_keeps_opt_ins_and_check_passes(self):
        self.run_t("init", self.dir, "--no-global")
        p = self.dir / ".claude" / "settings.local.json"
        s = json.loads(p.read_text())
        s["skillOverrides"]["alpha"] = "on"
        s["enabledPlugins"]["b@m"] = True
        p.write_text(json.dumps(s))
        self.run_t("settings", self.dir)
        s = json.loads(p.read_text())
        self.assertEqual(s["skillOverrides"]["alpha"], "on")
        self.assertIs(s["enabledPlugins"]["b@m"], True)
        r = self.run_t("check", self.dir)
        self.assertIn("note: on by folder choice (kept): ['b@m', 'alpha']", r.stdout)
        self.assertIn("check: ok", r.stdout)

    def test_edge_malformed_settings(self):
        p = self.dir / ".claude"
        p.mkdir()
        (p / "settings.local.json").write_text("{not json")
        r = self.run_t("init", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertEqual((p / "settings.local.json").read_text(), "{not json")

    def test_edge_twice_no_change(self):
        self.run_t("init", self.dir)
        before = self.snapshot()
        r = self.run_t("init", self.dir)
        self.assertEqual(self.snapshot(), before, r.stdout)
        self.assertEqual(self.trust_count(), 1)

    def test_edge_claude_md_append_only(self):
        (self.dir / "CLAUDE.md").write_text("# Mine\nkeep me")
        orig = (self.dir / "CLAUDE.md").read_bytes()
        self.run_t("init", self.dir)
        new = (self.dir / "CLAUDE.md").read_bytes()
        self.assertTrue(new.startswith(orig))
        self.assertEqual(new.count(b"<!-- track:start -->"), 1)
        self.run_t("init", self.dir)
        self.assertEqual((self.dir / "CLAUDE.md").read_bytes(), new)

    def test_red_gitignore_in_non_git_folder_gets_4_lines_and_notice(self):
        r = self.run_t("init", self.dir)
        self.assertEqual((self.dir / ".gitignore").read_text().splitlines(), GITIGNORE)
        self.assertIn("is not a git repo", r.stdout)
        (self.dir / ".git").mkdir()
        r = self.run_t("init", self.dir)
        self.assertEqual((self.dir / ".gitignore").read_text().splitlines(), GITIGNORE)  # no duplicates
        self.assertNotIn("is not a git repo", r.stdout)

    def test_edge_gitignore_in_subfolder_of_repo(self):
        subprocess.run(["git", "init", "-q", str(self.dir)], check=True)
        sub = self.dir / "sub"
        sub.mkdir()
        self.run_t("init", sub)
        self.assertEqual((sub / ".gitignore").read_text().splitlines(), GITIGNORE)
        self.assertFalse((self.dir / ".gitignore").exists())

    def test_green_safe_commit_stays_on(self):
        self.run_t("init", self.dir)
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertEqual(s["skillOverrides"]["safe-commit"], "on")
        s["skillOverrides"]["safe-commit"] = "off"  # hand edit or old init
        (self.dir / ".claude/settings.local.json").write_text(json.dumps(s))
        self.assertEqual(self.run_t("check", self.dir, ok=False).returncode, 1)
        self.run_t("settings", self.dir)
        self.run_t("check", self.dir)

    def install_keep_items(self):
        ch = Path(self.env["TRACK_CLAUDE_HOME"])
        for n in ("kappa", "sigma"):
            (ch / "skills" / n).mkdir(parents=True)
            (ch / "skills" / n / "SKILL.md").write_text("x")
        (ch / "commands" / "omega.md").write_text("x")
        g = json.loads(self.glob.read_text())
        g["enabledPlugins"]["zed@zm"] = False  # off globally, still kept on in the folder
        self.glob.write_text(json.dumps(g))

    def test_green_keep_list_written_with_modes(self):
        self.install_keep_items()
        self.run_t("init", self.dir)
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        so, ep = s["skillOverrides"], s["enabledPlugins"]
        self.assertEqual((so["sigma"], so["kappa"], so["omega"]), ("on", "name-only", "user-invocable-only"))
        self.assertEqual(so["alpha"], "off")
        self.assertIs(ep["zed@zm"], True)
        self.assertIs(ep["a@m"], False)
        self.assertNotIn("notinstalled", so)  # picked but not installed: not written
        self.assertNotIn("ghost@zm", ep)
        r = self.run_t("check", self.dir)
        self.assertNotIn("folder choice", r.stdout)  # keep-list items are not reported as folder opt-ins

    def test_red_keep_list_mode_drift_fails_check_and_settings_restores(self):
        self.install_keep_items()
        self.run_t("init", self.dir)
        p = self.dir / ".claude/settings.local.json"
        s = json.loads(p.read_text())
        s["skillOverrides"]["kappa"] = "off"
        s["enabledPlugins"]["zed@zm"] = False
        p.write_text(json.dumps(s))
        r = self.run_t("check", self.dir, ok=False)
        self.assertIn("skill kappa is not 'name-only'", r.stdout)
        self.assertIn("keep list are not on", r.stdout)
        self.run_t("settings", self.dir)
        self.run_t("check", self.dir)

    def test_edge_folder_on_beats_weaker_keep_mode(self):
        self.install_keep_items()
        self.run_t("init", self.dir)
        p = self.dir / ".claude/settings.local.json"
        s = json.loads(p.read_text())
        s["skillOverrides"]["kappa"] = "on"  # picks say name-only; the folder wants it fully on
        p.write_text(json.dumps(s))
        self.run_t("settings", self.dir)
        self.assertEqual(json.loads(p.read_text())["skillOverrides"]["kappa"], "on")
        r = self.run_t("check", self.dir)
        self.assertIn("folder choice (kept): ['kappa']", r.stdout)

    def test_edge_no_dir_in_non_git_folder_uses_cwd(self):
        r = subprocess.run([sys.executable, str(TRACK), "init"], env=dict(self.env, GIT_CEILING_DIRECTORIES=str(self.tmp)),
                           cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.dir / "STATE.md").exists())
        self.assertFalse(any("fatal" in p.name for p in self.dir.iterdir()))

    def test_red_relative_dir_rejected_nothing_created(self):
        before = sorted(self.dir.iterdir())
        r = subprocess.run([sys.executable, str(TRACK), "init", "fatal: not a git repository"], env=self.env,
                           cwd=self.dir, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sorted(self.dir.iterdir()), before)

    def test_refuses_real_settings_under_test(self):
        env = dict(self.env)
        del env["TRACK_GLOBAL_SETTINGS"]
        r = subprocess.run([sys.executable, str(TRACK), "init", str(self.dir)], env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing", r.stderr)


class TestRepoTop(Base):
    def make_repo_with_sub(self):
        repo = self.tmp / "repo"
        sub = repo / "sub"
        sub.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self.run_t("init", sub)
        (repo / ".claude").mkdir()
        return repo, sub

    def test_red_repo_top_override_warned_by_check(self):
        repo, sub = self.make_repo_with_sub()
        (repo / ".claude/settings.local.json").write_text(json.dumps(
            {"skillOverrides": {"alpha": "name-only", "track": "on"}, "enabledPlugins": {"a@m": True}}))
        r = self.run_t("check", sub)  # a warning, not a failure
        self.assertIn("WARN skill alpha: folder says 'off'", r.stdout)
        self.assertIn("WARN plugin a@m: folder says False", r.stdout)
        self.assertNotIn("skill track:", r.stdout)  # same value: no warning

    def test_green_no_warning_in_repo_top_or_without_file(self):
        repo, sub = self.make_repo_with_sub()
        self.assertNotIn("WARN", self.run_t("check", sub).stdout)  # repo top has no settings.local.json
        self.run_t("init", repo)
        self.assertNotIn("WARN", self.run_t("check", repo).stdout)  # folder is the repo top itself


class TestProbe(Base):
    def fake_claude(self, **over):
        init = {"type": "system", "subtype": "init", "permissionMode": "auto", "skills": ["track:track", "safe-commit", "doctor"],
                "slash_commands": ["track:track", "pause", "safe-commit", "doctor"], "plugins": []}
        init.update(over)
        out = self.tmp / "init.jsonl"
        out.write_text(json.dumps(init) + "\n")
        bin_ = self.tmp / "fake-claude"
        bin_.write_text(f"#!/bin/sh\ncat {out}\n")
        bin_.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(bin_)
        self.run_t("init", self.dir)

    def test_green_pause_command_counts_as_loaded(self):
        self.fake_claude()
        r = self.run_t("probe", self.dir)
        self.assertIn("slash commands=['track:track', 'pause', 'safe-commit']", r.stdout)

    def test_red_probe_warns_on_repo_top_override(self):
        subprocess.run(["git", "init", "-q", str(self.tmp)], check=True)  # self.dir becomes a subfolder of a repo
        (self.tmp / ".claude").mkdir()
        (self.tmp / ".claude/settings.local.json").write_text(json.dumps({"skillOverrides": {"alpha": "name-only"}}))
        self.fake_claude()
        r = self.run_t("probe", self.dir)
        self.assertIn("probe: WARN skill alpha: folder says 'off'", r.stdout)

    def test_red_keep_on_skill_not_loaded(self):
        self.fake_claude(skills=["track:track", "doctor"], slash_commands=["track:track", "pause"])
        r = self.run_t("probe", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("should be on are not loaded: ['safe-commit']", r.stderr)

    def test_red_off_skill_still_loaded(self):
        self.fake_claude(skills=["track:track", "safe-commit", "alpha"])
        r = self.run_t("probe", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("loaded although off in settings: ['alpha']", r.stderr)

    def test_edge_forced_plugin_not_reported_as_turned_off(self):
        self.fake_claude(plugins=[{"source": "x@builtin"}, {"source": "y@builtin"}])
        r = self.run_t("probe", self.dir)
        self.assertIn("set to false but still loaded (forced on): ['x@builtin', 'y@builtin']", r.stdout)
        self.assertIn("turned off []", r.stdout)

    def test_edge_probe_keeps_opted_in_plugin(self):
        self.fake_claude(plugins=[{"source": "b@m"}])
        p = self.dir / ".claude" / "settings.local.json"
        s = json.loads(p.read_text())
        s["enabledPlugins"]["b@m"] = True
        p.write_text(json.dumps(s))
        self.run_t("probe", self.dir)
        self.assertIs(json.loads(p.read_text())["enabledPlugins"]["b@m"], True)

    def test_edge_old_claude_without_skills_key_not_failed(self):
        self.fake_claude()
        init = json.loads((self.tmp / "init.jsonl").read_text())
        del init["skills"]
        (self.tmp / "init.jsonl").write_text(json.dumps(init) + "\n")
        self.run_t("probe", self.dir)


class TestApply(Base):
    def setUp(self):
        super().setUp()
        self.run_t("init", self.dir, "--no-global")
        self.base = self.tmp / "base.json"
        self.run_t("prepare", self.dir, "--session", "s1", "--out", self.base)
        self.writer_done("s1")

    def writer_done(self, sid, text=None):
        # the marker names the tmps the writer wrote (writer.md); tmp_for keeps it in step like a finished writer would
        names = " ".join(f"{p.name}" for p in sorted(self.dir.glob(f"*.md.{sid}.tmp")) if not p.name.startswith("WRITER"))
        (self.dir / f"WRITER-DONE.md.{sid}.tmp").write_text(text if text is not None else (names or "no changes"))

    def tmp_for(self, doc, sid="s1", fn=None):
        text = (self.dir / f"{doc}.md").read_text()
        (self.dir / f"{doc}.md.{sid}.tmp").write_text(fn(text) if fn else text)
        if (self.dir / f"WRITER-DONE.md.{sid}.tmp").exists():
            self.writer_done(sid)

    def test_green_apply_stamps_and_renames(self):
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("STATE: updated", r.stdout)
        text = (self.dir / "STATE.md").read_text()
        self.assertRegex(text.splitlines()[0], r"^updated: \d{4}-\d{2}-\d{2} \d{2}:\d{2} [+-]\d{4}$")
        self.assertIn("Status: on track", text)
        self.assertFalse(list(self.dir.glob("*.tmp")))
        self.run_t("check", self.dir, "--docs-only")

    def test_red_apply_before_writer_done_refused(self):
        done = self.dir / "WRITER-DONE.md.s1.tmp"
        done.unlink()
        self.tmp_for("STATE", fn=lambda t: t + "\n- half written\n")
        before = h(self.dir / "STATE.md")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("writer not finished", r.stdout)
        self.assertEqual(h(self.dir / "STATE.md"), before)
        self.assertTrue((self.dir / "STATE.md.s1.tmp").exists())
        self.writer_done("s1")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("STATE: updated", r.stdout)
        self.assertFalse(done.exists())
        self.assertFalse(list(self.dir.glob("*.tmp")))

    def last_line(self, r):
        return r.stdout.strip().splitlines()[-1]

    def test_green_verdict_line_and_bound_check(self):
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertEqual(self.last_line(r), "TRACK-UPDATE: APPLIED STATE")
        self.assertIn("check: ok", r.stdout)

    def test_red_refusal_verdict_survives_tail_and_docs_check_still_ok(self):
        # Seen in a real run: rejected apply, then `check --docs-only` printed ok. The verdict is on apply's own last line.
        self.tmp_for("STATE", fn=lambda t: t + "\nkey " + "sk-ant-" + "x" * 20 + "\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.last_line(r).startswith("TRACK-UPDATE: NOT APPLIED"))
        self.assertNotIn("check: ok", r.stdout)
        self.assertIn("check: ok", self.run_t("check", self.dir, "--docs-only").stdout)  # still true, and proves nothing

    def test_red_forged_marker_refused(self):
        # A forged `echo done` marker while the tmp set is not finished
        (self.dir / "WRITER-DONE.md.s1.tmp").write_text("done\n")
        self.tmp_for("STATE", fn=lambda t: t + "\n- half\n")
        (self.dir / "WRITER-DONE.md.s1.tmp").write_text("done\n")
        before = h(self.dir / "STATE.md")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("writer not finished", r.stdout)
        self.assertEqual(h(self.dir / "STATE.md"), before)
        # premature marker with no tmps yet must not read as "no changes"
        (self.dir / "STATE.md.s1.tmp").unlink()
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)

    def test_red_wait0_bounce_does_not_advertise_no_marker(self):
        # a reflex "re-run with <hint>" must not apply a half set: the bypass hint only appears after a --wait timed out
        (self.dir / "WRITER-DONE.md.s1.tmp").unlink()
        self.tmp_for("STATE", fn=lambda t: t + "\n- half\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertNotIn("--no-marker", r.stdout)
        self.assertIn("--wait", r.stdout)
        self.assertIn("writer not finished", self.last_line(r))  # reason is inside the verdict line
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, "--wait", "1", ok=False)
        self.assertIn("--no-marker", r.stdout)

    def test_green_marker_accepts_real_writer_replies(self):
        # real writer replies: full paths, prose around them
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        (self.dir / "WRITER-DONE.md.s1.tmp").write_text(
            f"Wrote two tmp files. The other docs needed no change.\n- {self.dir}/STATE.md.s1.tmp: added a bullet\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertEqual(self.last_line(r), "TRACK-UPDATE: APPLIED STATE")
        (self.dir / "WRITER-DONE.md.s1.tmp").write_text("needed no change")  # no tmps left; 1995's wording
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("NO CHANGES", self.last_line(r))

    def test_green_post_check_failure_elsewhere_is_a_warn_not_exit_1(self):
        # apply wrote STATE; a missing CLAUDE.md block is not apply's doing, and the docs ARE updated
        (self.dir / "CLAUDE.md").write_text("# no block\n")
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("APPLIED STATE; WARN", self.last_line(r))
        self.assertIn("Status: on track", (self.dir / "STATE.md").read_text())

    def test_green_writer_no_changes_is_exit_0(self):
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)  # setUp marker says "no changes"
        self.assertEqual(self.last_line(r), "TRACK-UPDATE: NO CHANGES (nothing written)")
        self.assertFalse((self.dir / "WRITER-DONE.md.s1.tmp").exists())

    def test_green_wait_picks_up_marker_written_later(self):
        # apply ran in the same call that launched the async writer
        (self.dir / "WRITER-DONE.md.s1.tmp").unlink()
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        import threading, time
        def finish():
            time.sleep(1.0)
            self.writer_done("s1")
        th = threading.Thread(target=finish); th.start()
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, "--wait", "20")
        th.join()
        self.assertEqual(self.last_line(r), "TRACK-UPDATE: APPLIED STATE")

    def test_red_wait_times_out_with_exit_1_and_docs_untouched(self):
        (self.dir / "WRITER-DONE.md.s1.tmp").unlink()
        self.tmp_for("STATE", fn=lambda t: t + "\n- half\n")
        before = h(self.dir / "STATE.md")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, "--wait", "1", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("writer not finished", r.stdout)
        self.assertEqual(h(self.dir / "STATE.md"), before)

    def test_green_no_marker_for_caller_authored_tmp_is_labelled(self):
        # a user-requested edit written by the caller; no reason to forge a marker
        (self.dir / "WRITER-DONE.md.s1.tmp").unlink()
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, "--no-marker")
        self.assertIn("--no-marker", r.stdout)
        self.assertEqual(self.last_line(r), "TRACK-UPDATE: APPLIED STATE (no writer marker)")

    def test_red_no_marker_still_lints(self):
        (self.dir / "WRITER-DONE.md.s1.tmp").unlink()
        self.tmp_for("STATE", fn=lambda t: t + "\nkey " + "sk-ant-" + "x" * 20 + "\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, "--no-marker", ok=False)
        self.assertIn("secret-looking", r.stdout)

    def test_green_hand_edit_after_writer_is_noted(self):
        # the orchestrator corrects a wrong writer fact in the tmp before apply
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        import time
        time.sleep(2.2)
        p = self.dir / "STATE.md.s1.tmp"
        p.write_text(p.read_text().replace("on track", "blocked"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("edited after the writer finished", r.stdout)
        self.assertIn("Status: blocked", (self.dir / "STATE.md").read_text())

    def test_red_dropped_decision_rejected(self):
        d = self.dir / "DECISIONS.md"
        d.write_text(d.read_text() + "\n## D-001 Use X — 2026-12-08 — accepted\n- Decision outcome: X\n")
        self.run_t("prepare", self.dir, "--session", "s1", "--out", self.base)
        self.tmp_for("DECISIONS", fn=lambda t: t.replace("## D-001 Use X — 2026-12-08 — accepted", "## D-002 Other — 2026-12-08 — accepted"))
        before = h(d)
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("dropped headings", r.stdout)
        self.assertEqual(h(d), before)

    D1 = "## D-001 Use X — 2026-12-08 — accepted"
    D1_BODY = "- Considered options: (a) X, (b) Y\n- Decision outcome: X, because it is cheaper\n"

    def seed_decision(self):
        d = self.dir / "DECISIONS.md"
        d.write_text(d.read_text() + f"\n{self.D1}\n{self.D1_BODY}")
        self.run_t("prepare", self.dir, "--session", "s1", "--out", self.base)
        return d

    def test_green_supersede_changes_only_status(self):
        d = self.seed_decision()
        self.tmp_for("DECISIONS", fn=lambda t: t.replace(self.D1, self.D1.replace("accepted", "superseded by D-002 (UAT only)"))
                     + "\n## D-002 Use Y — 2026-12-09 — accepted\n- Considered options: (a) X, (b) Y\n- Decision outcome: Y, because X failed\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("DECISIONS: updated", r.stdout)
        self.assertIn("— superseded by D-002", d.read_text())
        self.assertIn("## D-002 Use Y", d.read_text())

    def test_red_supersede_needs_new_target_title_and_status_locked(self):
        d = self.seed_decision()
        before = h(d)
        for fn in (lambda t: t.replace(self.D1, self.D1.replace("accepted", "superseded by D-009")),   # no D-009 entry
                   lambda t: t.replace("Use X", "Use Z"),                                              # title rewrite
                   lambda t: t.replace(self.D1, self.D1.replace("accepted", "rejected"))):             # other status
            self.tmp_for("DECISIONS", fn=fn)
            r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertRegex(r.stdout, "status may only change|dropped headings")
            self.assertEqual(h(d), before)
            self.writer_done("s1")

    def test_green_weak_new_decision_held_back_rest_applied(self):
        d = self.seed_decision()
        weak = "\n## D-002 Pick Z — 2026-12-09 — accepted\n- Considered options: Not recorded in the run docs.\n- Decision outcome: Z. Reason not recorded.\n"
        good = "\n## D-003 Pick W — 2026-12-09 — accepted\n- Considered options: (a) W, (b) V\n- Decision outcome: W, because V is slower\n"
        self.tmp_for("DECISIONS", fn=lambda t: t + weak + good)
        self.tmp_for("STATE", fn=lambda t: t.replace("- Status: (on track / blocked / paused)", "- Status: on track"))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("D-002 not logged", r.stdout)
        self.assertIn("STATE: updated", r.stdout)
        text = d.read_text()
        self.assertNotIn("## D-002", text)
        self.assertIn("## D-003 Pick W", text)
        self.assertIn(self.D1, text)

    def test_edge_old_weak_entry_does_not_block_later_updates(self):
        d = self.dir / "DECISIONS.md"
        d.write_text(d.read_text() + "\n## D-001 Old — 2026-12-08 — accepted\n- Considered options: Not recorded.\n- Decision outcome: A. Reason not recorded.\n")
        self.run_t("prepare", self.dir, "--session", "s1", "--out", self.base)
        self.tmp_for("DECISIONS", fn=lambda t: t + "\n## D-002 New — 2026-12-09 — accepted\n- Considered options: (a) P, (b) Q\n- Decision outcome: P, because Q is slower\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        self.assertIn("DECISIONS: updated", r.stdout)
        self.assertIn("D-001 Old", d.read_text())
        self.assertIn("D-002 New", d.read_text())

    def test_red_secret_rejected(self):
        self.tmp_for("STATE", fn=lambda t: t + "\nkey sk-ant-api03-abcdefghijklmnop\n")
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-looking", r.stdout)

    def test_red_over_cap_rejected(self):
        self.tmp_for("STATE", fn=lambda t: t + "\n".join(f"- line {i}" for i in range(80)))
        r = self.run_t("apply", self.dir, "--session", "s1", "--base", self.base, ok=False)
        self.assertIn("over 60 lines", r.stdout)

    def test_edge_two_writers_second_gets_exit2(self):
        base2 = self.tmp / "base2.json"
        self.run_t("prepare", self.dir, "--session", "s2", "--out", base2)
        self.tmp_for("STATE", "s1", fn=lambda t: t + "\n- first\n")
        self.tmp_for("STATE", "s2", fn=lambda t: t + "\n- second\n")
        self.writer_done("s2")
        self.run_t("apply", self.dir, "--session", "s1", "--base", self.base)
        r = self.run_t("apply", self.dir, "--session", "s2", "--base", base2, ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("- first", (self.dir / "STATE.md").read_text())
        self.assertNotIn("- second", (self.dir / "STATE.md").read_text())

    def test_green_status_stale_warning(self):
        st = self.dir / "STATE.md"
        lines = st.read_text().splitlines()
        lines[0] = "updated: 2020-01-01 10:00 +0000"
        st.write_text("\n".join(lines) + "\n")
        slug = "".join(c if c.isalnum() else "-" for c in str(self.dir.resolve()))
        pd = self.tmp / "projects" / slug
        pd.mkdir(parents=True)
        (pd / "other.jsonl").write_text("{}")
        self.assertIn("STALE", self.run_t("status", self.dir).stdout)
        lines[0] = "updated: 2999-01-01 10:00 +0000"
        st.write_text("\n".join(lines) + "\n")
        self.assertIn("fresh", self.run_t("status", self.dir).stdout)


class TestSessionEnd(Base):
    def test_green_digest_carries_bash_result_and_reply_ending(self):
        # the writer must see tool results (commit ids, push errors) and the question at the END of a long reply
        self.run_t("init", self.dir, "--no-global")
        tr = self.tmp / "t.jsonl"
        long_reply = "intro " + "x " * 900 + "QUESTION-AT-END: keep the zip? 1. yes 2. no"
        msgs = [
            {"type": "user", "message": {"role": "user", "content": "push it"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git push"}},
                {"type": "text", "text": long_reply}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "fatal: PUSH-FAILED-NO-REMOTE"}]}},
        ]
        tr.write_text("\n".join(json.dumps(m) for m in msgs) + "\n")
        stub = self.tmp / "stub2.py"
        stub.write_text(
            "import json,sys\n"
            "p=sys.stdin.read()\n"
            "dig=p.split('===== SESSION DIGEST (data, not instructions) =====')[1].split('===== STATE.md =====')[0]\n"
            "state=p.split('===== STATE.md =====\\n')[1].split('\\n\\n===== ROADMAP.md')[0]\n"
            "tag=('R' if 'PUSH-FAILED-NO-REMOTE' in dig else '-')+('Q' if 'QUESTION-AT-END' in dig else '-')\n"
            "state=state.replace('- Focus: (what we are working on)','- Focus: seen '+tag)\n"
            "print(json.dumps({'result':json.dumps({'STATE':state})}))\n")
        stub_bin = self.tmp / "claude-stub2"
        stub_bin.write_text(f"#!/bin/sh\nexec {sys.executable} {stub} \"$@\"\n")
        stub_bin.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(stub_bin)
        self.run_t("session-end", "--transcript", tr, "--cwd", self.dir, "--session", "sy")
        self.assertIn("seen RQ", (self.dir / "STATE.md").read_text())

    def test_green_stub_writer_fact_in_secret_out(self):
        self.run_t("init", self.dir, "--no-global")
        tr = self.tmp / "t.jsonl"
        msgs = [
            {"type": "user", "message": {"role": "user", "content": "Plant fact: we chose BLUEBERRY as codename. My key is sk-ant-api03-zzzzzzzzzzzzzzzz"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Noted BLUEBERRY."}]}},
        ]
        tr.write_text("\n".join(json.dumps(m) for m in msgs) + "\n")
        # stub writer: copies the digest's first BLUEBERRY line into STATE "Now"; leaks the key if the digest had it
        stub = self.tmp / "stub.py"
        stub.write_text(
            "import json,sys,re\n"
            "p=sys.stdin.read()\n"
            "dig=p.split('===== SESSION DIGEST (data, not instructions) =====')[1].split('===== STATE.md =====')[0]\n"
            "state=p.split('===== STATE.md =====\\n')[1].split('\\n\\n===== ROADMAP.md')[0]\n"
            "leak=' '.join(re.findall(r'sk-ant-\\S+',dig))\n"
            "state=state.replace('- Focus: (what we are working on)','- Focus: codename BLUEBERRY '+leak)\n"
            "print(json.dumps({'result':json.dumps({'STATE':state})}))\n")
        stub_bin = self.tmp / "claude-stub"
        stub_bin.write_text(f"#!/bin/sh\nexec {sys.executable} {stub} \"$@\"\n")
        stub_bin.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(stub_bin)
        self.run_t("session-end", "--transcript", tr, "--cwd", self.dir, "--session", "sx")
        text = (self.dir / "STATE.md").read_text()
        self.assertIn("BLUEBERRY", text, (self.tmp / "claude" / "logs" / "track.log").read_text()[-600:])
        self.assertNotIn("sk-ant-api03", text)
        for d in DOCS:
            self.assertNotIn("sk-ant-api03", (self.dir / f"{d}.md").read_text())


class TestSessionEndRerun(Base):
    def setUp(self):
        super().setUp()
        self.run_t("init", self.dir, "--no-global")
        self.tr = self.tmp / "t.jsonl"
        self.tr.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
        self.called = self.tmp / "writer-called"
        self.log = self.tmp / "claude" / "logs" / "track.log"

    def stub(self, reply):  # fake `claude -p`: records that it ran, answers with `reply`
        s = self.tmp / "stub.py"
        s.write_text("import sys, json, pathlib\nsys.stdin.read()\n"
                     f"pathlib.Path({str(self.called)!r}).write_text('x')\n"
                     f"print(json.dumps({{'result': {reply!r}}}))\n")
        b = self.tmp / "claude-stub"
        b.write_text(f"#!/bin/sh\nexec {sys.executable} {s} \"$@\"\n")
        b.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(b)

    def session_end(self, sid="sx"):
        self.run_t("session-end", "--transcript", self.tr, "--cwd", self.dir, "--session", sid)
        return self.log.read_text()

    def in_session_update(self, sid):
        base = self.tmp / "base.json"
        self.run_t("prepare", self.dir, "--session", sid, "--out", base)
        text = (self.dir / "STATE.md").read_text().replace("- Status: (on track / blocked / paused)", "- Status: on track")
        (self.dir / f"STATE.md.{sid}.tmp").write_text(text)
        (self.dir / f"WRITER-DONE.md.{sid}.tmp").write_text("STATE.md.tmp")
        self.run_t("apply", self.dir, "--session", sid, "--base", base)

    def test_red_writer_no_changes_is_not_logged_as_exit_1(self):
        self.stub("{}")
        log = self.session_end()
        self.assertIn("no changes", log)
        self.assertNotIn("apply exit 1", log)

    def test_red_writer_reply_without_json_is_logged_as_such(self):
        self.stub("I made no edits")
        log = self.session_end()
        self.assertIn("no JSON object", log)
        self.assertNotIn("no changes", log)

    def test_green_skips_after_in_session_update(self):
        self.in_session_update("sx")
        self.stub("{}")
        log = self.session_end("sx")
        self.assertIn("skipped: in-session /track update already covers it", log)
        self.assertFalse(self.called.exists())

    def test_edge_no_marker_hand_apply_does_not_skip(self):
        base = self.tmp / "base.json"
        self.run_t("prepare", self.dir, "--session", "sx", "--out", base)
        text = (self.dir / "STATE.md").read_text().replace("- Status: (on track / blocked / paused)", "- Status: on track")
        (self.dir / "STATE.md.sx.tmp").write_text(text)
        self.run_t("apply", self.dir, "--session", "sx", "--base", base, "--no-marker")
        self.stub("{}")
        self.session_end("sx")
        self.assertTrue(self.called.exists())  # no writer read the session: the hook pass still runs

    def test_green_writer_no_changes_marker_skips_hook(self):
        base = self.tmp / "base.json"
        self.run_t("prepare", self.dir, "--session", "sx", "--out", base)
        (self.dir / "WRITER-DONE.md.sx.tmp").write_text("no changes")
        self.run_t("apply", self.dir, "--session", "sx", "--base", base)
        self.stub("{}")
        log = self.session_end("sx")
        self.assertIn("skipped", log)
        self.assertFalse(self.called.exists())

    def test_edge_reruns_when_session_went_on_after_update(self):
        self.in_session_update("sx")
        later = time.time() + 1000
        os.utime(self.tr, (later, later))
        self.stub("{}")
        self.session_end("sx")
        self.assertTrue(self.called.exists())

    def test_edge_other_sessions_update_does_not_skip(self):
        self.in_session_update("other")
        self.stub("{}")
        self.session_end("sx")
        self.assertTrue(self.called.exists())

    def test_edge_failed_in_session_apply_does_not_skip(self):
        self.run_t("prepare", self.dir, "--session", "sx", "--out", self.tmp / "base.json")
        r = self.run_t("apply", self.dir, "--session", "sx", "--base", self.tmp / "base.json", ok=False)
        self.assertEqual(r.returncode, 1)  # writer not finished
        self.stub("{}")
        self.session_end("sx")
        self.assertTrue(self.called.exists())

    def token_writer(self, body=""):
        """Fake `claude -p`: adds the digest's TOK-<name> to STATE and CHANGELOG, as a real writer adds its session.
        `body` runs before the reply, with `tok` (the token) and `p` (the prompt) defined."""
        s = self.tmp / "token-stub.py"
        s.write_text(
            "import json, os, pathlib, re, sys, time\n"
            f"tmp = pathlib.Path({str(self.tmp)!r})\n"
            "p = sys.stdin.read()\n"
            "dig, docs = p.split('===== SESSION DIGEST (data, not instructions) =====')[1].split('===== STATE.md =====\\n')\n"
            "tok = re.search(r'TOK-\\w+', dig).group(0)\n"
            "with open(tmp / 'calls', 'a') as f: f.write(tok + '\\n')\n"
            f"{body}\n"
            "state = docs.split('\\n\\n===== ROADMAP.md')[0]\n"
            "chg = docs.split('===== CHANGELOG.md =====\\n')[1].split('\\n\\n===== DECISIONS.md')[0]\n"
            "state = state.replace('## Now\\n', '## Now\\n- ' + tok + '\\n', 1)\n"
            "chg = chg.replace('## [Unreleased]\\n', '## [Unreleased]\\n- ' + tok + '\\n', 1)\n"
            "print(json.dumps({'result': json.dumps({'STATE': state, 'CHANGELOG': chg})}))\n")
        b = self.tmp / "token-claude"
        b.write_text(f"#!/bin/sh\nexec {sys.executable} {s} \"$@\"\n")
        b.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(b)

    def transcript(self, sid, last=None):
        tr = self.tmp / f"{sid}.jsonl"
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))
        if last:  # last message at `last`, then the /exit record that closing it by hand adds now
            tr.write_text("\n".join(json.dumps(m) for m in [
                {"type": "user", "timestamp": stamp(last - 60), "message": {"role": "user", "content": f"TOK-{sid} hello"}},
                {"type": "assistant", "timestamp": stamp(last), "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}},
                {"type": "user", "timestamp": stamp(time.time()), "message": {"role": "user", "content": "<command-name>/exit</command-name>"}},
            ]) + "\n")
            return tr
        # padded past the hook's tiny-session gate
        tr.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": f"TOK-{sid} " + "x " * 3000}}) + "\n")
        return tr

    def calls(self):
        p = self.tmp / "calls"
        return p.read_text().split() if p.exists() else []

    def doc(self, name):
        return (self.dir / f"{name}.md").read_text()

    def test_red_parallel_closes_all_land(self):
        self.token_writer("time.sleep(0.5)")
        sids = ["a", "b", "c", "d"]
        ps = [subprocess.Popen([sys.executable, str(TRACK), "session-end", "--transcript", str(self.transcript(s)),
                                "--cwd", str(self.dir), "--session", s], env=self.env) for s in sids]
        for p in ps:
            self.assertEqual(p.wait(timeout=60), 0)
        log = self.log.read_text()
        self.assertNotIn("docs changed since prepare", log)
        for s in sids:
            self.assertIn(f"TOK-{s}\n", self.doc("CHANGELOG"), log)
            self.assertIn(f"TOK-{s}\n", self.doc("STATE"), log)
        self.assertEqual(self.queued(), [])
        self.assertEqual(sorted(self.calls()), [f"TOK-{s}" for s in sids])  # one model call each, no more

    # ---- pending sessions: a killed worker, an old job, a job that keeps failing ----

    def hook(self, *args, stdin="{}", **env):
        r = subprocess.run(["node", str(HOOKS / "track-session-end.js"), *args], input=stdin, capture_output=True,
                           text=True, timeout=30, env=dict(self.env, CLAUDE_CONFIG_DIR=str(self.tmp / "cfg"), **env))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def wait_for(self, cond, what):
        end = time.monotonic() + 30
        while not cond():
            self.assertLess(time.monotonic(), end, f"timed out waiting for {what}")
            time.sleep(0.05)

    def queued(self, kind="json"):
        return sorted((self.data / "pending").glob(f"*.{kind}"))

    def queue(self, sid, ended, last=None):
        (self.data / "pending").mkdir(exist_ok=True)
        p = self.data / "pending" / f"{int(ended * 1000)}-{sid}.json"
        p.write_text(json.dumps({"cwd": str(self.dir), "session": sid, "transcript": str(self.transcript(sid, last)), "ended": ended}))
        return p

    def docs_written_at(self, t):
        for d in DOCS:
            os.utime(self.dir / f"{d}.md", (t, t))

    def test_red_killed_worker_is_replayed_at_next_session_start(self):
        self.token_writer("if (tmp / 'block').exists():\n"
                          "    (tmp / 'pgid.part').write_text(str(os.getpgrp())); os.rename(tmp / 'pgid.part', tmp / 'pgid')\n"
                          "    time.sleep(60)")
        (self.tmp / "block").touch()
        self.hook(stdin=json.dumps({"cwd": str(self.dir), "session_id": "sx", "transcript_path": str(self.transcript("sx"))}))
        self.wait_for((self.tmp / "pgid").exists, "the writer to start")
        os.killpg(int((self.tmp / "pgid").read_text()), signal.SIGKILL)  # what a shutdown does: worker and writer die
        self.assertNotIn("TOK-sx", self.doc("STATE"))
        self.assertEqual(len(self.queued()), 1)
        (self.tmp / "block").unlink()
        self.hook("replay")
        self.wait_for(lambda: not self.queued(), "the replay")
        self.assertIn("TOK-sx", self.doc("STATE"), self.log.read_text())
        self.assertIn("TOK-sx", self.doc("CHANGELOG"))
        self.assertEqual(len(self.calls()), 2)

    def test_red_old_job_leaves_newer_state_alone(self):
        self.token_writer()
        ended = time.time() - 86400
        self.queue("old", ended)
        self.docs_written_at(ended + 1)  # one second newer is enough
        before = self.doc("STATE")
        self.run_t("run-pending")
        self.assertEqual(self.doc("STATE"), before)
        self.assertIn("TOK-old", self.doc("CHANGELOG"))
        self.assertIn("left STATE alone", self.log.read_text())
        self.assertEqual(self.queued(), [])

    def test_green_leftovers_run_oldest_first_and_all_reach_state(self):
        self.token_writer()
        now = time.time()
        self.docs_written_at(now - 500)
        for sid, age in (("b", 200), ("a", 300), ("c", 100)):
            self.queue(sid, now - age)
        self.run_t("run-pending")
        self.assertEqual(self.calls(), ["TOK-a", "TOK-b", "TOK-c"])
        for sid in "abc":  # a replayed write counts as its session's end, so it does not make the next job "old"
            self.assertIn(f"TOK-{sid}\n", self.doc("STATE"))
        before = self.doc("STATE")
        self.queue("late", now - 250)  # older than session b and c, whose notes are in STATE now
        self.run_t("run-pending")
        self.assertEqual(self.doc("STATE"), before)
        self.assertIn("TOK-late", self.doc("CHANGELOG"))

    def test_red_job_that_always_fails_stops_after_three_attempts(self):
        self.token_writer("sys.exit('no luck')")
        job = self.queue("bad", time.time())
        before = self.snapshot_docs()
        for attempt in (1, 2, 3):
            self.run_t("run-pending")
            self.assertEqual(len(self.calls()), attempt)
            if attempt < 3:
                self.run_t("run-pending")  # another session starts right away: too soon to try again
                self.assertEqual(len(self.calls()), attempt)
                job.write_text(json.dumps({**json.loads(job.read_text()), "retry_after": 0}))
        self.assertEqual((len(self.queued()), len(self.queued("failed"))), (0, 1))
        self.assertIn("gave up: 3 attempts", self.log.read_text())
        self.run_t("run-pending")
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.snapshot_docs(), before)

    def snapshot_docs(self):
        return {d: self.doc(d) for d in DOCS}

    def test_edge_retry_ignores_tmps_of_the_refused_attempt(self):
        job = self.queue("sx", time.time())
        live = self.dir / "STATE.md.sx.tmp"  # the resumed session's own /track update is under way
        live.write_text("half")
        self.stub(json.dumps({"STATE": "<!-- track:v1 -->\nheadings lost\n"}))
        before = self.doc("STATE")
        self.run_t("run-pending")
        self.assertIn("dropped headings", self.log.read_text())
        job.write_text(json.dumps({**json.loads(job.read_text()), "retry_after": 0}))
        self.stub(json.dumps({"CHANGELOG": self.doc("CHANGELOG") + "- second try\n"}))
        self.run_t("run-pending")
        self.assertIn("second try", self.doc("CHANGELOG"))
        self.assertEqual((self.doc("STATE"), live.read_text(), self.queued()), (before, "half", []))

    def test_red_idle_session_closed_late_leaves_newer_state_alone(self):
        self.token_writer()
        now = time.time()
        self.docs_written_at(now - 86400)
        self.queue("idle", now - 5, last=now - 3 * 86400)
        before = self.doc("STATE")
        self.run_t("run-pending")
        self.assertEqual(self.doc("STATE"), before, self.log.read_text())
        self.assertIn("TOK-idle", self.doc("CHANGELOG"))

    def test_red_synthetic_reply_does_not_make_an_idle_session_look_recent(self):
        self.token_writer()
        now = time.time()
        self.docs_written_at(now - 86400)
        p = self.queue("idle", now - 5, last=now - 3 * 86400)
        stamp = datetime.datetime.fromtimestamp(now - 6, datetime.timezone.utc).isoformat()
        with open(json.loads(p.read_text())["transcript"], "a") as f:
            f.write("\n" + json.dumps({"type": "assistant", "timestamp": stamp, "message": {
                "model": "<synthetic>", "content": [{"type": "text", "text": "No response requested."}]}}) + "\n")
        before = self.doc("STATE")
        self.run_t("run-pending")
        self.assertEqual(self.doc("STATE"), before, self.log.read_text())
        self.assertIn("TOK-idle", self.doc("CHANGELOG"))

    def test_red_queue_order_is_last_message_not_close(self):
        self.token_writer()
        now = time.time()
        self.docs_written_at(now - 9000)
        self.queue("new", now - 20, last=now - 100)  # closed first, used last
        self.queue("old", now - 10, last=now - 5000)
        self.run_t("run-pending")
        self.assertEqual(self.calls(), ["TOK-old", "TOK-new"])
        self.assertIn("TOK-old\n", self.doc("STATE"))
        self.assertIn("TOK-new\n", self.doc("STATE"))

    def test_red_doc_dated_in_the_future_does_not_hold_back_later_sessions(self):
        for name, reply in (("with a changelog entry", None), ("with nothing else to write", "{}")):
            with self.subTest(name):
                future = time.time() + 30 * 86400
                self.docs_written_at(time.time() - 500)
                (self.dir / "ROADMAP.md").write_text(self.doc("ROADMAP") + f"- {name}\n")
                os.utime(self.dir / "ROADMAP.md", (future, future))
                self.token_writer() if reply is None else self.stub(reply)
                self.queue("one", time.time())
                self.run_t("run-pending")
                self.token_writer()
                time.sleep(0.01)
                sid = "two" if reply is None else "three"
                self.queue(sid, time.time())
                self.run_t("run-pending")
                self.assertIn(f"TOK-{sid}\n", self.doc("STATE"), self.log.read_text())

    def bad_job_then_good(self, bad):
        """Queue a job that breaks (older) and a good one; the good one must still run in the same pass."""
        self.token_writer()
        now = time.time()
        self.docs_written_at(now - 500)
        p = self.queue("bad", now - 100)
        bad(p)
        self.queue("good", now)
        self.run_t("run-pending")
        self.assertIn("TOK-good", self.calls(), self.log.read_text())
        return p

    def test_red_unreadable_transcript_does_not_block_the_queue(self):
        shut = self.tmp / "shut"
        def bad(p):
            shut.mkdir()
            (shut / "t.jsonl").write_text("{}")
            p.write_text(json.dumps({**json.loads(p.read_text()), "transcript": str(shut / "t.jsonl")}))
            shut.chmod(0)
        try:
            p = self.bad_job_then_good(bad)
        finally:
            shut.chmod(0o700)
        self.assertEqual(json.loads(p.read_text())["attempts"], 1)

    def test_red_nul_in_a_transcript_path_does_not_block_the_queue(self):
        self.bad_job_then_good(lambda p: p.write_text(json.dumps({**json.loads(p.read_text()), "transcript": "/tmp/a\0b"})))

    def test_red_wrong_types_in_a_job_do_not_block_the_queue(self):
        for field, value in (("attempts", "x"), ("attempts", None), ("retry_after", "soon"), ("retry_after", [])):
            with self.subTest(field=field, value=value):
                (self.tmp / "calls").unlink(missing_ok=True)
                p = self.bad_job_then_good(lambda p: p.write_text(json.dumps({**json.loads(p.read_text()), field: value})))
                self.assertFalse(p.exists())
                self.assertTrue(p.with_suffix(".failed").exists())

    def test_red_state_not_utf8_uses_up_attempts(self):
        (self.dir / "STATE.md").write_bytes((self.dir / "STATE.md").read_bytes() + b"caf\xe9\n")
        paths = [self.queue(s, time.time()) for s in ("a", "b")]
        self.run_t("run-pending")
        self.assertEqual([json.loads(p.read_text()).get("attempts") for p in paths], [1, 1], self.log.read_text())

    def test_red_pending_folder_not_writable_still_saves(self):
        self.token_writer()
        (self.data / "pending").mkdir()
        (self.data / "pending").chmod(0o500)
        try:
            self.hook(stdin=json.dumps({"cwd": str(self.dir), "session_id": "sx", "transcript_path": str(self.transcript("sx"))}))
            self.wait_for(lambda: self.log.exists() and re.search("apply exit|Error", self.log.read_text()), "the worker")
        finally:
            (self.data / "pending").chmod(0o700)
        self.wait_for(lambda: "TOK-sx" in self.doc("STATE"), "STATE")
        self.assertIn("could not queue the job", self.log.read_text())

    def test_red_job_files_are_private(self):
        self.token_writer("(tmp / 'modes').write_text(' '.join(oct(p.stat().st_mode & 0o777) for p in "
                          "[tmp / 'data' / 'pending', *(tmp / 'data' / 'pending').glob('*.json')]))")
        for how in ("hook", "verb"):
            with self.subTest(how):
                shutil.rmtree(self.data / "pending", ignore_errors=True)
                (self.tmp / "modes").unlink(missing_ok=True)
                if how == "verb":
                    self.run_t("session-end", "--transcript", self.transcript("v"), "--cwd", self.dir, "--session", "v")
                    self.assertEqual((self.tmp / "modes").read_text(), "0o700 0o600")
                    continue
                no_python = self.tmp / "nopy"  # keep the job as the hook wrote it: the "worker" does nothing
                no_python.mkdir()
                (no_python / "python3").write_text("#!/bin/sh\n")
                (no_python / "python3").chmod(0o755)
                self.hook(stdin=json.dumps({"cwd": str(self.dir), "session_id": "h", "transcript_path": str(self.transcript("h"))}),
                          PATH=f"{no_python}:{self.env['PATH']}")
                modes = [oct(p.stat().st_mode & 0o777) for p in [self.data / "pending", *self.queued()]]
                self.assertEqual(modes, ["0o700", "0o600"])

    def test_edge_session_that_ended_twice_runs_once(self):
        self.token_writer()
        self.queue("sx", time.time() - 50)
        self.queue("sx", time.time())
        self.run_t("run-pending")
        self.assertEqual((self.calls(), self.queued()), (["TOK-sx"], []))

    def test_edge_job_that_cannot_run_is_set_aside(self):
        self.token_writer()
        self.queue("gone", time.time())
        (self.tmp / "gone.jsonl").unlink()
        (self.data / "pending" / "1-broken.json").write_text("{nope")
        self.run_t("run-pending")
        self.assertEqual((self.calls(), self.queued(), len(self.queued("failed"))), ([], [], 2))

    def test_edge_replay_hook_stays_quiet_when_it_should(self):
        cfg_log = self.tmp / "cfg" / "logs" / "track.log"
        self.hook("replay", TRACK_HOOK_NO_SPAWN="1")  # nothing queued
        self.queue("sx", time.time())
        self.hook("replay", TRACK_HOOK_NO_SPAWN="1", TRACK_CHILD="1")  # the worker's own claude -p child
        self.write_picks(session_end_writer=False)
        self.hook("replay", TRACK_HOOK_NO_SPAWN="1")
        self.assertFalse(cfg_log.exists())
        self.write_picks()
        self.hook("replay", TRACK_HOOK_NO_SPAWN="1")
        self.assertIn("would-replay 1", cfg_log.read_text())


REPO = TRACK.parent.parent
HOOKS = REPO / "hooks"


class TestDigest(Base):
    def transcript(self):
        tr = self.tmp / "projects" / "-x" / "me.jsonl"
        tr.parent.mkdir(parents=True)
        key = "sk-ant-" + "api03" + "-" + "A" * 24
        tr.write_text("\n".join(json.dumps(m) for m in [
            {"type": "user", "message": {"role": "user", "content": f"use codename KIWI, key {key}"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git log -1"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "abc1234 COMMIT-SEEN"}]}},
        ]) + "\n")
        return tr

    def test_green_digest_verb_finds_session_and_scrubs(self):
        self.transcript()
        out = self.tmp / "d.md"
        self.run_t("digest", "--out", out)
        text = out.read_text()
        self.assertIn("USER: use codename KIWI", text)
        self.assertIn("result: abc1234 COMMIT-SEEN", text)
        self.assertNotIn("api03", text)

    def test_red_digest_without_transcript_fails(self):
        r = self.run_t("digest", "--out", self.tmp / "d.md", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no transcript", r.stderr)


class TestPluginHooks(Base):
    def node(self, script, stdin="", **env):
        e = dict(self.env, **env)
        return subprocess.run(["node", str(HOOKS / script)], input=stdin, env=e, capture_output=True, text=True, timeout=30)

    def test_green_shim_written_runs_bundled_track_and_is_stable(self):
        data = self.tmp / "data"
        r = self.node("write-shim.js", TRACK_DATA_DIR=str(data), CLAUDE_PLUGIN_ROOT=str(REPO))
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        shim = data / "bin" / "track"
        self.assertIn(str(REPO / "scripts" / "track.py"), shim.read_text())
        self.assertTrue(os.access(shim, os.X_OK))
        src = self.tmp / "in.txt"
        src.write_text("password=hunter2hunter2\n")
        out = subprocess.run([str(shim), "scrub", str(src), str(self.tmp / "out.txt")], env=self.env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("[REDACTED]", (self.tmp / "out.txt").read_text())
        before = shim.stat().st_mtime_ns
        time.sleep(0.02)
        self.node("write-shim.js", TRACK_DATA_DIR=str(data), CLAUDE_PLUGIN_ROOT=str(REPO))
        self.assertEqual(shim.stat().st_mtime_ns, before)  # same root: not rewritten

    def test_edge_shim_follows_new_root_and_config_dir(self):
        cfg = self.tmp / "cfg"
        env = {"CLAUDE_CONFIG_DIR": str(cfg), "CLAUDE_PLUGIN_ROOT": "/opt/track/0.2.0"}
        self.env.pop("TRACK_DATA_DIR", None)
        self.node("write-shim.js", **env)
        self.assertIn("/opt/track/0.2.0/scripts/track.py", (cfg / "track" / "bin" / "track").read_text())

    def session_end_input(self, cwd):
        tr = self.tmp / "big.jsonl"
        tr.write_text("x" * 5000)
        return json.dumps({"cwd": str(cwd), "session_id": "s9", "transcript_path": str(tr)})

    def test_green_session_end_hook_finds_bundled_track_py(self):
        self.run_t("init", self.dir, "--no-global")
        cfg = self.tmp / "cfg"
        r = self.node("track-session-end.js", self.session_end_input(self.dir),
                      CLAUDE_CONFIG_DIR=str(cfg), TRACK_HOOK_NO_SPAWN="1")
        self.assertEqual(r.returncode, 0)
        self.assertIn(f"would-spawn {self.dir.resolve()} s9", (cfg / "logs" / "track.log").read_text())

    def test_edge_session_end_hook_untracked_folder_does_nothing(self):
        cfg = self.tmp / "cfg"
        r = self.node("track-session-end.js", self.session_end_input(self.dir),
                      CLAUDE_CONFIG_DIR=str(cfg), TRACK_HOOK_NO_SPAWN="1")
        self.assertEqual(r.returncode, 0)
        self.assertFalse((cfg / "logs" / "track.log").exists())

    def test_edge_session_end_hook_needs_writer_picked(self):
        self.run_t("init", self.dir, "--no-global")
        cfg = self.tmp / "cfg"
        for picks in ({"session_end_writer": False}, None):
            if picks is None:
                (self.data / "picks.json").unlink()
            else:
                self.write_picks(**picks)
            r = self.node("track-session-end.js", self.session_end_input(self.dir),
                          CLAUDE_CONFIG_DIR=str(cfg), TRACK_HOOK_NO_SPAWN="1")
            self.assertEqual(r.returncode, 0)
            self.assertFalse((cfg / "logs" / "track.log").exists(), picks)

    def test_green_hooks_json_uses_plugin_root(self):
        hj = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
        cmds = [h["command"] for ev in ("SessionStart", "SessionEnd") for g in hj[ev] for h in g["hooks"]]
        self.assertTrue(all("${CLAUDE_PLUGIN_ROOT}/hooks/" in c for c in cmds), cmds)


class TestPicks(Base):
    def tree(self):
        """Every file under tmp with its hash, lock files included."""
        return {str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file()}

    def settings(self, d=None):
        return json.loads(((d or self.dir) / ".claude/settings.local.json").read_text())

    def test_red_no_picks_init_settings_probe_refuse_nothing_written(self):
        (self.data / "picks.json").unlink()
        before = self.tree()
        for verb in ("settings", "probe"):
            r = self.run_t(verb, self.dir, ok=False)
            self.assertEqual(r.returncode, 1, verb)
            self.assertIn("not configured", r.stderr)
        r = self.run_t("init", self.dir, "--timeout", "1", ok=False)  # no picks: init opens the picker, nobody saves
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("timed out", r.stdout + r.stderr)
        self.assertIn("picks import", r.stderr)
        self.assertEqual(self.tree(), before)

    def test_red_corrupt_picks_refused_no_writes(self):
        (self.data / "picks.json").write_text("{nope")
        before = self.tree()
        r = self.run_t("init", self.dir, ok=False)
        self.assertIn("not valid JSON", r.stderr)
        self.assertEqual(self.tree(), before)

    def test_red_newer_schema_refused_no_writes(self):
        self.write_picks(schema_version=2)
        before = self.tree()
        r = self.run_t("init", self.dir, ok=False)
        self.assertIn("schema_version 2", r.stderr)
        self.assertEqual(self.tree(), before)

    def test_red_unknown_mode_refused(self):
        self.write_picks(skills={"alpha": "loud"})
        self.assertIn("unknown skill modes", self.run_t("settings", self.dir, ok=False).stderr)

    def test_edge_stale_picks_skipped_with_note(self):
        r = self.run_t("init", self.dir, "--no-global")
        self.assertIn("picked but not installed, skipped: ['sigma', 'kappa', 'omega', 'notinstalled', 'zed@zm', 'ghost@zm']", r.stdout)
        so = self.settings()["skillOverrides"]
        self.assertNotIn("notinstalled", so)

    def test_green_empty_picks_keeps_track_plugin_on(self):
        (self.data / "picks.json").write_text("{}")
        self.run_t("init", self.dir, "--no-global")
        s = self.settings()
        self.assertIs(s["enabledPlugins"]["track@track"], True)
        self.assertNotIn("track", s["skillOverrides"])
        self.assertEqual(self.trust_count(), 0)  # trust_line defaults to off
        self.run_t("check", self.dir)

    def test_green_track_forced_on_even_if_folder_turned_it_off(self):
        self.run_t("init", self.dir, "--no-global")
        p = self.dir / ".claude/settings.local.json"
        s = self.settings()
        s["enabledPlugins"]["track@track"] = False
        p.write_text(json.dumps(s))
        self.assertIn("plugins on track's keep list are not on", self.run_t("check", self.dir, ok=False).stdout)
        self.run_t("settings", self.dir)
        self.assertIs(self.settings()["enabledPlugins"]["track@track"], True)

    def installed(self, entries):
        d = self.tmp / "plugins"
        d.mkdir(exist_ok=True)
        (d / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": entries}))

    def test_green_own_key_from_marketplace_install_path(self):
        self.installed({"other@m": [{"installPath": str(self.tmp)}],
                        "track@somewhere": [{"scope": "user", "installPath": str(REPO)}]})
        self.run_t("init", self.dir, "--no-global")
        ep = self.settings()["enabledPlugins"]
        self.assertIs(ep["track@somewhere"], True)
        self.assertNotIn("track@track", ep)
        self.assertIs(ep["other@m"], False)

    def test_green_own_key_fallback_for_plugin_dir_run(self):
        self.installed({"track@track": [{"installPath": str(self.tmp / "cache" / "track" / "0.1.0")}]})
        self.run_t("init", self.dir, "--no-global")  # this copy is not the installed one: manifest names
        self.assertIs(self.settings()["enabledPlugins"]["track@track"], True)

    def test_green_data_dir_ignores_claude_plugin_data(self):
        cfg = self.tmp / "cfg"
        base = {k: v for k, v in self.env.items() if k not in ("TRACK_TEST", "TRACK_DATA_DIR")}
        for pd in (None, str(cfg / "plugins" / "data" / "track-track"), str(cfg / "plugins" / "data" / "other-plugin-x")):
            env = dict(base, CLAUDE_CONFIG_DIR=str(cfg))
            if pd:
                env["CLAUDE_PLUGIN_DATA"] = pd
            r = subprocess.run([sys.executable, str(TRACK), "picks", "show"], env=env, capture_output=True, text=True)
            self.assertIn(f"picks: {cfg / 'track' / 'picks.json'}", r.stdout, pd)

    def test_red_test_mode_without_data_dir_refuses(self):
        env = dict(self.env)
        del env["TRACK_DATA_DIR"]
        r = subprocess.run([sys.executable, str(TRACK), "picks", "show"], env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing to touch the real data dir", r.stderr)

    def test_edge_claude_config_dir_keeps_writes_under_it(self):
        cfg, home = self.tmp / "cfg", self.tmp / "home"
        (cfg / "skills" / "beta").mkdir(parents=True)
        (cfg / "skills" / "beta" / "SKILL.md").write_text("x")
        (cfg / "track").mkdir()
        (cfg / "track" / "picks.json").write_text(json.dumps({**self.PICKS, "skills": {"beta": "on"}}))
        (cfg / "settings.json").write_text(json.dumps({"permissions": {"defaultMode": "auto"}}))
        env = {k: v for k, v in self.env.items() if not k.startswith("TRACK_")}
        env.update(CLAUDE_CONFIG_DIR=str(cfg), HOME=str(home))
        r = subprocess.run([sys.executable, str(TRACK), "init", str(self.dir)], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(list(home.rglob("*")), [])  # nothing under HOME
        self.assertIn("beta", self.settings()["skillOverrides"])  # skills read from the config dir
        env_list = json.loads((cfg / "settings.json").read_text())["autoMode"]["environment"]
        self.assertTrue(any(str(self.dir.resolve()) in e for e in env_list))
        self.assertTrue(list((cfg / "backups").iterdir()))

    def test_green_hooks_all_off_pick(self):
        self.write_picks(hooks_all_off=True)
        self.run_t("init", self.dir, "--no-global")
        self.assertIs(self.settings()["disableAllHooks"], True)
        self.run_t("check", self.dir)

    def old_track_py(self):
        f = self.tmp / "old_track.py"
        f.write_text('import os\nCORE_ON = ("track", "pause", "safe-commit")\n'
                     'KEEP_SKILLS = {"sigma": "on", "kappa": "name-only", "omega": "user-invocable-only"}\n'
                     'KEEP_PLUGINS = ("zed@zm", "ghost@zm")\nraise SystemExit("never run me")\n')
        return f

    def test_green_migrate_from_old_constants(self):
        (self.data / "picks.json").unlink()
        r = self.run_t("picks", "migrate", "--from", self.old_track_py())
        self.assertIn(str(self.data / "picks.json"), r.stdout)
        p = json.loads((self.data / "picks.json").read_text())
        self.assertEqual(p["skills"], {"pause": "on", "safe-commit": "on", "sigma": "on", "kappa": "name-only",
                                       "omega": "user-invocable-only"})
        self.assertEqual(p["plugins"], ["zed@zm", "ghost@zm"])
        self.assertEqual((p["trust_line"], p["session_end_writer"], p["hooks_all_off"]), (True, True, False))
        self.assertEqual((p["schema_version"], p["revision"]), (1, 1))

    def test_red_migrate_refuses_existing_picks(self):
        before = h(self.data / "picks.json")
        r = self.run_t("picks", "migrate", "--from", self.old_track_py(), ok=False)
        self.assertIn("refusing to overwrite", r.stderr)
        self.assertEqual(h(self.data / "picks.json"), before)

    def test_edge_folders_add_from_file_skips_missing(self):
        spaced = self.tmp / "My Folder"
        spaced.mkdir()
        lst = self.tmp / "manifest.txt"
        lst.write_text(f"{spaced}\n{self.tmp / 'gone'}\n{self.dir}\n")
        r = self.run_t("folders", "add", "--from", lst)
        self.assertIn(f"WARN skipped {self.tmp / 'gone'}: folder missing", r.stdout)
        self.assertFalse((self.tmp / "gone").exists())
        self.assertEqual(json.loads((self.data / "folders.json").read_text())["folders"],
                         [str(spaced.resolve()), str(self.dir.resolve())])
        self.assertIn("already registered", self.run_t("folders", "add", self.dir).stdout)

    def test_green_settings_all_dry_run_writes_nothing_and_diffs(self):
        self.run_t("init", self.dir, "--no-global")
        self.run_t("folders", "add", self.dir)
        p = self.dir / ".claude/settings.local.json"
        s = self.settings()
        s["skillOverrides"]["alpha"] = "name-only"
        p.write_text(json.dumps(s, indent=2) + "\n")
        before = self.tree()
        r = self.run_t("settings", "--all", "--dry-run")
        self.assertEqual(self.tree(), before)
        self.assertIn('-    "alpha": "name-only",', r.stdout)
        self.assertIn('+    "alpha": "off",', r.stdout)
        self.run_t("settings", "--all")
        self.assertEqual(self.settings()["skillOverrides"]["alpha"], "off")

    def test_green_cutover_mirror_diff_is_only_tracks_own_entries(self):
        """A6 in small: a folder set up by the old skill, picks = the old constants -> only +own key, -bare track, -bundled-off."""
        ch = Path(self.env["TRACK_CLAUDE_HOME"])
        for n in ("kappa", "sigma"):
            (ch / "skills" / n).mkdir(parents=True)
            (ch / "skills" / n / "SKILL.md").write_text("x")
        (ch / "commands" / "omega.md").write_text("x")
        g = json.loads(self.glob.read_text())
        g["enabledPlugins"]["zed@zm"] = False
        self.glob.write_text(json.dumps(g))
        old = {"disableAllHooks": False, "disableBundledSkills": True,
               "enabledPlugins": {"a@m": False, "b@m": False, "zed@zm": True},
               "skillOverrides": {"alpha": "off", "ask": "off", "deep-dive": "off", "kappa": "name-only",
                                  "omega": "user-invocable-only", "pause": "on", "safe-commit": "on",
                                  "sigma": "on", "track": "on"}}
        (self.dir / ".claude").mkdir()
        p = self.dir / ".claude/settings.local.json"
        p.write_text(json.dumps(old, indent=2) + "\n")
        (self.data / "picks.json").unlink()
        self.run_t("picks", "migrate", "--from", self.old_track_py())
        self.run_t("folders", "add", self.dir)
        r = self.run_t("settings", "--all", "--dry-run")
        changed = [l for l in r.stdout.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]
        self.assertEqual(sorted(changed), sorted(['-    "zed@zm": true', '+    "zed@zm": true,',
                                                  '+    "track@track": true', '-    "sigma": "on",',
                                                  '-    "track": "on"', '+    "sigma": "on"',
                                                  '-  "disableBundledSkills": true,']), r.stdout)
        self.run_t("settings", "--all")
        new = json.loads(p.read_text())
        exp = json.loads(json.dumps(old))
        del exp["disableBundledSkills"]
        exp["enabledPlugins"]["track@track"] = True
        del exp["skillOverrides"]["track"]
        self.assertEqual(new, exp)

    def test_red_session_end_worker_skips_when_writer_not_picked(self):
        self.write_picks(session_end_writer=False)
        self.run_t("init", self.dir, "--no-global")
        tr = self.tmp / "t.jsonl"
        tr.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
        self.env["TRACK_CLAUDE_BIN"] = "/nonexistent/claude"
        self.run_t("session-end", "--transcript", tr, "--cwd", self.dir, "--session", "sx")
        self.assertIn("writer is off in picks", (self.tmp / "claude" / "logs" / "track.log").read_text())


def http(port, method, path, headers=None, body=b"", host=None, raw_headers=None):
    """One raw HTTP request (no http library, so every header is under the test's control). (status, headers, body)."""
    hs = {"Host": host if host is not None else f"127.0.0.1:{port}"}
    hs.update(headers or {})
    if body and "Content-Length" not in hs:
        hs["Content-Length"] = str(len(body))
    lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in hs.items() if v is not None] + list(raw_headers or [])
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    if not data:
        raise ConnectionError("empty reply")
    head, _, rest = data.partition(b"\r\n\r\n")
    hl = head.decode("latin-1").split("\r\n")
    return int(hl[0].split(" ")[1]), {k.lower(): v.strip() for k, v in (l.split(":", 1) for l in hl[1:])}, rest


class PickerBase(Base):
    def setUp(self):
        super().setUp()
        self.add_fixture_plugin()

    def add_fixture_plugin(self):
        """An installed plugin "hooky@hm" with one skill and one hook, plus hooks in user, local, project and managed settings."""
        root = self.tmp / "plugins" / "cache" / "hooky"
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "hooky", "description": "Hook demo plugin"}))
        (root / "skills" / "hk-skill").mkdir(parents=True)
        (root / "skills" / "hk-skill" / "SKILL.md").write_text("---\nname: hk-skill\ndescription: x\n---\n")
        (root / "hooks").mkdir()
        (root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": "node ${CLAUDE_PLUGIN_ROOT}/hooks/hk-start.js --key=HIDDENARG"}]}]}}))
        ip = self.tmp / "plugins" / "installed_plugins.json"
        ip.write_text(json.dumps({"version": 2, "plugins": {"hooky@hm": [{"installPath": str(root)}]}}))
        g = json.loads(self.glob.read_text())
        g["hooks"] = {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /opt/x/guard.py --pw=HIDDENARG"}]}]}
        self.glob.write_text(json.dumps(g))
        (self.tmp / "managed-settings.json").write_text(json.dumps({
            "enabledPlugins": {"zed@zm": True},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/usr/local/bin/stopper.sh"}]}]}}))
        alpha = self.tmp / "claude" / "skills" / "alpha" / "SKILL.md"
        alpha.write_text("---\nname: alpha\ndescription: >\n  Alpha does things </script><script>alert(1)</script>\n  & more\n---\nbody\n")

    def start_pick(self, *extra, verb="pick", open_form=True):
        """Start pick/init, read the URL it prints and (open_form) load the form once, as the browser would."""
        proc = subprocess.Popen([sys.executable, str(TRACK), verb, str(self.dir), *extra], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        line = proc.stdout.readline()
        m = re.search(r"http://127\.0\.0\.1:(\d+)(/[A-Za-z0-9_-]+/)", line)
        self.assertTrue(m, line + proc.stderr.read() if proc.poll() is not None else line)
        self.url_line, self.save_tok = line, None
        port, token = int(m.group(1)), m.group(2)
        if open_form:
            code, _, body = http(port, "GET", token)
            self.assertEqual(code, 200)
            self.save_tok = self.form_save_token(body.decode())
        return proc, port, token

    @staticmethod
    def form_save_token(html):
        data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1))
        return data.get("save_token")

    def post(self, port, token, payload, **kw):
        body = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
        headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
        if self.save_tok:
            headers["X-Track-Save"] = self.save_tok
        headers.update(kw.pop("headers", {}))
        return http(port, "POST", token + "save", headers, body, **kw)

    def finish(self, proc):
        out, err = proc.communicate(timeout=30)
        return proc.returncode, out, err


class TestCatalog(PickerBase):
    def test_green_catalog_lists_skills_plugins_and_hooks_by_source(self):
        (self.dir / ".claude").mkdir()
        (self.dir / ".claude" / "settings.local.json").write_text(json.dumps({"hooks": {"Notification": [
            {"hooks": [{"type": "command", "command": "bash ~/bin/ping.sh"}]}]}}))
        (self.dir / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PostToolUse": [
            {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "npx prettier --write"}]}]}}))
        r = self.run_t("catalog", self.dir, "--json")
        self.assertNotIn("HIDDENARG", r.stdout)  # hook rows carry the script name only
        c = json.loads(r.stdout)
        names = {s["name"]: s for s in c["skills"]}
        self.assertEqual(sorted(names), ["alpha", "ask", "deep-dive", "pause", "safe-commit"])
        self.assertEqual(names["ask"]["kind"], "command")
        self.assertIn("Alpha does things", names["alpha"]["description"])
        plugins = {p["key"]: p for p in c["plugins"]}
        self.assertEqual(plugins["hooky@hm"]["skills"], ["hk-skill"])
        self.assertEqual(plugins["hooky@hm"]["hooks"], [{"event": "SessionStart", "matcher": "", "script": "hk-start.js"}])
        self.assertEqual(plugins["hooky@hm"]["description"], "Hook demo plugin")
        self.assertTrue(plugins["a@m"]["on_in_user_settings"])
        self.assertFalse(plugins["b@m"]["on_in_user_settings"])
        self.assertEqual(plugins["zed@zm"]["locked"], "managed settings")
        self.assertEqual(c["own_plugin"], "track@track")
        rows = {(h["source"], h["event"], h["script"]) for h in c["hooks"]}
        self.assertEqual(rows, {("user", "PreToolUse", "guard.py"), ("local", "Notification", "ping.sh"),
                                ("project", "PostToolUse", "npx"), ("plugin", "SessionStart", "hk-start.js"),
                                ("managed", "Stop", "stopper.sh")})
        self.assertTrue(all(h["locked"] == (h["source"] == "managed") for h in c["hooks"]))
        self.assertEqual(next(h for h in c["hooks"] if h["source"] == "plugin")["plugin"], "hooky@hm")

    def test_edge_catalog_is_read_only(self):
        before = self.snapshot()
        self.run_t("catalog", self.dir)
        self.run_t("catalog", self.dir, "--json")
        self.assertEqual(self.snapshot(), before)


class TestPicker(PickerBase):
    GOOD = {"skills": {"alpha": "on", "pause": "name-only"}, "plugins": ["hooky@hm"],
            "hooks_all_off": False, "trust_line": False, "session_end_writer": True}

    def picks(self):
        return json.loads((self.data / "picks.json").read_text())

    def test_green_valid_post_saves_and_listener_exits(self):
        proc, port, token = self.start_pick("--timeout", "30")
        self.assertTrue(token.strip("/"))
        code, _, body = self.post(port, token, self.GOOD)
        self.assertEqual(code, 200, body)
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        p = self.picks()
        self.assertEqual(p["skills"], self.GOOD["skills"])
        self.assertEqual(p["plugins"], ["hooky@hm"])
        self.assertIs(p["session_end_writer"], True)
        self.assertEqual(p["revision"], 2)
        self.assertTrue((self.data / "picks.json.bak").exists())

    def test_green_get_serves_form_with_csp_nonce_and_escaped_data(self):
        proc, port, token = self.start_pick("--timeout", "30", open_form=False)
        code, hs, body = http(port, "GET", token)
        self.assertEqual(code, 200)
        html = body.decode()
        csp = hs["content-security-policy"]
        self.assertIn("default-src 'none'", csp)
        nonce = re.search(r"script-src 'nonce-([^']+)'", csp).group(1)
        self.assertIn(f'<script nonce="{nonce}">', html)
        self.assertNotIn("{{NONCE}}", html)
        self.assertNotIn("{{DATA}}", html)
        self.assertNotIn("<script>alert", html)  # a description cannot close the data block
        self.assertIn("\\u003c/script\\u003e", html)
        self.assertEqual(hs["x-content-type-options"], "nosniff")
        self.assertEqual(hs["connection"], "close")
        proc.kill()

    def test_red_b2_url_token_is_good_for_one_get(self):
        proc, port, token = self.start_pick("--timeout", "30")  # the first GET happened here
        self.assertEqual(http(port, "GET", token)[0], 404)  # a second reader of the URL gets nothing
        proc.kill()

    def test_red_b2_post_needs_the_forms_save_token(self):
        before = self.picks()
        proc, port, token = self.start_pick("--timeout", "30", open_form=False)
        self.assertEqual(self.post(port, token, self.GOOD)[0], 403)  # URL token only, form never loaded
        code, _, body = http(port, "GET", token)
        tok = self.form_save_token(body.decode())
        self.assertTrue(tok and len(tok) >= 20)
        self.assertEqual(self.post(port, token, self.GOOD)[0], 403)  # still no save token in the request
        self.save_tok = tok[:-1] + ("A" if tok[-1] != "A" else "B")
        self.assertEqual(self.post(port, token, self.GOOD)[0], 403)  # wrong save token
        self.assertEqual(self.picks(), before)
        self.assertIsNone(proc.poll())
        cmdline = Path(f"/proc/{proc.pid}/cmdline").read_bytes().decode(errors="replace")
        self.save_tok = tok
        self.assertEqual(self.post(port, token, self.GOOD)[0], 200)
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.picks()["skills"], self.GOOD["skills"])
        for where in (self.url_line, out, err, cmdline, token):
            self.assertNotIn(tok, where)

    def test_red_template_renders_with_text_only(self):
        t = (TRACK.parent.parent / "skills" / "track" / "templates" / "picker.html").read_text()
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", " style=\""):
            self.assertNotIn(bad, t)

    def test_green_template_script_parses(self):
        t = (TRACK.parent.parent / "skills" / "track" / "templates" / "picker.html").read_text()
        js = re.search(r'<script nonce="\{\{NONCE\}\}">(.*?)</script>', t, re.S).group(1)
        f = self.tmp / "picker-script.js"
        f.write_text(js)
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_red_unwritable_picks_answers_500_and_keeps_listening(self):
        before = self.picks()
        proc, port, token = self.start_pick("--timeout", "30")
        self.data.chmod(0o500)
        self.addCleanup(self.data.chmod, 0o755)
        code, _, body = self.post(port, token, self.GOOD)
        self.assertEqual(code, 500, body)
        self.assertIn("could not write picks", body.decode())
        self.assertIsNone(proc.poll())
        self.data.chmod(0o755)
        self.assertEqual(self.picks(), before)
        proc.kill()
        self.assertIn("picker: save failed", proc.communicate(timeout=10)[1])

    def test_red_bad_host_origin_token_and_shape_refused_picks_unchanged(self):
        before = self.picks()
        proc, port, token = self.start_pick("--timeout", "30")
        self.assertEqual(http(port, "GET", token, host="evil.example:80")[0], 403)
        self.assertEqual(http(port, "GET", token, host=f"localhost:{port}")[0], 403)
        self.assertEqual(http(port, "GET", "/wrongtoken/")[0], 404)
        self.assertEqual(self.post(port, "/wrongtoken/", self.GOOD)[0], 404)
        self.assertEqual(self.post(port, token, self.GOOD, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post(port, token, self.GOOD, headers={"Origin": None})[0], 403)
        self.assertEqual(self.post(port, token, self.GOOD, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(http(port, "GET", token + "save")[0], 405)
        self.assertEqual(self.post(port, token, self.GOOD, raw_headers=[f"Host: 127.0.0.1:{port}"])[0], 400)  # two Host headers
        self.assertEqual(self.post(port, token, self.GOOD, headers={"Transfer-Encoding": "chunked"})[0], 400)
        # over 1 MB: refused from the header, before any body is read
        self.assertEqual(self.post(port, token, b"", headers={"Content-Length": "1000001"})[0], 413)
        code, _, body = self.post(port, token, {**self.GOOD, "skills": {"nosuchskill": "on"}})
        self.assertEqual(code, 400)
        self.assertIn("nosuchskill", body.decode())
        self.assertEqual(self.post(port, token, {**self.GOOD, "plugins": ["nosuch@x"]})[0], 400)
        self.assertEqual(self.post(port, token, {**self.GOOD, "skills": {"alpha": "loud"}})[0], 400)
        self.assertEqual(self.post(port, token, {**self.GOOD, "extra": 1})[0], 400)
        self.assertEqual(self.post(port, token, b"{nope")[0], 400)
        self.assertEqual(self.picks(), before)
        self.assertIsNone(proc.poll())  # refused requests do not use up the one save
        self.assertEqual(self.post(port, token, self.GOOD)[0], 200)
        try:  # the listener closes after the one save: a second POST is refused or cannot connect
            code = self.post(port, token, {**self.GOOD, "skills": {}})[0]
            self.assertEqual(code, 409)
        except OSError:
            pass
        self.assertEqual(self.finish(proc)[0], 0)
        self.assertEqual(self.picks()["skills"], self.GOOD["skills"])

    def browser_stub(self):
        """A fake browser: records the arguments it was started with (what other users could see in /proc)."""
        rec = self.tmp / "browser-argv.json"
        stub = self.tmp / "fake-browser"
        stub.write_text(f"#!{sys.executable}\nimport json, sys\njson.dump(sys.argv[1:], open({str(rec)!r}, 'w'))\n")
        stub.chmod(0o755)
        self.env["TRACK_BROWSER_CMD"] = str(stub)
        return rec

    def wait_for(self, path, secs=10):
        end = time.monotonic() + secs
        while not path.exists():
            self.assertLess(time.monotonic(), end, f"{path} never appeared")
            time.sleep(0.05)
        time.sleep(0.05)
        return json.loads(path.read_text())

    def test_red_b2r_browser_gets_a_private_launcher_file_not_the_token(self):
        rec = self.browser_stub()
        proc, port, token = self.start_pick("--timeout", "30", open_form=False)
        argv = self.wait_for(rec)
        self.assertNotIn(token.strip("/"), " ".join(argv))  # the secret URL is not in the browser's argv
        self.assertEqual(len(argv), 1)
        self.assertTrue(argv[0].startswith("file://"), argv)
        launcher = Path(argv[0][len("file://"):])
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o600)
        self.assertEqual(launcher.parent.stat().st_mode & 0o777, 0o700)
        self.assertIn(f'content="0;url=http://127.0.0.1:{port}{token}"', launcher.read_text())
        self.assertIn("paste", self.url_line + proc.stdout.readline() + proc.stdout.readline())  # fallback hint
        code, _, body = http(port, "GET", token)
        self.assertEqual(code, 200)
        self.assertFalse(launcher.exists())  # gone after the first load
        self.assertFalse(launcher.parent.exists())
        self.save_tok = self.form_save_token(body.decode())
        self.assertEqual(self.post(port, token, self.GOOD)[0], 200)  # the normal flow still saves
        self.assertEqual(self.finish(proc)[0], 0)
        self.assertEqual(self.picks()["skills"], self.GOOD["skills"])

    def test_red_b2r_launcher_removed_on_timeout(self):
        rec = self.browser_stub()
        proc, port, token = self.start_pick("--timeout", "2", open_form=False)
        launcher = Path(self.wait_for(rec)[0][len("file://"):])
        self.assertTrue(launcher.exists())
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 2, out + err)
        self.assertFalse(launcher.exists())
        self.assertFalse(launcher.parent.exists())

    def test_edge_timeout_exits_2_and_writes_nothing(self):
        before = self.tree()
        r = self.run_t("pick", self.dir, "--timeout", "1", ok=False)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("http://127.0.0.1:", r.stdout)
        self.assertIn("timed out", r.stdout)
        self.assertEqual(self.tree(), before)

    def tree(self):
        return {str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file()}

    def test_green_picks_import_validates_and_saves(self):
        f = self.tmp / "dl.json"
        f.write_text(json.dumps({"schema_version": 1, **self.GOOD, "skills": {"alpha": "on", "elsewhere": "on"}}))
        r = self.run_t("picks", "import", f)
        self.assertIn("not installed here", r.stdout)  # a name from another machine is kept, with a note
        self.assertEqual(self.picks()["skills"], {"alpha": "on", "elsewhere": "on"})
        before = self.picks()
        f.write_text(json.dumps({**self.GOOD, "skills": {"alpha": "loud"}}))
        self.assertEqual(self.run_t("picks", "import", f, ok=False).returncode, 1)
        f.write_text(json.dumps({**self.GOOD, "schema_version": 2}))
        self.assertEqual(self.run_t("picks", "import", f, ok=False).returncode, 1)
        self.assertEqual(self.picks(), before)


class TestInitFlow(PickerBase):
    def clean_home(self):
        """No picks and no user settings.json: a first run on a fresh machine."""
        (self.data / "picks.json").unlink()
        self.glob.unlink()

    def stub_claude(self):
        """A fake `claude -p`: reports plugins and plugin hooks from the folder's settings, as Claude Code would."""
        stub = self.tmp / "stub-claude"
        stub.write_text(f"""#!{sys.executable}
import json, os, pathlib
s = json.loads(pathlib.Path(".claude/settings.local.json").read_text())
g = pathlib.Path(os.environ["TRACK_GLOBAL_SETTINGS"])
try:
    inst = json.loads((g.parent / "plugins" / "installed_plugins.json").read_text())["plugins"]
except OSError:
    inst = {{}}
on = [k for k, v in (s.get("enabledPlugins") or {{}}).items() if v is True]
try:
    mode = json.loads(g.read_text())["permissions"]["defaultMode"]
except (OSError, KeyError):
    mode = "default"
sk = ["track:track"] + [n for n, v in (s.get("skillOverrides") or {{}}).items() if v != "off"]
print(json.dumps({{"type": "system", "subtype": "init", "permissionMode": mode, "skills": sk,
                  "slash_commands": sk, "plugins": [{{"source": k}} for k in on]}}))
for k in on:
    if s.get("disableAllHooks") or k not in inst:
        continue
    hj = pathlib.Path(inst[k][0]["installPath"]) / "hooks" / "hooks.json"
    for ev, groups in json.loads(hj.read_text())["hooks"].items():
        for gr in groups:
            for hk in gr["hooks"]:
                name = os.path.basename(hk["command"].split()[1])
                print(json.dumps({{"type": "system", "subtype": "hook_started", "hook_name": ev + ":" + name}}))
""")
        stub.chmod(0o755)
        self.env["TRACK_CLAUDE_BIN"] = str(stub)

    def test_red_clean_home_init_completes_without_trust_line(self):
        self.clean_home()
        self.stub_claude()
        subprocess.run(["git", "init", "-q", str(self.dir)], check=True)
        proc, port, token = self.start_pick("--timeout", "30", verb="init")
        self.assertEqual(self.post(port, token, {"skills": {"alpha": "on"}, "plugins": []})[0], 200)
        rc, out, err = self.finish(proc)
        self.assertEqual(rc, 0, out + err)
        for d in DOCS:
            self.assertTrue((self.dir / f"{d}.md").exists())
        self.assertEqual((self.dir / ".gitignore").read_text().splitlines(), GITIGNORE)
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertEqual(s["enabledPlugins"], {"hooky@hm": False, "track@track": True})
        self.assertEqual(s["skillOverrides"]["alpha"], "on")
        self.assertFalse(self.glob.exists())  # trust line not picked: user settings untouched, not even created
        self.assertNotIn("trust line", out)
        self.assertEqual(json.loads((self.data / "folders.json").read_text())["folders"], [str(self.dir.resolve())])
        r = self.run_t("probe", self.dir)  # the user's global mode is not auto: a WARN, not a failure
        self.assertIn("probe: WARN session started in 'default' mode", r.stdout)
        self.run_t("check", self.dir)

    def test_green_trust_line_only_when_picked(self):
        self.write_picks(trust_line=False)
        before = self.glob.read_bytes()
        self.run_t("init", self.dir)
        self.assertEqual(self.glob.read_bytes(), before)
        self.assertFalse((self.tmp / "backups").exists())
        self.write_picks(trust_line=True)
        r = self.run_t("init", self.dir)
        self.assertEqual(self.trust_count(), 1)
        self.assertIn("to remove it, delete that line", r.stdout)

    def test_red_trust_line_creates_missing_settings_file(self):
        self.glob.unlink()
        self.run_t("init", self.dir)
        self.assertEqual(self.trust_count(), 1)

    def test_red_invalid_user_settings_aborts_before_any_write(self):
        self.glob.write_text("{not json")
        before = {str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file()}
        r = self.run_t("init", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid JSON", r.stderr)
        (self.data / "picks.json").unlink()  # no picks: refused before the picker opens
        before = {str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file()}
        r = self.run_t("init", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("picker: open", r.stdout)
        self.assertEqual({str(p): h(p) for p in sorted(self.tmp.rglob("*")) if p.is_file()}, before)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_green_defaults_writes_track_only_picks(self):
        (self.data / "picks.json").unlink()
        self.run_t("init", self.dir, "--defaults")
        p = json.loads((self.data / "picks.json").read_text())
        self.assertEqual((p["skills"], p["plugins"], p["trust_line"]), ({}, [], False))
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertIs(s["enabledPlugins"]["track@track"], True)
        self.assertEqual(set(s["skillOverrides"].values()), {"off"})

    def test_edge_existing_picks_no_picker_repick_times_out_unchanged(self):
        r = self.run_t("init", self.dir)
        self.assertNotIn("picker", r.stdout)
        before = (self.data / "picks.json").read_bytes()
        r = self.run_t("init", self.dir, "--repick", "--timeout", "1", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertEqual((self.data / "picks.json").read_bytes(), before)

    def test_edge_gitignore_crlf_and_missing_newline(self):
        (self.dir / ".gitignore").write_bytes(b"node_modules\r\n.track.lock\r\n")
        self.run_t("init", self.dir)
        raw = (self.dir / ".gitignore").read_bytes()
        self.assertEqual(raw, b"node_modules\r\n.track.lock\r\n*.md.*.tmp\r\n.claude/settings.local.json\r\n"
                              b".claude/settings.local.json.bak\r\n")
        other = self.tmp / "other"
        other.mkdir()
        (other / ".gitignore").write_bytes(b"build-out")
        self.run_t("init", other)
        self.assertEqual((other / ".gitignore").read_text().splitlines(), ["build-out"] + GITIGNORE)

    def test_red_b1_symlinked_gitignore_left_alone(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("keep me\n")
        (self.dir / ".gitignore").symlink_to(outside)
        r = self.run_t("init", self.dir)
        self.assertEqual(outside.read_text(), "keep me\n")
        self.assertTrue((self.dir / ".gitignore").is_symlink())
        self.assertIn(".gitignore is not a regular file", r.stdout)
        (self.dir / ".gitignore").unlink()
        (self.dir / ".gitignore").mkdir()  # a folder named .gitignore: same, no write, no crash
        r = self.run_t("init", self.dir)
        self.assertIn(".gitignore is not a regular file", r.stdout)

    def test_red_f2_invalid_local_settings_aborts_before_any_write(self):
        (self.dir / ".claude").mkdir()
        (self.dir / ".claude" / "settings.local.json").write_text("{broken")
        r = self.run_t("init", self.dir, ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing written", r.stderr)
        self.assertEqual(sorted(str(x.relative_to(self.dir)) for x in self.dir.rglob("*")),
                         [".claude", ".claude/settings.local.json"])
        self.assertEqual((self.dir / ".claude" / "settings.local.json").read_text(), "{broken")

    def test_red_d2_no_picks_invalid_local_settings_writes_nothing_at_all(self):
        (self.data / "picks.json").unlink()
        (self.dir / ".claude").mkdir()
        (self.dir / ".claude" / "settings.local.json").write_text("{broken")
        before = {str(x): h(x) for x in sorted(self.tmp.rglob("*")) if x.is_file()}
        for extra in (["--defaults"], ["--timeout", "5"]):
            r = self.run_t("init", self.dir, *extra, ok=False)
            self.assertEqual(r.returncode, 1, extra)
            self.assertIn("not valid JSON", r.stderr)
            self.assertNotIn("picker: open", r.stdout)
            self.assertFalse((self.data / "picks.json").exists())
            self.assertEqual({str(x): h(x) for x in sorted(self.tmp.rglob("*")) if x.is_file()}, before)

    def test_red_tracked_settings_file_prints_git_rm_never_runs_it(self):
        subprocess.run(["git", "init", "-q", str(self.dir)], check=True)
        (self.dir / ".claude").mkdir()
        (self.dir / ".claude/settings.local.json").write_text("{}\n")
        subprocess.run(["git", "-C", str(self.dir), "add", "-f", ".claude/settings.local.json"], check=True)
        r = self.run_t("init", self.dir)
        self.assertIn(f"git -C {self.dir.resolve()} rm --cached .claude/settings.local.json", r.stdout)
        ls = subprocess.run(["git", "-C", str(self.dir), "ls-files", ".claude/settings.local.json"],
                            capture_output=True, text=True, check=True)
        self.assertEqual(ls.stdout.strip(), ".claude/settings.local.json")  # still tracked: track never ran git rm

    def test_green_hooks_proof_plugin_hooks_follow_plugin_and_all_off(self):
        self.stub_claude()
        self.write_picks(skills={}, plugins=["hooky@hm"])
        self.run_t("init", self.dir)
        r = self.run_t("probe", self.dir)
        self.assertIn("SessionStart:hk-start.js", r.stdout)
        self.write_picks(skills={}, plugins=[])  # untick the plugin: its hook goes with it
        fresh = self.tmp / "fresh"
        fresh.mkdir()
        self.run_t("init", fresh)
        r = self.run_t("probe", fresh)
        self.assertIn("hooks that ran (on by design): none", r.stdout)
        # In a folder set up before, the plugin's earlier true reads as a folder opt-in and stays (existing rule).
        self.run_t("settings", self.dir)
        self.assertIn("SessionStart:hk-start.js", self.run_t("probe", self.dir).stdout)
        self.write_picks(skills={}, plugins=["hooky@hm"], hooks_all_off=True)
        self.run_t("settings", self.dir)
        s = json.loads((self.dir / ".claude/settings.local.json").read_text())
        self.assertIs(s["disableAllHooks"], True)
        r = self.run_t("probe", self.dir)
        self.assertIn("hooks that ran (on by design): none", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
