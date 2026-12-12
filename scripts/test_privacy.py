#!/usr/bin/env python3
"""Tests for the privacy gate (privacy_check.py, githooks/pre-push, push.sh, install-hooks.sh).

Every private-looking value is built from fragments at run time, so this file itself stays clean.
Run: python3 scripts/test_privacy.py
"""
import json, os, shutil, subprocess, sys, tempfile, unittest, zipfile, io
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
GATE = SCRIPTS / "privacy_check.py"
NAME, EMAIL = "Ars-Paulina", "229995162+Ars-Paulina" + "@users.noreply.github.com"

# Test runs start from a few named variables, never a copy of the whole environment
BASE_VARS = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ", "USER", "GH_CONFIG_DIR")


def base_env():
    return {k: os.environ[k] for k in BASE_VARS if k in os.environ}
TERM = "Zor" + "blax"            # a private project name
HOMEP = "/ho" + "me/" + "alice"   # a home path
UUID = "4cd2" + "3079" + "-1111-2222-3333-" + "4444" + "5555" + "6666"
SPECIAL = "qz" + "+w"     # a term with a regex-special char
AT = "@"
GITLEAKS = next((p for p in (Path.home() / ".local/bin/gitleaks.real", shutil.which("gitleaks")) if p and Path(p).exists()), None)


class GateRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.pat = self.tmp / "patterns.txt"
        self.pat.write_text(f"# test terms\n{TERM}\n{SPECIAL}\n")
        (self.tmp / "picks.json").write_text('{"skills": {"synth-one": "on"}, "plugins": ["synth-two@mk"]}')
        bindir = self.tmp / "bin"
        bindir.mkdir()
        if GITLEAKS:  # the user wrapper reads $HOME, which the tests replace
            (bindir / "gitleaks").symlink_to(GITLEAKS)
        self.env = base_env()
        self.env.update(HOME=str(self.tmp / "home"), PRIVACY_PATTERNS=str(self.pat),
                        PRIVACY_PICKS=str(self.tmp / "picks.json"), TRACK_DATA_DIR=str(self.tmp / "data"),
                        GIT_AUTHOR_NAME=NAME, GIT_AUTHOR_EMAIL=EMAIL, GIT_COMMITTER_NAME=NAME,
                        GIT_COMMITTER_EMAIL=EMAIL, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                        PATH=f"{bindir}:{os.environ['PATH']}")
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "clean text\n")
        self.commit("start")

    def git(self, *a, env=None, ok=True):
        r = subprocess.run(["git", *a], cwd=self.repo, env=env or self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def write(self, path, text, mode="w"):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text)

    def commit(self, msg, *paths, env=None):
        self.git("add", *(paths or ["-A"]))
        self.git("commit", "-q", "--allow-empty", "-m", msg, env=env)

    def scan(self, commit="HEAD"):
        return subprocess.run([sys.executable, str(GATE), "scan", "--commit", commit], cwd=self.repo,
                              env=self.env, capture_output=True, text=True)

    def assertHit(self, rule, commit="HEAD"):
        r = self.scan(commit)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"HIT {rule}", r.stdout)
        return r


