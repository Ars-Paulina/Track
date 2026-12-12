#!/usr/bin/env python3
"""privacy_check.py - the gate every public push of this repo goes through.

  scan --commit SHA        scan everything reachable from SHA (exit 0 clean, 1 hit or error)
  build-patterns [--out F] write the personal-terms file from this machine (never committed)
  export-main --from REF [--parent SHA]
                           build `main` from an allowlist of public paths: with no parent only for the
                           first export (no public main yet); afterwards on top of the public main SHA

What `scan` checks, for every commit reachable from SHA (the exact commit being pushed):
  replace    any refs/replace/* ref fails; every git call runs with --no-replace-objects
  identity   author and committer name/email equal the expected public identity, exactly
  header     a commit header other than tree/parent/author/committer (mergetag, gpgsig, encoding, ...)
  message    the raw commit message, through the detectors below
  path       every path in every tree, through the detectors
  allowlist  every file path must be one of the PUBLIC plugin files, every folder one of PUBLIC_DIRS
  content    every blob in every tree (so history-only files and merges count), through the detectors
  binary     any blob with a NUL byte: this repo ships text only
  ignored    a path in any scanned commit that .gitignore excludes, or one of the local-only docs
  picks      a picks export (JSON with skills+plugins) or the old keep-list constants
  overlap    a commit whose files together name several of the owner's real picks (local picks.json)
  refs       ref names in this repo, through the detectors
  gitleaks   `gitleaks dir` over every scanned blob and message, built-in default policy pinned,
             `gitleaks:allow` and .gitleaksignore ignored; any finding or error fails

Detectors: literal personal terms (case-insensitive, word edges = any non-letter/digit, escaped, so
`a+b` is literal and `Name_suffix` still hits) and generic regex classes (home paths, any email but
the public noreply, session ids: a UUID, or a bare 8-hex id with a digit and a letter, anywhere in any
file, code included). Allowed terms are removed from the term list before matching; hit lines are never
filtered. Findings print a private value only as its first 2 characters and its length. Any scanner
error is a failure, never a pass.

Patterns file: $PRIVACY_PATTERNS, else <track data dir>/privacy-patterns.txt. Missing = exit 1.
Every term in it is used as written; the owner's stoplist file applies only when build-patterns writes it.
"""
import argparse, json, os, re, shutil, socket, subprocess, sys, tempfile
from pathlib import Path

IDENTITY = ("Ars-Paulina", "229995162+Ars-Paulina@users.noreply.github.com")
ALLOWED_TERMS = {t.lower() for t in IDENTITY} | {"ars-paulina"}
# Generic classes. Literal fragments ([a], [r], [e]) keep this file from matching itself.
REGEX_RULES = [
    ("home-path", re.compile(r"/hom[e]/[a-z]")),
    ("home-path", re.compile(r"/Use[r]s/[A-Za-z]")),
    ("session-id", re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])", re.I)),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")),
]
# A bare 8-hex id (session-id prefix). Needs a digit and a letter, so plain numbers and words don't hit.
HEX8 = re.compile(r"(?<![0-9A-Za-z])(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{8}(?![0-9A-Za-z])", re.I)
HEADERS_OK = {"tree", "parent", "author", "committer"}
GITLEAKS_POLICY = "[extend]\nuseDefault = true\n"  # gitleaks' own default rules, no allowlist added here
EMAIL_OK = {IDENTITY[1].lower()}
LOCAL_ONLY = {"STATE.md", "ROADMAP.md", "ARCHITECTURE.md", "RESEARCH.md", "CHANGELOG.md", "DECISIONS.md",
              "CLAUDE.md", ".ignore", ".track.lock"}
LOCAL_ONLY_DIRS = (".claude/", "graft/")
OLD_CONSTANTS = re.compile(r"^\s*(KEEP_SKILLS|KEEP_PLUGINS|CORE_ON)\s*[:=]", re.M)  # a definition, not a mention
OVERLAP_MAX = 3  # a blob may name at most this many of the owner's real picks
# Public files of the plugin; export-main takes these and nothing else. Matched with fullmatch.
PUBLIC = re.compile(r"^(\.gitignore|README\.md|LICENSE|\.claude-plugin/(plugin|marketplace)\.json"
                    r"|skills/track/[^/]+\.md|skills/track/templates/[^/]+\.(md|html)"
                    r"|scripts/[^/]+\.(py|sh)|scripts/githooks/pre-push|hooks/[^/]+\.(js|json))")
