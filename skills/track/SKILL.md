---
name: track
description: >-
  Set up and keep current six project tracking docs (STATE, ROADMAP, ARCHITECTURE, RESEARCH,
  CHANGELOG, DECISIONS) in a project folder. `/track init [dir]` creates them from best-practice
  templates, adds a CLAUDE.md block, writes a .claude/settings.local.json (plugins and skills off
  except the user's keep list; Claude Code's bundled skills, hooks and the statusline stay on) and, if the user picked it, trusts the folder for
  auto mode. The first init opens a local picker for the keep list; `/track pick` reopens it. `/track update`
  refreshes the docs from this session. `/track` alone shows status and warns when STATE.md is stale.
  Use when the user asks to start or init a tracked project, or to update or check its tracking docs.
argument-hint: "[init [dir] | pick | update | status]"
---

# /track

`T` = `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/track.py"`. All file writes go through `T`; never hand-edit the six docs' line 1.
`DIR` = the given dir as an absolute path, or leave it out: `T` then uses the git toplevel of the cwd, else the cwd. `T` rejects a relative dir.

## init

1. Run `$T init "$DIR"` with Bash `run_in_background: true`, then read its output. With no picks yet it first opens the picker in the browser and prints `picker: open http://127.0.0.1:<port>/<token>/`: give the user that URL (it works only on this machine and loads once: a reload or a second tab gets "not found"; then stop the command and run it again) and wait for the command to exit; you are told when it does. Exit 2 = the picker timed out (10 minutes) or was closed: nothing was written; show the fallbacks it printed (`$T picks import <file>` for a downloaded picks file, `$T init --defaults "$DIR"` for track only) and stop. With picks present init does not open the picker; `$T init --repick "$DIR"` or `/track pick` (`$T pick "$DIR"`, run the same way) opens it again. init never overwrites an existing doc; CLAUDE.md is append-only (block added once). It also creates or extends `.gitignore` (track's lock and tmp files and the folder's `settings.local.json`), registers the folder for `settings --all`, and adds the auto-mode trust line only if the user picked it. If it prints a `git ... rm --cached` line, show it to the user; never run it yourself.
2. Run `$T probe "$DIR"` (one cheap headless Haiku session in DIR): it turns off any plugin that still loads and reports what is left (plugins/hooks forced by managed settings cannot be turned off locally; `/doctor` is built in). It exits 1 if the session is not in auto mode, if a skill that settings turn off still loads, or if a skill on the keep list did not load. Show the FAIL line to the user; do not paper over it. A plugin listed under "set to false but still loaded" is forced on; that is expected. A `WARN ... repo top ... wins` line (probe and check) means the folder is inside a git repo whose top `.claude/settings.local.json` sets that skill or plugin differently; Claude Code uses the repo-top value. Show it to the user; never edit the repo-top file without their word.
2b. Run `$T check "$DIR"`. Exit 1 → show the FAIL lines, fix, re-run.
3. If the trust-line step failed with a permission denial, do not work around it: print the line
   `trust_line` would add and ask the user to add it to `autoMode.environment` in their global `settings.json`.
4. Tell the user: what was created/skipped, and that plugins/skills are off there from the NEXT session
   (this one keeps its current setup). Skills that come with Claude Code stay on. Hooks stay on (`disableAllHooks: false`), because turning them off also hides the statusline.

Re-running init is safe (no changes on a second run). `$T settings "$DIR"` alone refreshes the skills-off list after new skills are installed. Keep list: the user's picks in `picks.json` in track's data dir (`$T picks show` prints the path and content). Track's own plugin key is always on; picked skills and plugins are written only when installed. If track says it is not configured, stop and tell the user. After the picks change, run `$T settings --all` (`--dry-run` first shows the diff for every registered folder). A plugin set to `true` or a skill set to `"on"` in the folder's settings.local.json is a folder opt-in: settings and probe keep it, check lists it as a note.

## pick