class TestGate(GateRepo):
    def test_green_clean_repo_passes(self):
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("privacy-check: PASS", r.stdout)

    # R#1: session ids and a private project name outside every old pattern source
    def test_red_r1_session_id_in_comment(self):
        self.write("t.py", f"# seen in {UUID[:8]}: bug\n")
        self.commit("add")
        self.assertHit("content: t.py: session-id")

    def test_red_r1_full_session_uuid(self):
        self.write("t.py", f"x = '{UUID}'\n")
        self.commit("add")
        self.assertHit("content: t.py: session-id")

    # C3: history, not the working tree
    def test_red_c3_staged_blob_with_clean_worktree(self):
        self.write("a.md", f"see {TERM}\n")
        self.commit("add")
        self.write("a.md", "cleaned only on disk\n")  # worktree clean, committed blob private
        self.assertHit("content: a.md: personal-term")

    def test_red_c3_history_only_file(self):
        self.write("old.md", f"{HOMEP}/x\n")
        self.commit("add")
        self.git("rm", "-q", "old.md")
        self.commit("remove")
        self.assertHit("content: old.md: home-path")

    def test_red_c3_merge_commit_content(self):
        self.git("checkout", "-q", "-b", "side")
        self.write("s.md", "side\n")
        self.commit("side")
        self.git("checkout", "-q", "main")
        self.write("m.md", "main\n")
        self.commit("main")
        self.git("merge", "-q", "--no-commit", "side", ok=False)
        self.write("evil.md", f"{TERM}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "merge")
        self.assertHit("content: evil.md: personal-term")

    # C4: messages, identities, emails
    def test_red_c4_commit_message(self):
        self.write("b.md", "fine\n")
        self.commit(f"port from {TERM}")
        self.assertHit("message:")

    def test_red_c4_earlier_commit_identity(self):
        env = dict(self.env, GIT_AUTHOR_EMAIL="someone" + "@example.invalid")
        self.write("c.md", "x\n")
        self.commit("other author", env=env)
        self.write("d.md", "y\n")
        self.commit("back")
        self.assertHit("identity:")

    def test_red_c4_generic_email(self):
        self.write("e.md", "mail me: person" + "@example.invalid\n")
        self.commit("add")
        self.assertHit("content: e.md: email")

    def test_green_c4_noreply_email_allowed(self):
        self.write("README.md", f"author {NAME} <{EMAIL}>\n")
        self.commit("add")
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout)

    # C5: paths, picks exports, opaque files
    def test_red_c5_private_name_in_path(self):
        self.write(f"tests/fixtures/{TERM}/x.md", "x\n")
        self.commit("add")
        r = self.assertHit("path: tests/fixtures/")
        self.assertIn(": personal-term", r.stdout)
        self.assertNotIn(TERM, r.stdout)  # the report never prints the private value in full

    def test_red_c5_picks_export(self):
        self.write("data/export.json", json.dumps({"skills": {"a": "on"}, "plugins": []}))
        self.commit("add")
        self.assertHit("picks: data/export.json: looks like a picks export")

    def test_red_c5_zip_fixture(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("k.txt", "token")
        self.write("f.zip", buf.getvalue())
        self.commit("add")
        self.assertHit("binary: f.zip")

    def test_red_c5_pyc(self):
        self.write("x.pyc", b"\x00\x0d\x0d\x0a" + HOMEP.encode())
        self.commit("add")
        self.assertHit("binary: x.pyc")

    # C6: case, word edges, same-line allowlist
    def test_red_c6_case_and_suffix(self):
        self.write("g.md", f"{TERM.lower()} and {TERM}_suffix\n")
        self.commit("add")
        r = self.assertHit("content: g.md: personal-term")
        self.assertEqual(r.stdout.count("content: g.md: personal-term"), 2)

    def test_red_c6_allowlisted_token_same_line_still_hits(self):
        self.write("h.md", f"{NAME} wrote this in {HOMEP}/{TERM}\n")
        self.commit("add")
        self.assertHit("content: h.md: personal-term")
        self.assertHit("content: h.md: home-path")

    # C9: the gate's own file is scanned like any other
    def test_red_c9_value_inside_gate_script_is_scanned(self):
        self.write("scripts/privacy_check.py", f"TERMS = ['{TERM}']\n")
        self.commit("add")
        self.assertHit("content: scripts/privacy_check.py: personal-term")

    def test_green_c9_real_gate_does_not_match_itself(self):
        self.write("scripts/privacy_check.py", GATE.read_text())
        self.write("scripts/test_privacy.py", Path(__file__).read_text())
        self.commit("add")
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stdout)

    # R grep-fail-open: literal terms, errors fail
    def test_red_regex_special_term_is_literal(self):
        self.write("README.md", "qzzw\n")
        self.commit("add")
        self.assertEqual(self.scan().returncode, 0)  # the term is not a regex
        self.write("j.md", f"use {SPECIAL} here\n")
        self.commit("add2")
        self.assertHit("content: j.md: personal-term")

    def test_red_missing_patterns_file_fails(self):
        self.pat.unlink()
        r = self.scan()
        self.assertEqual(r.returncode, 1)
        self.assertIn("patterns file missing", r.stdout)

    def test_red_missing_picks_file_fails(self):
        (self.tmp / "picks.json").unlink()
        r = self.scan()
        self.assertEqual(r.returncode, 1)
        self.assertIn("picks file missing or unreadable", r.stdout)

    def test_red_empty_patterns_file_fails(self):
        self.pat.write_text("# nothing\n\n")
        self.assertIn("no terms", self.scan().stdout)

    def test_red_bad_commit_is_error_not_pass(self):
        r = self.scan("doesnotexist")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL (error)", r.stdout)

    # C2: ignored and local-only files
    def test_red_c2_force_added_ignored_file(self):
        self.write(".gitignore", "/STATE.md\n")
        self.write("STATE.md", "notes\n")
        self.git("add", "-f", "STATE.md", ".gitignore")
        self.git("commit", "-q", "-m", "oops")
        r = self.assertHit("ignored: STATE.md")
        self.assertIn("is in a pushed commit but gitignored", r.stdout)

    def test_red_c2_local_only_doc_even_without_gitignore(self):
        self.write("CLAUDE.md", "local\n")
        self.commit("add")
        self.assertHit("ignored: CLAUDE.md is a local-only file")

    # picks constants and overlap with the owner's real picks
    def test_red_picks_constant_definition(self):
        self.write("k.py", "KEEP_PLUGINS = ('x@y',)\n")
        self.commit("add")
        self.assertHit("picks: k.py: old keep-list constant")

    def test_red_picks_overlap(self):
        names = ["alpha-one", "beta-two", "gamma-three", "delta-four", "eps-five"]
        (self.tmp / "picks.json").write_text(json.dumps({"skills": {n: "on" for n in names}, "plugins": ["synth-two@mk"]}))
        self.write("l.md", " ".join(names) + "\n")
        self.commit("add")
        self.assertHit("overlap: commit")

    def test_red_k6_overlap_counted_across_files(self):
        names = ["alpha-one", "beta-two", "gamma-three", "delta-four"]
        (self.tmp / "picks.json").write_text(json.dumps({"skills": {n: "on" for n in names}, "plugins": ["synth-two@mk"]}))
        self.write("scripts/a.py", "# alpha-one beta-two\n")
        self.write("scripts/b.py", "# gamma-three delta-four\n")
        self.commit("split list")
        self.assertHit("overlap: commit")

    def test_red_k6_picks_bad_entries_fail(self):
        (self.tmp / "picks.json").write_text('{"skills": {"ab": "on"}, "plugins": [null]}')
        r = self.scan()
        self.assertEqual(r.returncode, 1)
        self.assertIn("picks file has a bad entry", r.stdout)

    def test_red_ref_name(self):
        self.git("branch", f"wip-{TERM}")
        self.assertHit("refs: refs/heads/wip-")

    def test_red_scanner_error_fails_closed(self):
        fake = self.tmp / "bin" / "gitleaks"
        if fake.exists() or fake.is_symlink():
            fake.unlink()
        fake.write_text("#!/bin/sh\necho broken >&2\nexit 2\n")
        fake.chmod(0o755)
        r = self.assertHit("gitleaks-error: exit 2")
        self.assertNotIn("HIT gitleaks:", r.stdout)

    def test_red_gitleaks_secret(self):
        self.write("cfg.py", "aws = '" + "AKIA" + "Z7Q3XK2M4N6P5R3T" + "'\n")
        self.commit("add")
        self.assertHit("gitleaks: aws-access-token in ")


