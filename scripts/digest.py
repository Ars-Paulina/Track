#!/usr/bin/env python3
"""digest.py - turn a Claude Code session transcript (jsonl) into a short text digest for the track writer.

Keeps the user's typed text, Claude's reply text (with its end, where questions and options sit),
one line per tool call, and short results of Bash calls and failed tools. Drops hook/meta entries
and subagent turns. A char budget keeps the first user line plus the newest tail.

track.py imports `build_digest`; the result still goes through track.py's scrub_text before use.
"""
import json, re
from pathlib import Path

EDIT_TOOLS = ("Edit", "Write", "NotebookEdit", "MultiEdit")
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def _clip(s, n):
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + " …"


def _clip_ends(s, n):
    """Like _clip but keeps the END too: replies put the question and its options last."""
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n // 3] + " … " + s[-(n - n // 3):]


def _result_text(b):
    c = b.get("content")
    if isinstance(c, list):
        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
    return c if isinstance(c, str) else ""


def digest_lines(lines):
    """(entries, edited) from transcript jsonl lines, cut at the newest /pause command (a pause point)."""
    rows = []
    for ln in lines:
        try:
            rows.append(json.loads(ln))
        except ValueError:
            continue
    for i in range(len(rows) - 1, -1, -1):
        c = (rows[i].get("message") or {}).get("content")
        if (rows[i].get("type") == "user" and isinstance(c, str) and "<command-name>/pause</command-name>" in c
                and not re.search(r"<command-args>\s*resume\b", c)):
            rows = rows[:i]
            break
    out, edited, names = [], [], {}
    for d in rows:
        t = d.get("type")
        if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        c = (d.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else (c or [])
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                txt = REMINDER_RE.sub("", b.get("text") or "").strip()
                if not txt or txt.startswith("<local-command-"):
                    continue
                if d.get("isCompactSummary"):
                    out.append("[earlier context, compacted] " + _clip(txt, 3000))
                else:
                    out.append(("USER: " + _clip(txt, 1500)) if t == "user" else ("CLAUDE: " + _clip_ends(txt, 1600)))
            elif b.get("type") == "tool_result":
                bad = bool(b.get("is_error"))
                if names.get(b.get("tool_use_id")) == "Bash" or bad:
                    r = _result_text(b)
                    if r.strip():
                        out.append(f"  result{' (error)' if bad else ''}: {_clip_ends(r, 200)}")
            elif b.get("type") == "tool_use":
                names[b.get("id")] = b.get("name")
                inp = b.get("input") or {}
                arg = inp.get("file_path") or inp.get("command") or inp.get("description") or inp.get("pattern") or ""
                out.append(f"  tool: {b.get('name')} {_clip(str(arg), 160)}")
                fp = inp.get("file_path")
                if b.get("name") in EDIT_TOOLS and fp and fp not in edited:
                    edited.append(fp)
    return out, edited


def build_digest(transcript, max_chars=60000):
    """Digest text for one transcript. Raises ValueError when it has no conversation."""
    tp = Path(transcript)
    entries, edited = digest_lines(tp.read_text(errors="replace").splitlines())
    if not entries:
        raise ValueError(f"transcript {tp} has no conversation")
    body, used = [], 0
    for e in reversed(entries):
        if used + len(e) > max_chars:
            break
        body.append(e)
        used += len(e) + 1
    body.reverse()
    first = next((e for e in entries if e.startswith("USER: ")), None)
    if len(body) < len(entries):
        body = ([first] if first and first not in body else []) + [f"[… {len(entries) - len(body)} older entries cut …]"] + body
    return "\n".join(["# Session digest", f"transcript: {tp.name}", "",
                      "## Files edited with Edit/Write (Bash edits not tracked)",
                      *([f"- {p}" for p in edited] or ["none"]), "", "## Conversation (oldest first)", *body, ""])