# The folders those files live in: the only tree entries a scanned commit may hold.
PUBLIC_DIRS = {".claude-plugin", "hooks", "scripts", "scripts/githooks", "skills", "skills/track",
               "skills/track/templates"}


class Fail(Exception):
    pass


# git's own --no-replace-objects flag replaces a GIT_NO_REPLACE_OBJECTS copy of the whole environment:
# the child inherits the environment as it is, and this script never copies or walks it.
GIT = ("git", "--no-replace-objects")


def git(*args, input=None, check=True, raw=False):
    r = subprocess.run([*GIT, *args], input=input, capture_output=True)
    if check and r.returncode != 0:
        raise Fail(f"git {' '.join(args[:3])}: exit {r.returncode}: {r.stderr.decode(errors='replace')[-300:]}")
    return r.stdout if raw else r.stdout.decode(errors="replace")


def data_dir():
    d = os.environ.get("TRACK_DATA_DIR")
    if d:
        return Path(d)
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "track"


def patterns_path():
    return Path(os.environ.get("PRIVACY_PATTERNS") or data_dir() / "privacy-patterns.txt")


def load_terms():
    p = patterns_path()
    if not p.is_file():
        raise Fail(f"patterns file missing: {p} (run: privacy_check.py build-patterns); refusing to pass")
    terms = []
    for line in p.read_text().splitlines():
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        if len(t) < 3:
            raise Fail(f"patterns file {p}: term {t!r} shorter than 3 chars; refusing to pass")
        if t.lower() not in ALLOWED_TERMS:  # owner-added stop words are kept
            terms.append(t)
    if not terms:
        raise Fail(f"patterns file {p} has no terms; refusing to pass")
    return terms


def term_rule(terms):
    alts = "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{alts})(?![A-Za-z0-9])", re.I)


def detect(text, terms_re):
    """(rule, matched value) pairs. The value is cut short so the report never prints much private text."""
    hits = [("personal-term", m.group(0)) for m in terms_re.finditer(text)]
    for name, rx in REGEX_RULES:
        for m in rx.finditer(text):
            if name == "email" and m.group(0).lower() in EMAIL_OK:
                continue
            hits.append((name, m.group(0)))
    # Full text of every file, code included: a session-id prefix can sit in a string or a docstring.
    hits += [("session-id", m.group(0)) for m in HEX8.finditer(text)]
    return hits


def redact(text, terms_re):
    """`text` with every detector hit cut short, for paths and ref names in the report."""
    for _, v in sorted(set(detect(text, terms_re)), key=lambda h: -len(h[1])):
        text = text.replace(v, short(v))
    return text


def short(v):
    """A private value as its first 2 characters and its length, whatever its length."""
    return f"{v[:2]}…({len(v)})"


def real_pick_names():
    p = Path(os.environ.get("PRIVACY_PICKS") or data_dir() / "picks.json")
    try:
        d = json.loads(p.read_text())
        skills, plugins = d.get("skills"), d.get("plugins")
    except (OSError, ValueError, AttributeError, TypeError) as e:
        raise Fail(f"picks file missing or unreadable ({p}): {type(e).__name__}; the overlap check needs it")
    if not (isinstance(skills, dict) and skills and isinstance(plugins, list) and plugins):
        raise Fail(f"picks file has no skills or no plugins ({p}); the overlap check needs real picks")
    names = list(skills) + list(plugins)
    if any(not isinstance(n, str) or len(n) < 3 for n in names):
        raise Fail(f"picks file has a bad entry ({p}): every skill and plugin must be a name of 3+ characters")
    return set(names)


def commit_headers(raw):
    """Header names of a raw commit object (continuation lines belong to the header above)."""
    head = raw.split("\n\n", 1)[0]
    return [line.split(" ", 1)[0] for line in head.split("\n") if line and not line.startswith(" ")]