class TestExportMain(GateRepo):
    def setUp(self):
        super().setUp()
        self.git("branch", "-m", "main", "wip")

    def run_export(self):
        return subprocess.run([sys.executable, str(GATE), "export-main", "--from", "wip", "--message", "first"],
                              cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_red_c2_export_takes_allowlist_only_and_no_parents(self):
        self.write("scripts/a.py", "x = 1\n")
        self.write("STATE.md", "local notes\n")
        self.write("junk/out.txt", "scratch\n")
        self.git("add", "-f", "STATE.md")
        self.commit("more")
        r = self.run_export()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("not public, left out 2: STATE.md, junk/out.txt", r.stdout)
        files = self.git("ls-tree", "-r", "--name-only", "main").stdout.split()
        self.assertEqual(sorted(files), ["README.md", "scripts/a.py"])
        self.assertEqual(self.git("rev-list", "--parents", "-n1", "main").stdout.split()[1:], [])
        self.assertEqual(self.git("rev-list", "--count", "main").stdout.strip(), "1")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "wip")  # worktree untouched

    def test_red_export_refuses_existing_main(self):
        self.git("branch", "main")
        r = self.run_export()
        self.assertEqual(r.returncode, 1)
        self.assertIn("refusing to replace", r.stdout)


class TestExportParent(GateRepo):
    """export-main --parent: the next public commit goes on top of origin's main (no force pushes)."""

    def setUp(self):
        super().setUp()
        self.git("branch", "-m", "main", "wip")
        self.bare = self.tmp / "public.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True, env=self.env)
        self.git("remote", "add", "origin", str(self.bare))
        self.assertEqual(self.export().returncode, 0)  # first export: no parents, origin has no main yet
        self.first = self.git("rev-parse", "main").stdout.strip()
        self.git("push", "-q", "origin", "main:refs/heads/main")
        self.git("update-ref", "-d", "refs/heads/main", self.first)

    def export(self, *extra):
        return subprocess.run([sys.executable, str(GATE), "export-main", "--from", "wip", "--message", "next", *extra],
                              cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_green_parent_mode_makes_one_parent_commit(self):
        self.write("scripts/a.py", "x = 2\n")
        self.write("junk/out.txt", "scratch\n")
        self.commit("more")
        r = self.export("--parent", self.first)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"parent {self.first}", r.stdout)
        self.assertEqual(self.git("rev-list", "--parents", "-n1", "main").stdout.split()[1:], [self.first])
        self.assertEqual(sorted(self.git("ls-tree", "-r", "--name-only", "main").stdout.split()), ["README.md", "scripts/a.py"])
        meta = self.git("show", "-s", "--format=%an|%ae|%cn|%ce", "main").stdout.strip()
        self.assertEqual(meta, f"{NAME}|{EMAIL}|{NAME}|{EMAIL}")
        self.assertEqual(self.scan("main").returncode, 0)  # the full history, first commit included

    def test_red_export_identity_ignores_caller_identity(self):
        # a different identity in the caller's environment must not reach the public commit
        self.write("scripts/a.py", "x = 3\n")
        self.commit("more")
        other = "Someone Else", "someone" + "@example.invalid"
        env = dict(self.env, GIT_AUTHOR_NAME=other[0], GIT_AUTHOR_EMAIL=other[1],
                   GIT_COMMITTER_NAME=other[0], GIT_COMMITTER_EMAIL=other[1])
        r = subprocess.run([sys.executable, str(GATE), "export-main", "--from", "wip", "--message", "next",
                            "--parent", self.first], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        meta = self.git("show", "-s", "--format=%an|%ae|%cn|%ce", "main").stdout.strip()
        self.assertEqual(meta, f"{NAME}|{EMAIL}|{NAME}|{EMAIL}")

    def test_red_no_parent_refused_once_public_main_exists(self):
        r = self.export()
        self.assertEqual(r.returncode, 1)
        self.assertIn("public history only grows", r.stdout)
        self.assertEqual(self.git("rev-parse", "--verify", "--quiet", "main", ok=False).stdout, "")

    def test_red_wrong_parent_refused(self):
        self.write("scripts/a.py", "x = 3\n")
        self.commit("more")
        wip = self.git("rev-parse", "wip").stdout.strip()
        r = self.export("--parent", wip)  # a real commit, but not origin's main
        self.assertEqual(r.returncode, 1)
        self.assertIn("is not origin's main", r.stdout)
        self.assertEqual(self.git("rev-parse", "--verify", "--quiet", "main", ok=False).stdout, "")

    def test_red_parent_history_with_non_public_path_refused(self):
        # origin's main gains a commit whose history holds a non-public file
        self.git("checkout", "-q", "-b", "dirty", self.first)
        self.write("junk/out.txt", "scratch\n")
        self.commit("dirty")
        self.write("scripts/a.py", "x = 4\n")
        self.git("rm", "-q", "junk/out.txt")
        self.commit("clean again")
        dirty = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", "origin", f"{dirty}:refs/heads/main")
        self.git("checkout", "-q", "wip")
        r = self.export("--parent", dirty)
        self.assertEqual(r.returncode, 1)
        self.assertIn("non-public path", r.stdout)
        self.assertEqual(self.git("rev-parse", "--verify", "--quiet", "main", ok=False).stdout, "")

    def test_red_f4_decoy_ref_does_not_pass_as_main(self):
        self.git("checkout", "-q", "--orphan", "decoy")
        self.commit("decoy")
        decoy = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("checkout", "-q", "wip")
        self.git("push", "-q", "origin", f"{decoy}:refs/heads/a/refs/heads/main")  # sorts before refs/heads/main
        self.write("scripts/a.py", "x = 5\n")
        self.commit("more")
        r = self.export("--parent", decoy)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("is not origin's main", r.stdout)
        r = self.export("--parent", self.first)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_red_unchanged_tree_refused(self):
        r = self.export("--parent", self.first)
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing new", r.stdout)


class TestPushPath(GateRepo):
    URL = "https://github.com/Ars-Paulina/Track.git"

    def setUp(self):
        super().setUp()
        hooks = self.repo / "scripts" / "githooks"
        hooks.mkdir(parents=True)
        for f in ("privacy_check.py", "install-hooks.sh", "push.sh"):
            (self.repo / "scripts" / f).write_bytes((SCRIPTS / f).read_bytes())
        (hooks / "pre-push").write_bytes((SCRIPTS / "githooks" / "pre-push").read_bytes())
        for f in ("scripts/install-hooks.sh", "scripts/push.sh", "scripts/githooks/pre-push"):
            os.chmod(self.repo / f, 0o755)
        self.commit("tools")
        self.sha = self.git("rev-parse", "HEAD").stdout.strip()

    def hook(self, stdin, url=None):
        return subprocess.run([str(self.repo / "scripts/githooks/pre-push"), "origin", url or self.URL], input=stdin,
                              cwd=self.repo, env=self.env, capture_output=True, text=True)

    # C1 / R#2 / C7: only refs/heads/main, the exact pushed sha is scanned
    def test_red_c1_non_main_ref_refused(self):
        r = self.hook(f"refs/heads/wip {self.sha} refs/heads/wip {'0' * 40}\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("refused: ref refs/heads/wip", r.stderr)

    def test_red_c1_tag_refused(self):
        r = self.hook(f"refs/tags/v1 {self.sha} refs/tags/v1 {'0' * 40}\n")
        self.assertIn("refused: ref refs/tags/v1", r.stderr)

    def test_red_c1_delete_refused(self):
        r = self.hook(f"(delete) {'0' * 40} refs/heads/main {self.sha}\n")
        self.assertIn("refused: deleting", r.stderr)

    def test_red_c1_wrong_url_refused(self):
        r = self.hook(f"refs/heads/main {self.sha} refs/heads/main {'0' * 40}\n", url="git" + AT + "github.com:Ars-Paulina/Track.git")
        self.assertIn("remote URL must be exactly", r.stderr)

    def test_red_c1_x9_scans_pushed_sha_not_main(self):
        self.git("checkout", "-q", "-b", "side")
        self.write("README.md", f"{TERM}\n")
        self.commit("private")
        bad = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("checkout", "-q", "main")  # main itself stays clean
        r = self.hook(f"refs/heads/side {bad} refs/heads/main {'0' * 40}\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"privacy gate failed on {bad}", r.stderr)

    def test_green_c1_clean_main_push_allowed(self):
        r = self.hook(f"refs/heads/main {self.sha} refs/heads/main {'0' * 40}\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_green_c7_install_hooks_wrapper_keeps_hookspath(self):
        r = subprocess.run(["sh", "scripts/install-hooks.sh"], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        w = (self.repo / ".git/hooks/pre-push").read_text()
        self.assertIn("scripts/githooks/pre-push", w)
        self.assertEqual(self.git("config", "--local", "--get", "core.hooksPath", ok=False).stdout, "")

    # C8: push.sh destination checks before any network call
    def test_red_c8_push_refuses_token_url(self):
        self.git("remote", "add", "origin", "https://x:tok" + AT + "github.com/Ars-Paulina/Track.git")
        r = subprocess.run(["sh", "scripts/push.sh", self.sha], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("origin URL must be exactly", r.stderr)

    def test_green_c8_push_url_check(self):
        self.git("remote", "add", "origin", self.URL)
        env = dict(self.env, PUSH_SH_URL_CHECK_ONLY="1")
        r = subprocess.run(["sh", "scripts/push.sh", self.sha], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def ff_env(self):
        """Point the public URL at a local bare repo for git reads (only this test's git config)."""
        bare = self.tmp / "pub.git"
        if not bare.exists():
            subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, env=self.env)
        return bare, dict(self.env, PUSH_SH_FF_CHECK_ONLY="1", GIT_CONFIG_COUNT="1",
                          GIT_CONFIG_KEY_0=f"url.{bare}.insteadOf", GIT_CONFIG_VALUE_0=self.URL)

    def test_red_push_refuses_non_fast_forward(self):
        bare, env = self.ff_env()
        self.git("push", "-q", str(bare), f"{self.sha}:refs/heads/main")
        self.git("checkout", "-q", "--orphan", "other")  # unrelated history, as a fresh orphan export would be
        self.commit("orphan")
        other = self.git("rev-parse", "HEAD").stdout.strip()
        r = subprocess.run(["sh", "scripts/push.sh", other], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not a fast-forward", r.stderr)
        self.git("checkout", "-q", "main")
        self.write("scripts/more.py", "y = 1\n")
        self.commit("on top")
        ahead = self.git("rev-parse", "HEAD").stdout.strip()
        r = subprocess.run(["sh", "scripts/push.sh", ahead], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fast-forward ok", r.stdout)

    def test_red_f4_push_decoy_ref_does_not_pass_as_main(self):
        bare, env = self.ff_env()
        self.git("push", "-q", str(bare), f"{self.sha}:refs/heads/main")
        self.git("checkout", "-q", "--orphan", "other")
        self.commit("orphan")
        other = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("push", "-q", str(bare), f"{other}:refs/heads/a/refs/heads/main")  # decoy names the orphan
        r = subprocess.run(["sh", "scripts/push.sh", other], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not a fast-forward", r.stderr)

    def test_green_push_first_push_needs_no_parent(self):
        _, env = self.ff_env()
        r = subprocess.run(["sh", "scripts/push.sh", self.sha], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_red_push_never_forces(self):
        text = (SCRIPTS / "push.sh").read_text()
        self.assertNotIn("--force", text)
        self.assertNotIn('"+', text)
        self.assertNotIn(" +$", text)
        self.assertIn("ff_check", text.split("token=")[0])  # checked before the token is fetched

    def test_green_c8_push_uses_real_gh_and_pinned_ref(self):
        text = (SCRIPTS / "push.sh").read_text()
        self.assertIn("GH=/usr/bin/gh", text)
        self.assertIn('"$sha:refs/heads/main"', text)
        self.assertIn("--no-follow-tags", text)
        self.assertNotIn("set -x", text)
        create = [l for l in text.splitlines() if "repo create" in l]
        self.assertTrue(create)
        self.assertFalse([l for l in create if "--push" in l])  # repo created empty, push is separate
        self.assertNotIn("auth switch", text)


class TestRecheck(GateRepo):
    """Re-check round (brief 8): X1-X9, R#1/X4."""

    def sha(self, ref="HEAD"):
        return self.git("rev-parse", ref).stdout.strip()

    # X1: a replace ref must not hide the object that a push would send
    def test_red_x1_replace_ref_cannot_hide_leak(self):
        clean = self.sha()
        self.git("checkout", "-q", "-b", "leak")
        self.write("README.md", f"see {HOMEP}/notes\n")
        self.commit("leak")
        leak = self.sha()
        self.git("checkout", "-q", "main")
        self.git("replace", leak, clean)
        r = self.assertHit("replace: refs/replace/", leak)
        self.assertIn("content: README.md: home-path", r.stdout)

    # X2: extra commit headers (mergetag, gpgsig, encoding) are refused
    def write_commit(self, extra):
        tree = self.git("rev-parse", "HEAD^{tree}").stdout.strip()
        ident = f"{NAME} <{EMAIL}> 1700000000 +0000"
        raw = f"tree {tree}\nparent {self.sha()}\nauthor {ident}\ncommitter {ident}\n{extra}\nclean message\n"
        r = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=self.repo, env=self.env,
                           input=raw, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_red_x2_mergetag_header_refused(self):
        c = self.write_commit(f"mergetag object {self.sha()}\n type commit\n tag v1\n tagger {TERM} <x> 1 +0000\n \n note\n")
        r = self.assertHit("header: commit", c)
        self.assertIn("mergetag", r.stdout)

    def test_red_x2_encoding_header_refused(self):
        c = self.write_commit("encoding ISO-8859-1\n")
        self.assertIn("encoding", self.assertHit("header: commit", c).stdout)

    # X3: the public allowlist and the ignore rules apply to every pushed commit
    def test_red_x3_non_public_path(self):
        self.write("notes/picks.b64", "eyJza2lsbHMiOiB7fX0=\n")
        self.commit("add")
        self.assertHit("allowlist: notes/picks.b64")

    def test_red_x3_ignored_path_in_history_not_index(self):
        self.write("scripts/local_only.py", "x = 1\n")
        self.commit("add")
        self.write(".gitignore", "/scripts/local_only.py\n")
        self.git("rm", "-q", "--cached", "scripts/local_only.py")
        self.commit("untrack")  # index is clean now; the earlier commit still carries the file
        self.assertHit("ignored: scripts/local_only.py")

    # R#1 / X4: owner-added terms are kept, session ids are matched in any case
    def test_red_x4_owner_added_stop_word_is_kept(self):
        self.pat.write_text(self.pat.read_text() + "build\n")
        self.write("README.md", "how to build it\n")
        self.commit("add")
        self.assertHit("content: README.md: personal-term")

    def test_red_x4_uppercase_uuid(self):
        self.write("README.md", f"{UUID.upper()}\n")
        self.commit("add")
        self.assertHit("content: README.md: session-id")

    def test_red_x4_uppercase_prefix_in_code_comment(self):
        self.write("scripts/a.py", f"x = 1  # seen in {UUID[:8].upper()}\n")
        self.commit("add")
        self.assertHit("content: scripts/a.py: session-id")

    def test_red_k3_hex_in_code_string(self):
        self.write("scripts/a.py", "REV = '" + "a1b2" + "c3d4" + "'\n")
        self.commit("add")
        self.assertHit("content: scripts/a.py: session-id")

    def test_red_k3_hex_in_docstring(self):
        self.write("scripts/a.py", 'def f():\n    """Seen in session ' + "c5a4" + "25e1" + '."""\n')
        self.commit("add")
        self.assertHit("content: scripts/a.py: session-id")

    # X5: picks file must hold picks; annotated constants count
    def test_red_x5_empty_picks_file_fails(self):
        (self.tmp / "picks.json").write_text("{}")
        r = self.scan()
        self.assertEqual(r.returncode, 1)
        self.assertIn("picks file has no skills or no plugins", r.stdout)

    def test_red_x5_annotated_constant(self):
        self.write("scripts/k.py", "KEEP_SKILLS: set = {'a'}\n")
        self.commit("add")
        self.assertHit("picks: scripts/k.py: old keep-list constant")

    # X6: gitleaks policy is pinned
    KEY = "AKIA" + "Z7Q3XK2M4N6P5R3T"

    def test_red_x6_gitleaks_allow_comment_ignored(self):
        self.write("scripts/cfg.py", f"aws = '{self.KEY}'  # gitleaks:allow\n")
        self.commit("add")
        self.assertHit("gitleaks: aws-access-token in ")

    def test_red_x6_env_config_ignored(self):
        loose = self.tmp / "loose.toml"
        loose.write_text('title = "loose"\n[[rules]]\nid = "never"\nregex = \'\'\'zzzzzzzzzzzzzzzz\'\'\'\n')
        self.env["GITLEAKS_CONFIG"] = str(loose)
        self.write("scripts/cfg.py", f"aws = '{self.KEY}'\n")
        self.commit("add")
        self.assertHit("gitleaks: aws-access-token in ")

    def test_red_x6_credential_only_in_merge_resolution(self):
        self.git("checkout", "-q", "-b", "side")
        self.write("scripts/s.py", "s = 1\n")
        self.commit("side")
        self.git("checkout", "-q", "main")
        self.write("scripts/m.py", "m = 1\n")
        self.commit("main")
        self.git("merge", "-q", "--no-commit", "side", ok=False)
        self.write("scripts/cfg.py", f"aws = '{self.KEY}'\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "merge")
        r = self.assertHit("gitleaks: aws-access-token in scripts/cfg.py")
        self.assertNotIn(self.KEY, r.stdout)


class TestRound3(GateRepo):
    """Re-check round 2 (brief 9): K2, K4, K5, K7."""
    KEY = "AKIA" + "Z7Q3XK2M4N6P5R3T"

    def tree_commit(self, entries, z=False):
        """A commit whose root tree is built by mktree from `entries` (mode, type, sha, name)."""
        sep = "\x00" if z else "\n"
        text = "".join(f"{m} {t} {o}\t{n}{sep}" for m, t, o, n in entries)
        r = subprocess.run(["git", "mktree", *(["-z"] if z else [])], cwd=self.repo, env=self.env, input=text,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.git("commit-tree", r.stdout.strip(), "-m", "tree").stdout.strip()

    def readme(self):
        return self.git("rev-parse", "HEAD:README.md").stdout.strip()

    def test_red_k2_empty_subtree_named_private(self):
        empty = self.git("hash-object", "-t", "tree", "-w", "/dev/null").stdout.strip()
        c = self.tree_commit([("100644", "blob", self.readme(), "README.md"), ("040000", "tree", empty, TERM)])
        r = self.assertHit("allowlist: ", c)
        self.assertIn("personal-term", r.stdout)

    def test_red_k2_trailing_newline_path_not_public(self):
        c = self.tree_commit([("100644", "blob", self.readme(), "README.md\n")], z=True)
        self.assertHit("allowlist: ", c)

    def test_red_k5_each_path_of_a_blob_is_scanned(self):
        self.write("scripts/a.py", f"aws = '{self.KEY}'\n")
        self.write("scripts/b.py", f"aws = '{self.KEY}'\n")  # same blob, second path
        self.commit("add")
        r = self.assertHit("gitleaks: aws-access-token in scripts/a.py")
        self.assertIn("gitleaks: aws-access-token in scripts/b.py", r.stdout)

    def test_red_k7_short_term_redacted(self):
        t = "Qx" + "zv"
        self.pat.write_text(self.pat.read_text() + t + "\n")
        self.write("README.md", "clean\n")
        self.commit(f"note {t}")
        r = self.assertHit("message: commit")
        self.assertNotIn(t.lower(), r.stdout.lower())

    def test_red_k7_gitleaks_file_name_redacted(self):
        self.write(f"scripts/{TERM}.py", f"aws = '{self.KEY}'\n")
        self.commit("add")
        r = self.assertHit("gitleaks: aws-access-token in scripts/")
        self.assertNotIn(TERM, r.stdout)

    def test_red_k7_export_main_paths_redacted(self):
        self.git("branch", "-m", "main", "wip")
        self.write(f"notes/{TERM}.md", "x\n")
        self.commit("more")
        r = subprocess.run([sys.executable, str(GATE), "export-main", "--from", "wip", "--message", "m"],
                           cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("left out", r.stdout)
        self.assertNotIn(TERM, r.stdout)

    def test_red_k4_push_urls_unreadable_fails(self):
        for f in ("privacy_check.py", "push.sh"):
            (self.repo / "scripts").mkdir(exist_ok=True)
            (self.repo / "scripts" / f).write_bytes((SCRIPTS / f).read_bytes())
        self.commit("tools")
        self.git("remote", "add", "origin", "https://github.com/Ars-Paulina/Track.git")
        shim = self.tmp / "shim"
        shim.mkdir()
        real = shutil.which("git")
        (shim / "git").write_text(f'''#!/bin/sh
case "$*" in *"get-url --push --all"*) exit 3 ;; esac
exec {real} "$@"
''')
        (shim / "git").chmod(0o755)
        env = dict(self.env, PATH=f"{shim}:{self.env['PATH']}", PUSH_SH_URL_CHECK_ONLY="1")
        r = subprocess.run(["sh", "scripts/push.sh", "HEAD"], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("could not read origin push URLs", r.stderr)


class TestRound4(GateRepo):
    """Re-check round 3 (brief 11): K2 file-to-folder change, Q3 three-character picks."""

    def test_red_k2_file_then_folder_same_path(self):
        """A FILE named `scripts` in an older commit stays checked after a later commit makes it a folder."""
        self.write("scripts", "note 48213.55\n")
        self.commit("file")
        self.git("rm", "-q", "scripts")
        self.write("scripts/a.py", "x = 1\n")
        self.commit("folder")
        self.assertHit("allowlist: scripts: not one of the public plugin files")

    def test_red_q3_three_char_pick_counted_in_overlap(self):
        names = ["alpha-one", "beta-two", "gamma-three", "x" + "yq"]
        (self.tmp / "picks.json").write_text(json.dumps({"skills": {n: "on" for n in names}, "plugins": ["synth-two@mk"]}))
        self.write("README.md", " ".join(names) + "\n")
        self.commit("add")
        self.assertHit("overlap: commit")


class TestBuildPatterns(unittest.TestCase):
    """K1 / R#1: build-patterns never derives exclusions from a tree; only the owner's stoplist file excludes."""

    NAMES = ("zorb" + "lix", "Q" + "XZ", "wal" + "rus")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        home = self.tmp / "home"
        # synthetic names only: a dashed name, a short acronym, a dictionary word, generic words
        for d in ("Projects/" + "zorb" + "lix-kiosk", "Projects/" + "Q" + "XZ", "Projects/" + "wal" + "rus", "Projects/build",
                  "Projects/" + "Big_" + "Quokka.site", "Projects/my-site.json"):
            (home / d).mkdir(parents=True)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.stop = self.data / "privacy-stoplist.txt"
        self.stop.write_text("# reviewed stop words\nbuild\njson\n")
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        bindir = self.tmp / "bin"
        bindir.mkdir()
        if GITLEAKS:
            (bindir / "gitleaks").symlink_to(GITLEAKS)
        (self.tmp / "picks.json").write_text('{"skills": {"synth-one": "on"}, "plugins": ["synth-two@mk"]}')
        self.env = base_env()
        self.env.update(HOME=str(home), USER="u" + "ser9", TRACK_DATA_DIR=str(self.data),
                        PRIVACY_PICKS=str(self.tmp / "picks.json"), PATH=f"{bindir}:{os.environ['PATH']}",
                        GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME=NAME,
                        GIT_AUTHOR_EMAIL=EMAIL, GIT_COMMITTER_NAME=NAME, GIT_COMMITTER_EMAIL=EMAIL)
        run = lambda *a: subprocess.run(["git", *a], cwd=self.repo, env=self.env, capture_output=True, check=True)
        run("init", "-q", "-b", "main")
        # the candidate tree already holds the private names (the reviewer's probe)
        (self.repo / "README.md").write_text("how to build it, see site.json; " + " ".join(self.NAMES) + "\n")
        run("add", "-A")
        run("commit", "-q", "-m", "start")
        self.out = self.tmp / "pat.txt"
        self.terms = self.build()

    def build(self, *extra):
        r = subprocess.run([sys.executable, str(GATE), "build-patterns", "--out", str(self.out), *extra],
                           cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.last = r.stdout
        return {t.lower() for t in self.out.read_text().split("\n") if t and not t.startswith("#")}

    def test_red_k1_names_used_in_candidate_tree_stay_terms(self):
        for n in self.NAMES:
            self.assertIn(n.lower(), self.terms)
        self.assertIn("quo" + "kka", self.terms)  # a part of a folder name

    def test_red_k1_rebuilt_patterns_still_fail_the_candidate(self):
        r = subprocess.run([sys.executable, str(GATE), "scan", "--commit", "main"], cwd=self.repo,
                           env=dict(self.env, PRIVACY_PATTERNS=str(self.out)), capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(r.stdout.count("HIT content: README.md: personal-term"), 3)

    def test_green_k1_only_the_stoplist_file_excludes(self):
        self.assertNotIn("build", self.terms)
        self.assertNotIn("json", self.terms)

    def test_red_k1_approve_stop_appends_and_prints(self):
        terms = self.build("--approve-stop", "wal" + "rus")
        self.assertIn("approved stop term: " + "wal" + "rus", self.last)
        self.assertIn("wal" + "rus", self.stop.read_text().split("\n"))
        self.assertEqual(oct(self.stop.stat().st_mode & 0o777), "0o600")
        self.assertNotIn("wal" + "rus", terms)

    def test_red_k1_public_ref_option_is_gone(self):
        r = subprocess.run([sys.executable, str(GATE), "build-patterns", "--out", str(self.out), "--public-ref",
                            "main"], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class TestPushScript(GateRepo):
    URL = "https://github.com/Ars-Paulina/Track.git"

    def setUp(self):
        super().setUp()
        for f in ("privacy_check.py", "push.sh"):
            (self.repo / "scripts").mkdir(exist_ok=True)
            (self.repo / "scripts" / f).write_bytes((SCRIPTS / f).read_bytes())
        self.commit("tools")

    def push(self, *args, **extra):
        return subprocess.run(["sh", "scripts/push.sh", *args], cwd=self.repo, env=dict(self.env, **extra),
                              capture_output=True, text=True)

    def test_red_x7_push_url_checked_too(self):
        self.git("remote", "add", "origin", self.URL)
        self.git("remote", "set-url", "--push", "origin", "https://github.com/someone-else/Track.git")
        r = self.push("HEAD", PUSH_SH_URL_CHECK_ONLY="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("push URL must be exactly", r.stderr)

    def test_red_x7_create_adds_remote_only_after_gate(self):
        self.write("README.md", f"{TERM}\n")
        self.commit("leak")
        r = self.push("--create", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn("privacy gate failed", r.stderr)
        self.assertEqual(self.git("remote").stdout.strip(), "")

    def test_green_x8_no_trace_and_pinned_credential(self):
        text = (SCRIPTS / "push.sh").read_text()
        self.assertLess(text.index("set +x"), text.index("auth token"))
        self.assertNotIn("credential fill", text)
        self.assertIn("-c credential.helper= ", text)  # clears every configured helper for this push
        self.assertIn("unset PUSH_TOKEN", (SCRIPTS / "githooks" / "pre-push").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=1)
