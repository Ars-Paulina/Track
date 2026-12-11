#!/usr/bin/env node
"use strict";
/**
 * track-session-end.js — SessionEnd hook of the track plugin.
 *
 * When a session ends in a folder that has /track docs (STATE.md with the
 * track:v1 marker) and hooks are on there, spawn a detached worker
 * (track.py session-end) that refreshes the docs with a no-tools Haiku call.
 * /track init leaves hooks on, so this also fires in init'ed folders.
 * Older init'ed folders may still have hooks off; /pause and /track update
 * cover those.
 *
 * No model call here, detached spawn, always exit 0, errors logged to
 * logs/track.log in the Claude config dir.
 *
 * Seams (tests only): TRACK_HOOK_NO_SPAWN=1 logs instead of spawning;
 * TRACK_MIN_TRANSCRIPT_BYTES moves the tiny-session gate.
 */

// The worker's own claude -p child ends with SessionEnd too: bail before anything else.
if (process.env.TRACK_CHILD === "1") process.exit(0);

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");

const HOME = process.env.HOME || os.homedir();
const CONFIG_DIR = process.env.CLAUDE_CONFIG_DIR || path.join(HOME, ".claude");
const LOG = path.join(CONFIG_DIR, "logs", "track.log");
const TRACK_PY = path.join(__dirname, "..", "scripts", "track.py"); // bundled next to this hook
// Same data-dir rule as track.py data_dir() and write-shim.js.
const DATA_DIR = process.env.TRACK_DATA_DIR || path.join(CONFIG_DIR, "track");

/** True only when the user picked the session-end writer (picks.json session_end_writer: true). */
function writerPicked() {
  try {
    return JSON.parse(fs.readFileSync(path.join(DATA_DIR, "picks.json"), "utf8")).session_end_writer === true;
  } catch (_e) {
    return false; // no picks (not configured) or unreadable: do nothing
  }
}
const MIN_BYTES = parseInt(process.env.TRACK_MIN_TRANSCRIPT_BYTES, 10) || 4096;
const SESSION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const MARKER = "<!-- track:v1 -->";

function log(msg) {
  try {
    fs.mkdirSync(path.dirname(LOG), { recursive: true });
    fs.appendFileSync(LOG, new Date().toISOString() + " hook " + msg + "\n");
  } catch (_e) { /* a broken log must not break session close */ }
}

// Headless parents (claude -p) are skipped; /proc failure (no /proc, e.g. macOS) = interactive.
function isHeadlessSession() {
  try {
    let cur = process.ppid;
    for (let hop = 0; hop < 5; hop++) {
      if (!cur || cur <= 1) return false;
      const argv = fs.readFileSync("/proc/" + cur + "/cmdline").toString("utf8").split("\0").filter(Boolean);
      if (path.basename(argv[0] || "") === "claude") return argv.slice(1).some((a) => a === "-p" || a === "--print");
      const stat = fs.readFileSync("/proc/" + cur + "/stat", "utf8");
      cur = Number(stat.slice(stat.lastIndexOf(")") + 1).trim().split(/\s+/)[1]);
    }
    return false;
  } catch (_e) {
    return false;
  }
}

/** Nearest folder (cwd or a parent, stopping below HOME and /) whose STATE.md carries the track marker. */
function trackedDir(cwd) {
  let dir = path.resolve(cwd);
  while (dir !== HOME && dir !== path.dirname(dir)) {
    try {
      if (fs.readFileSync(path.join(dir, "STATE.md"), "utf8").includes(MARKER)) return dir;
    } catch (_e) { /* no STATE.md here */ }
    dir = path.dirname(dir);
  }
  return null;
}

let raw = "";
process.stdin.on("data", (d) => (raw += d));
process.stdin.on("end", () => {
  try {
    const p = JSON.parse(raw || "{}");
    const dir = trackedDir(p.cwd || process.cwd());
    if (!dir) return; // untracked folder: no behavior change
    if (!writerPicked()) return; // the user did not pick the session-end writer
    if (isHeadlessSession()) return;
    const sid = String(p.session_id || "");
    const tr = p.transcript_path;
    if (!SESSION_ID_RE.test(sid) || !tr || !fs.existsSync(tr)) return log("skip-bad-input " + dir);
    if (fs.statSync(tr).size < MIN_BYTES) return log("skip-tiny " + dir);
    const args = [TRACK_PY, "session-end", "--transcript", tr, "--cwd", dir, "--session", sid];
    if (process.env.TRACK_HOOK_NO_SPAWN === "1") return log("would-spawn " + dir + " " + sid);
    spawn("python3", args, { detached: true, stdio: "ignore" }).unref();
    log("spawned " + dir + " " + sid);
  } catch (e) {
    log("hook-error " + String(e && e.message).slice(0, 300));
  } finally {
    process.exitCode = 0; // always 0: a failing SessionEnd hook must never block session close
  }
});
process.stdin.on("error", () => process.exit(0));