def ignored_paths(paths):
    """Paths the repo's .gitignore rules exclude, checked by name (not by what the index holds)."""
    if not paths:
        return []
    r = subprocess.run([*GIT, "check-ignore", "--no-index", "-z", "--stdin"], input="\x00".join(paths).encode(),
                       capture_output=True)
    if r.returncode not in (0, 1):
        raise Fail(f"git check-ignore: exit {r.returncode}: {r.stderr.decode(errors='replace')[-300:]}")
    return [p for p in r.stdout.decode(errors="replace").split("\x00") if p]


def gitleaks(blobs, messages, terms_re):
    """Run gitleaks on every (path, blob) pair and every message as plain files, with the pinned built-in
    policy. A finding is `gitleaks: <rule> in <path>`; a CLI failure is `gitleaks-error`, never a pass."""
    exe = shutil.which("gitleaks")
    if not exe:
        raise Fail("gitleaks not found on PATH")
    with tempfile.TemporaryDirectory() as td:
        root, empty = Path(td) / "scan", Path(td) / "noignore"
        root.mkdir(); empty.mkdir()
        cfg = Path(td) / "policy.toml"
        cfg.write_text(GITLEAKS_POLICY)
        where = {}
        for i, (data, path) in enumerate(blobs):
            f = root / "b" / str(i) / path  # keep the name: some rules depend on it
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
            where[str(f)] = path
        for c, msg in messages:
            f = root / "m" / f"{c}.txt"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(msg)
            where[str(f)] = f"message of commit {c[:12]}"
        report = Path(td) / "report.json"
        # the two variables gitleaks reads for its config are unset so only --config applies;
        # the rest of the environment passes through unread
        r = subprocess.run(["env", "-u", "GITLEAKS_CONFIG", "-u", "GITLEAKS_CONFIG_TOML", exe, "dir", str(root), "--config", str(cfg), "--ignore-gitleaks-allow",
                            "--gitleaks-ignore-path", str(empty), "--no-banner", "--redact", "--exit-code", "3",
                            "--report-format", "json", "--report-path", str(report)],
                           capture_output=True, text=True)
        try:
            leaks = json.loads(report.read_text()) if r.returncode in (0, 3) else None
        except (OSError, ValueError):
            leaks = None
    if not isinstance(leaks, list) or (r.returncode == 3) != bool(leaks):
        err = redact((r.stdout + r.stderr).replace(str(root), "<scan>").strip()[-300:], terms_re)
        return [f"gitleaks-error: exit {r.returncode}: {err}"]
    out = []
    for leak in leaks:
        f = str(leak.get("File", ""))
        path = where.get(f) or where.get(str(Path(f).resolve())) or "<unknown file>"
        out.append(f"gitleaks: {leak.get('RuleID', '<no rule id>')} in {redact(path, terms_re)}")
    return sorted(out)


def entry_problem(path, kind):
    """Why a tree entry may not be public (a short reason), or None. The allowlist rules of `scan`."""
    if kind not in ("tree", "blob"):
        return f"{kind} entries are not allowed"
    if kind == "tree":
        return None if path in PUBLIC_DIRS else "not a folder of the public plugin files"
    if not PUBLIC.fullmatch(path):
        return "not one of the public plugin files"
    name = path.rsplit("/", 1)[-1]
    if name in LOCAL_ONLY and "/" not in path or path.startswith(LOCAL_ONLY_DIRS):
        return "a local-only file"
    return None


def history_problems(sha):
    """(commit, path, reason) for every entry, in every commit reachable from `sha`, that the allowlist refuses."""
    out, seen = [], set()
    for c in git("rev-list", sha).split():
        for entry in git("ls-tree", "-r", "-t", "-z", "--full-tree", c).split("\x00"):
            if not entry:
                continue
            info, path = entry.split("\t", 1)
            kind = info.split()[1]
            if (path, kind) in seen:
                continue
            seen.add((path, kind))
            why = entry_problem(path, kind)
            if why:
                out.append((c, path, why))
    return out