Run `$T pick "$DIR"` in the background as in init step 1, give the user the URL, wait for the exit. Then run `$T settings --all --dry-run`, show the diff, and run `$T settings --all` once the user agrees. Tell the user that un-ticking a skill or plugin does not turn off one that is already on (`"on"` or `true`) in a folder tracked before: settings keeps those as folder choices, so they have to be turned off in that folder's `.claude/settings.local.json` by hand.

## update

1. `SID` = `$CLAUDE_CODE_SESSION_ID` (`unknown` if empty). `S` = this session's scratchpad.
2. Digest: `$T digest --out $S/track-digest.md` (always make a fresh one; it keeps tool results and is already scrubbed of secret-looking strings).
3. `$T prepare "$DIR" --session $SID --out $S/track-base.json`.
4. Spawn `Agent` (`model: "haiku"`, `subagent_type: "general-purpose"`) with this prompt, paths filled in. It carries paths only: every rule for the writer (incl. its done marker) lives in writer.md, which it reads fresh.
   ```
   Read ${CLAUDE_PLUGIN_ROOT}/skills/track/writer.md and follow it. Inputs: the digest <S>/track-digest.md and the docs
   <DIR>/{STATE,ROADMAP,ARCHITECTURE,RESEARCH,CHANGELOG,DECISIONS}.md. Read nothing else. Session id: <SID>.
   For each doc that needs changes, Write its full new text to <DIR>/<DOC>.md.<SID>.tmp. Never write the .md files themselves.
   Reply with the list of tmp files you wrote, or "no changes".
   ```
5. Launch the Agent as its own call (it may return at once as launched; that is not its reply). Then run `$T apply "$DIR" --session $SID --base $S/track-base.json --wait 240` with a call timeout of 300000 ms or more: it polls for the writer's marker.
   - exit 0 → relay its lines. exit 2 → another session changed the docs: go back to step 3 once.
   - exit 1 "writer not finished" → the writer is still running or died. Re-run the same command when its notification arrives. NEVER create `WRITER-DONE.md.<SID>.tmp` yourself.
   - exit 1 (other) → show the rejection reason; the old docs are untouched. Fix the tmp with an exact-string Edit only if the reason is trivial, then re-run apply.
   - `--no-marker` skips the marker check. Use it only when the writer's completion notification already arrived (marker missing), or the tmps are text you wrote yourself (the user asked for a specific edit): write/edit `<DOC>.md.<SID>.tmp`, run apply with `--no-marker`. It applies every tmp for this SID, so delete leftovers from an abandoned writer first. Say in the report that you hand-edited; apply prints a `note:` line when it sees it.
6. Report apply's last line (`TRACK-UPDATE: ...`) verbatim. Success = `APPLIED` or `NO CHANGES`. Do not run `check` here or cite it as proof: apply re-checks the docs it wrote, and `check --docs-only` only tests format.

## status (no args)

`$T status "$DIR"`. A `STALE` line → run **update** before new work.

## Where things live
- Templates: `${CLAUDE_PLUGIN_ROOT}/skills/track/templates/`. Writer rules: `${CLAUDE_PLUGIN_ROOT}/skills/track/writer.md`.
- Session end: the plugin's SessionEnd hook (`hooks/track-session-end.js`) queues a job in `pending/` in track's data dir → `$T run-pending` (no-tools Haiku, one worker per folder, session with the oldest last message first; log `logs/track.log` in the Claude config dir). Skipped (logged "skipped") when this session's in-session update succeeded and the transcript ended within 3 min of it; log lines carry the session id. The job is removed when the pass is done. A job left by a killed or failed worker runs again at a later session start; after 3 attempts it is kept as `pending/*.failed` and logged as "gave up". If the docs are newer than the session's last message, only RESEARCH, CHANGELOG and DECISIONS are updated from it.
- A stable launcher `track` is written to `bin/` in track's data dir at session start, for other commands that call track.
- Tests: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/test_track.py"`.
