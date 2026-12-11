#!/usr/bin/env node
"use strict";
/**
 * write-shim.js — SessionStart hook of the track plugin.
 *
 * Writes a small launcher, <data dir>/bin/track, that runs this plugin's
 * scripts/track.py with the install path baked in. Other commands (for
 * example a /pause command) call the launcher instead of a versioned plugin
 * path, and every session start (so every plugin update) rewrites it.
 *
 * Data dir: $TRACK_DATA_DIR, else <Claude config dir>/track, where the config
 * dir is $CLAUDE_CONFIG_DIR or ~/.claude. Also run once by hand after install.
 * Prints nothing and always exits 0: a failing SessionStart hook must never
 * block a session.
 */
const fs = require("fs");
const os = require("os");
const path = require("path");

function dataDir() {
  if (process.env.TRACK_DATA_DIR) return process.env.TRACK_DATA_DIR;
  const home = process.env.HOME || os.homedir();
  return path.join(process.env.CLAUDE_CONFIG_DIR || path.join(home, ".claude"), "track");
}

function shimText(root) {
  const py = path.join(root, "scripts", "track.py").replace(/'/g, "'\\''");
  return "#!/bin/sh\n# written by the track plugin at session start; do not edit\nexec python3 '" + py + "' \"$@\"\n";
}

function main() {
  const root = path.resolve(process.env.CLAUDE_PLUGIN_ROOT || path.join(__dirname, ".."));
  const bin = path.join(dataDir(), "bin");
  const shim = path.join(bin, "track");
  const text = shimText(root);
  try {
    if (fs.readFileSync(shim, "utf8") === text) return;
  } catch (_e) { /* not there yet */ }
  fs.mkdirSync(bin, { recursive: true });
  const tmp = shim + ".tmp-" + process.pid;
  fs.writeFileSync(tmp, text, { mode: 0o755 });
  fs.renameSync(tmp, shim);
}

try {
  main();
} catch (_e) {
  /* never block session start */
}
process.exitCode = 0;