def scan(commit):
    """List of finding strings for everything reachable from `commit`."""
    terms_re = term_rule(load_terms())
    picks = set(real_pick_names())  # every validated name (3+ characters) counts toward the overlap
    out = []
    out += [f"replace: {ref}: replace refs are not allowed (they can hide what a push sends)"
            for ref in git("for-each-ref", "--format=%(refname)", "refs/replace/").split()]
    sha = git("rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    commits = git("rev-list", sha).split()
    if not commits:
        raise Fail("no commits to scan")
    blobs, messages, paths, pairs, commit_blobs, seen = {}, [], set(), set(), {}, set()
    for c in commits:
        meta = git("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce", c).strip().split("\x00")
        if (meta[0], meta[1]) != IDENTITY or (meta[2], meta[3]) != IDENTITY:
            out.append(f"identity: commit {c[:12]} author/committer is not the public identity")
        raw = git("cat-file", "commit", c)
        bad = sorted(set(commit_headers(raw)) - HEADERS_OK)
        if bad:
            out.append(f"header: commit {c[:12]}: header(s) {', '.join(bad)} not allowed")
        msg = raw.split("\n\n", 1)[-1]
        messages.append((c, msg))
        out += [f"message: commit {c[:12]}: {r} {short(v)}" for r, v in detect(msg, terms_re)]
        commit_blobs[c] = set()
        for entry in git("ls-tree", "-r", "-t", "-z", "--full-tree", c).split("\x00"):
            if not entry:
                continue
            info, path = entry.split("\t", 1)
            _, kind, obj = info.split()
            if kind == "blob":
                commit_blobs[c].add(obj)
                pairs.add((obj, path))
                blobs.setdefault(obj, path)
            # Checked once per (path, kind): the same path can be a file in one commit and a folder in another,
            # and each kind has its own allowlist rule.
            if (path, kind) in seen:
                continue
            seen.add((path, kind))
            shown = redact(path, terms_re)
            why = entry_problem(path, kind)
            if kind not in ("tree", "blob"):
                out.append(f"path: {shown}: {why}")
                continue
            if path not in paths:
                paths.add(path)
                out += [f"path: {shown}: {r} {short(v)}" for r, v in detect(path, terms_re)]
            if kind == "tree":
                if why:
                    out.append(f"allowlist: {shown}/: {why}")
                continue
            if why == "not one of the public plugin files":
                out.append(f"allowlist: {shown}: {why}")
            name = path.rsplit("/", 1)[-1]
            if name in LOCAL_ONLY and "/" not in path or path.startswith(LOCAL_ONLY_DIRS):
                out.append(f"ignored: {shown} is a local-only file")
    datas, named_by = {}, {}
    for obj, path in blobs.items():
        data = git("cat-file", "blob", obj, raw=True)
        datas[obj] = data
        path = redact(path, terms_re)
        if b"\x00" in data:
            out.append(f"binary: {path}: binary content is not allowed")
            continue
        text = data.decode("utf-8", errors="replace")
        out += [f"content: {path}: {r} {short(v)}" for r, v in detect(text, terms_re)]
        if OLD_CONSTANTS.search(text):
            out.append(f"picks: {path}: old keep-list constant name")
        try:
            j = json.loads(text)
            if isinstance(j, dict) and "skills" in j and "plugins" in j:
                out.append(f"picks: {path}: looks like a picks export")
        except ValueError:
            pass
        named_by[obj] = {n for n in picks if re.search(rf"(?<![A-Za-z0-9@:_-]){re.escape(n)}(?![A-Za-z0-9@_-])", text)}
    for c, objs in commit_blobs.items():  # a list split across several files still counts
        named = set().union(*(named_by.get(o, set()) for o in objs))
        if len(named) > OVERLAP_MAX:
            out.append(f"overlap: commit {c[:12]}: its files name {len(named)} of the owner's real picks "
                       f"(max {OVERLAP_MAX})")
    out += [f"ignored: {redact(p, terms_re)} is in a pushed commit but gitignored"
            for p in ignored_paths(sorted(paths))]
    for ref in git("for-each-ref", "--format=%(refname)").split():
        out += [f"refs: {redact(ref, terms_re)}: {r} {short(v)}" for r, v in detect(ref, terms_re)]
    out += gitleaks([(datas[o], p) for o, p in sorted(pairs)], messages, terms_re)
    return out


def cmd_scan(a):
    try:
        findings = scan(a.commit)
    except Fail as e:
        print(f"privacy-check: ERROR {e}")
        print("privacy-check: FAIL (error)")
        return 1
    for f in findings:
        print(f"privacy-check: HIT {f}")
    print(f"privacy-check: {'FAIL' if findings else 'PASS'} ({len(findings)} findings, commit {a.commit})")
    return 1 if findings else 0


def dict_words():
    try:
        return {w.strip().lower() for w in open("/usr/share/dict/words", errors="replace")}
    except OSError:
        return set()


def stoplist_path():
    return data_dir() / "privacy-stoplist.txt"


def read_stoplist():
    try:
        return [t.strip() for t in stoplist_path().read_text().splitlines() if t.strip() and not t.startswith("#")]
    except OSError:
        return []


def write_private(path, text):
    """Write a local-only file that is owner-readable from the start."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def cmd_build_patterns(a):
    """Personal terms from this machine: user, home, host, emails, gh logins, every folder name under
    ~/Projects (3 deep) and ~/Documents (2 deep) and track's folders, plus their -_. parts that are 3+
    characters and not dictionary words. The only exclusions are the owner's stoplist file
    (<data dir>/privacy-stoplist.txt). Nothing here reads a git tree, so a candidate commit can never
    remove its own terms. --approve-stop NAME adds NAME to the stoplist (an explicit owner decision)."""
    stop = read_stoplist()
    for n in a.approve_stop or []:
        n = n.strip()
        if len(n) < 3 or "\n" in n:
            raise Fail(f"--approve-stop {n!r}: need one name of 3+ characters")
        if n.lower() not in {t.lower() for t in stop}:
            stop.append(n)
            print(f"privacy-check: approved stop term: {n}")
    if a.approve_stop:
        write_private(stoplist_path(), "# stop words approved by the owner; build-patterns never adds to this\n"
                      + "".join(t + "\n" for t in stop))
    home = Path.home()
    terms = {os.environ.get("USER", ""), str(home), socket.gethostname()}
    email = git("config", "--global", "user.email", check=False).strip()
    if email:
        terms.add(email)
    hosts = Path(os.environ.get("GH_CONFIG_DIR") or home / ".config" / "gh") / "hosts.yml"
    if hosts.exists():
        htext = hosts.read_text()
        terms |= set(re.findall(r"^\s{8}([A-Za-z0-9-]+):\s*$", htext, re.M))
        terms |= set(re.findall(r"^\s+user:\s*(\S+)", htext, re.M))
    words = dict_words()
    names = set()
    for root, depth in ((home / "Projects", 3), (home / "Documents", 2)):
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            rel = p.relative_to(root).parts
            if len(rel) > depth or any(x.startswith(".") or x == "node_modules" for x in rel) or not p.is_dir():
                continue
            names.add(p.name)
    try:
        names |= {Path(x).name for x in json.loads((data_dir() / "folders.json").read_text()).get("folders", [])}
    except (OSError, ValueError):
        pass
    for n in names:
        terms.add(n)
        terms |= {part for part in re.split(r"[-_. ]+", n) if len(part) >= 3 and part.lower() not in words}
    stopped = {t.lower() for t in stop}
    kept = sorted({t for t in terms if t and len(t) >= 3 and t.lower() not in ALLOWED_TERMS
                   and t.lower() not in stopped}, key=str.lower)
    short_skipped = sum(1 for t in terms if t and len(t) < 3)
    out = Path(a.out) if a.out else patterns_path()
    write_private(out, "# personal terms for privacy_check.py; local only, never commit\n"
                  + "".join(t + "\n" for t in kept))
    print(f"privacy-check: wrote {out} ({len(kept)} terms; {len(stop)} stop words from {stoplist_path()}; "
          f"{short_skipped} names under 3 chars skipped)")
    return 0


def public_main():
    """The sha of refs/heads/main on origin ("" when origin has no main yet), read with ls-remote (read-only).
    None when there is no origin remote. A failed read is an error, never "no main"."""
    if git("remote", "get-url", "origin", check=False).strip() == "":
        return None
    for line in git("ls-remote", "origin", "refs/heads/main").splitlines():  # the pattern also matches */refs/heads/main
        parts = line.split("\t")
        if len(parts) == 2 and parts[1] == "refs/heads/main":
            return parts[0]
    return ""


def cmd_export_main(a):
    """`main` from the public paths of REF, built in a temp index: the working tree and REF are untouched.
    No --parent: an orphan commit, only while origin has no main. --parent SHA: one commit on top of SHA,
    which must be origin's main and have only allowlisted paths in its whole history."""
    if git("rev-parse", "--verify", "--quiet", "refs/heads/main", check=False).strip():
        print("export-main: refs/heads/main exists; refusing to replace it")
        return 1
    remote = public_main()
    parent = None
    if a.parent:
        parent = git("rev-parse", "--verify", f"{a.parent}^{{commit}}").strip()
        if not remote or parent != remote:
            print(f"export-main: --parent {parent[:12]} is not origin's main ({(remote or 'none')[:12]}); refusing")
            return 1
        bad = history_problems(parent)
        if bad:
            print(f"export-main: the parent's history has {len(bad)} non-public path(s); refusing")
            return 1
    elif remote:
        print(f"export-main: origin already has a main ({remote[:12]}); public history only grows: "
              f"use --parent {remote[:12]}")
        return 1
    src = git("rev-parse", "--verify", f"{a.ref}^{{commit}}").strip()
    rows = [e for e in git("ls-tree", "-r", "-z", "--full-tree", src).split("\x00") if e]
    keep, drop = [], []
    for e in rows:
        info, path = e.split("\t", 1)
        (keep if PUBLIC.fullmatch(path) and info.split()[1] == "blob" else drop).append((info, path))
    if drop:
        try:
            terms_re = term_rule(load_terms())
            shown = ", ".join(redact(p, terms_re) for _, p in drop)
        except Fail:
            shown = "(names hidden: no patterns file to redact them with)"
        print(f"export-main: not public, left out {len(drop)}: {shown}")
    idx = Path(git("rev-parse", "--git-dir").strip()).resolve() / "export-main.index"
    # `env NAME=value git ...` sets the one variable git needs and passes the rest through unread
    with_idx = ("env", f"GIT_INDEX_FILE={idx}", "git")
    try:
        subprocess.run([*with_idx, "read-tree", "--empty"], check=True)
        for info, path in keep:
            mode, _, obj = info.split()
            subprocess.run([*with_idx, "update-index", "--add", "--cacheinfo", f"{mode},{obj},{path}"], check=True)
        tree = subprocess.run([*with_idx, "write-tree"], check=True, capture_output=True, text=True).stdout.strip()
    finally:
        idx.unlink(missing_ok=True)
    with_id = ("env", f"GIT_AUTHOR_NAME={IDENTITY[0]}", f"GIT_AUTHOR_EMAIL={IDENTITY[1]}",
               f"GIT_COMMITTER_NAME={IDENTITY[0]}", f"GIT_COMMITTER_EMAIL={IDENTITY[1]}", "git")
    if parent and git("rev-parse", f"{parent}^{{tree}}").strip() == tree:
        print("export-main: nothing new: the public files equal the parent's; refusing")
        return 1
    commit = subprocess.run([*with_id, "commit-tree", tree, *(["-p", parent] if parent else []), "-m", a.message],
                            check=True, capture_output=True, text=True).stdout.strip()
    if git("rev-list", "--parents", "-n1", commit).split()[1:] != ([parent] if parent else []):
        print("export-main: commit parents are not as asked; refusing")
        return 1
    git("update-ref", "refs/heads/main", commit, "")
    print(f"export-main: main = {commit} ({len(keep)} files, "
          + (f"parent {parent})" if parent else "no parents)"))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="privacy_check.py")
    sp = ap.add_subparsers(dest="verb", required=True)
    p = sp.add_parser("scan"); p.add_argument("--commit", required=True); p.set_defaults(fn=cmd_scan)
    p = sp.add_parser("build-patterns"); p.add_argument("--out")
    p.add_argument("--approve-stop", action="append", metavar="NAME"); p.set_defaults(fn=cmd_build_patterns)
    p = sp.add_parser("export-main"); p.add_argument("--from", dest="ref", required=True)
    p.add_argument("--message", default="track plugin")
    p.add_argument("--parent", help="origin's current main: the new commit goes on top of it")
    p.set_defaults(fn=cmd_export_main)
    a = ap.parse_args()
    try:
        sys.exit(a.fn(a))
    except Fail as e:
        print(f"privacy-check: ERROR {e}")
        sys.exit(1)
    except Exception as e:  # any crash is a failure, never a pass
        print(f"privacy-check: ERROR {type(e).__name__}: {str(e)[:300]}")
        sys.exit(1)


if __name__ == "__main__":
    main()
