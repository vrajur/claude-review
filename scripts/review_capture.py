#!/usr/bin/env python3
"""
review_capture.py - Claude Code Stop hook (claude-review plugin)

After every Claude response, saves the reply to a markdown file you can mark up
(highlights, comments, strikethroughs), then hand back to Claude with /feedback.

Files written (inside REVIEW_DIR, default <project>/.claude/review/):
  latest.md            the newest reply from any conversation - open this and annotate it
  .latest.orig.md      untouched copy, so Claude can see exactly what you changed
  sessions/<name>/     latest.md and .latest.orig.md for one conversation, named
                       <MMDD>-<first words of its first prompt>, so conversations
                       running side by side don't overwrite each other. If you've
                       marked up latest.md and not sent it, a reply from another
                       conversation goes only to its own folder until you do.
  history/             every reply as <time>-<first words of your prompt>.md,
                       plus <same name>-annotated.md if you marked up latest.md.
                       You can also mark up a history file in place; /feedback
                       rebuilds the original from the session transcript.
  feedback.md          running log of your marks and # Feedback notes, one entry per reply

Configuration - environment variables, easiest set in the "env" block of
~/.claude/settings.json (all optional):
  REVIEW_DIR            where to write files (relative to the project, or absolute)
  REVIEW_KEEP_HISTORY   1 = archive every reply in history/ (default 1)
  REVIEW_INCLUDE_PROMPT 1 = put your prompt at the top for context (default 1)
  REVIEW_MIN_CHARS      skip replies shorter than this, e.g. "Done." (default 0)
  REVIEW_OPEN           1 = open latest.md after each reply (default 0)
  REVIEW_OPEN_CMD       command to open it with, file path appended
                        (default: VS Code, "code -r", found on PATH or in its
                        usual install location on Windows/macOS/Linux)
  REVIEW_DISABLE        1 = turn the hook off without editing settings (default 0)

Per-project switches - set with the /review command, stored in
<REVIEW_DIR>/.state.json, and taking precedence over the variables above:
  /review off | on      stop / resume capturing replies
  /review noopen | open change whether latest.md opens after each reply
  /review view          open latest.md now
  /review clear         delete the archived replies in history/
  /review status        show the current settings
  /review reset         forget the switches, back to the variables above
  /review release       let go of files an interrupted /feedback left held
  /review incognito [on|off]
                        save nothing from this conversation until turned off
  /review phone on|off  publish each reply in this conversation as a phone
                        markup page (review_phone.py)

A file /feedback shows Claude is marked sent only when this hook runs at the end
of that /feedback reply. Until then it's held: this hook doesn't archive or
replace it, and saves the new reply to history/ instead. A /feedback reply that
answered no file isn't saved at all.

Per-message overrides - put one of these anywhere in your prompt:
  #noopen               don't open latest.md for this reply (still saved)
  #open                 open latest.md for this reply even if opening is off
  #nophone / #phone     skip / force the phone page for this reply
  #incognito            save nothing from this reply (/review help answers
                        are never saved either)

  REVIEW_CHAT_URL       link format for the conversation in feedback.md and on
                        the phone page; {id} is the Remote Control or cloud
                        session id
                        (default https://claude.ai/code/{id})

Project threads on claude.ai run Claude outside the container, so there's no
transcript here to read and the Stop hook can't see the reply. There, two more
hooks run this script: UserPromptSubmit notes your prompt and PostToolUse each
message Claude posts, in <REVIEW_DIR>/.turns/<session>.json, and the Stop hook
saves the reply from those. If those hooks don't run, then in phone mode the
Stop hook asks Claude to save the reply itself (review_phone.py save). Either way
the plugin keeps an untouched copy in history/.orig/, since no transcript can rebuild it.

The hook prints nothing and never blocks Claude, except in phone mode: then it
prints a block decision asking Claude to publish the page, once per reply. When
it holds a file it prints a systemMessage saying so.
Errors go to stderr, which shows up only in Claude Code's debug log.
"""

import contextlib
import datetime
import glob
import hashlib
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

LEGEND = "<!-- ==highlight==  %%comment%%  ~~cut~~  or edit anything, then run /feedback -->\n"

# Empty section at the bottom for notes on the reply as a whole.
FEEDBACK = "---\n\n# Feedback\n\n<!-- overall notes on the whole reply -->\n"

# Prompts longer than PROMPT_FOLD_AT lines show their first PROMPT_PREVIEW
# lines; the rest goes in a collapsible <details> block.
PROMPT_FOLD_AT = 10
PROMPT_PREVIEW = 5

# Editor context the IDE extensions attach to your message, e.g.
# <ide_opened_file>...</ide_opened_file> or <ide_selection>...</ide_selection>.
IDE_CONTEXT = re.compile(r"<(ide_\w+)>.*?</\1>", re.DOTALL)

HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# Your message in a project thread arrives inside a <wake> with other context.
WAKE_MESSAGE = re.compile(r'<message\b(?=[^>]*\btrigger="true")(?=[^>]*\bfrom="human")[^>]*>(.*?)</message>',
                          re.DOTALL)
COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
STAMP_LINE = re.compile(r"^<!-- session .*? \| (\d{8}-\d{6}) -->$", re.MULTILINE)
SESSION_LINE = re.compile(r"^<!-- session (\S+) \|", re.MULTILINE)
MARKS = re.compile(r"==[^=\n]+==|%%[^%]+?%%|~~[^~\n]+~~")
CONTEXT_CHARS = 60  # how much of the line before a %%comment%% to show with it

# History files are named <stamp>-<first few words of your prompt>.md.
SLUG_WORDS = 6
SLUG_CHARS = 50


def env_flag(name, default):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def text_of(content):
    """Pull plain text out of a transcript message's content field."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n\n".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        )
    return ""


def read_transcript(path):
    entries = []
    if not path or not os.path.exists(path):
        return entries
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


def has_block(content, kind):
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == kind for b in content
    )


def is_prompt(e):
    """A message you sent, as opposed to a tool result or injected context."""
    if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
        return False
    return not has_block((e.get("message") or {}).get("content"), "tool_result")


def prompt_text(e):
    """Your prompt as you typed it. Slash commands are stored as
    <command-name>/x</command-name><command-args>...</command-args>."""
    text = IDE_CONTEXT.sub("", text_of((e.get("message") or {}).get("content"))).strip()
    if text.startswith("<wake"):
        sent = WAKE_MESSAGE.search(text)
        return html.unescape(sent.group(1)).strip() if sent else ""
    name = COMMAND_NAME.search(text)
    if name:
        args = COMMAND_ARGS.search(text)
        return f"{name.group(1).strip()} {args.group(1).strip() if args else ''}".strip()
    return "" if text.startswith("<") else text  # other system wrappers


FEEDBACK_CMD = re.compile(r"/(?:[\w-]+:)?feedback\b")
PLUGIN_CMD = re.compile(r"/(?:[\w-]+:)?(?:feedback|review)\b")
HELP_CMD = re.compile(r"/(?:[\w-]+:)?review\s+help\b", re.IGNORECASE)


def is_feedback(prompt):
    return bool(FEEDBACK_CMD.match(prompt.strip()))


def entry_time(e):
    """When a transcript entry was written, as a timezone-aware datetime, or None."""
    t = e.get("timestamp")
    try:
        return datetime.datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None
    except ValueError:
        return None


def turn_start(entries):
    """When the latest prompt was sent, in seconds since the epoch, or None."""
    last = next((e for e in reversed(entries) if is_prompt(e)), None)
    t = entry_time(last) if last else None
    return t.timestamp() if t else None


PHONE_REASON = "claude-review phone mode:"


def is_phone_followup(e):
    """The Stop hook's request to publish the phone page, which the transcript
    keeps as a hidden user entry ("Stop hook feedback: ...")."""
    if e.get("type") != "user" or not e.get("isMeta"):
        return False
    return PHONE_REASON in text_of((e.get("message") or {}).get("content"))


def current_turn(entries):
    """(your prompt, [Claude's messages]) for the latest turn. A message is a run
    of text between tool calls, so a turn that talks, edits a file, then talks
    again gives two."""
    start = next((i for i in range(len(entries) - 1, -1, -1) if is_prompt(entries[i])), None)
    prompt = prompt_text(entries[start]) if start is not None else ""
    messages, current = [], []
    for e in entries[(start or -1) + 1:]:
        if e.get("isSidechain") or e.get("type") not in ("assistant", "user"):
            continue
        if is_phone_followup(e):
            break  # the phone-page publish this hook asked for isn't part of the reply
        content = (e.get("message") or {}).get("content")
        t = text_of(content).strip() if e.get("type") == "assistant" else ""
        if t:
            current.append(t)
        if has_block(content, "tool_use") or has_block(content, "tool_result"):
            if current:
                messages.append("\n\n".join(current))
            current = []
    if current:
        messages.append("\n\n".join(current))
    return prompt, messages


def format_reply(messages):
    """One message as is; several split by --- with a heading each, so they show
    up in an outline / table of contents."""
    if len(messages) == 1:
        return messages[0]
    n = len(messages)
    return "\n\n---\n\n".join(f"## Message {i} of {n}\n\n{m}" for i, m in enumerate(messages, 1))


def sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def find_vscode():
    """Full path to the VS Code launcher. Hooks often lack it on PATH, and on
    Windows Popen can't run the bare name 'code' (it's code.cmd)."""
    found = shutil.which("code")
    if found:
        return found
    candidates = [
        # Windows (user install, then system install)
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Microsoft VS Code", "bin", "code.cmd"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft VS Code", "bin", "code.cmd"),
        # macOS (system Applications, then ~/Applications)
        "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
        os.path.expanduser("~/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
        # Linux (snap, then distro packages)
        "/snap/bin/code",
        "/usr/bin/code",
    ]
    return next((p for p in candidates if os.path.exists(p)), None)


def open_command(path):
    """argv that opens path: REVIEW_OPEN_CMD if set, else VS Code. None if unavailable."""
    custom = os.environ.get("REVIEW_OPEN_CMD", "").strip()
    if custom:
        argv = shlex.split(custom, posix=os.name != "nt")
        exe = shutil.which(argv[0])  # resolve .cmd/.bat shims on Windows
        if not exe:
            return None
        return [exe] + argv[1:] + [path]
    code = find_vscode()
    return [code, "-r", path] if code else None


def quote(lines):
    return "\n".join("> " + l for l in lines)


def format_prompt(prompt):
    """Your prompt as a blockquote, folding everything past the first few lines if it's long."""
    lines = prompt.splitlines()
    if len(lines) <= PROMPT_FOLD_AT:
        return quote(lines)
    rest = lines[PROMPT_PREVIEW:]
    return (
        f"{quote(lines[:PROMPT_PREVIEW])}\n\n"
        f"<details><summary>Show the rest ({len(rest)} more lines)</summary>\n\n"
        f"{quote(rest)}\n\n"
        f"</details>"
    )


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def split_feedback(doc):
    """(everything above the # Feedback heading, what's written under it)."""
    head, sep, tail = doc.rpartition("\n# Feedback\n")
    if not sep:
        return doc, ""
    return head, HTML_COMMENT.sub("", tail).strip()


def marks_in(text):
    """[(text just before the mark on its line, mark)], ignoring HTML comments."""
    text = HTML_COMMENT.sub("", text)
    found = []
    for m in MARKS.finditer(text):
        line_start = text.rfind("\n", 0, m.start()) + 1
        before = text[max(line_start, m.start() - CONTEXT_CHARS):m.start()].strip()
        found.append((before, m.group()))
    return found


def transcript_path(session):
    """The session's transcript file, or None."""
    if not session:
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(config, "projects", "*", f"{session}.jsonl"))
    return found[0] if found else None


def no_transcript(session):
    """Whether this is a project thread: a cloud session with no transcript here."""
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true" and not transcript_path(session)


def chat_url(session):
    """claude.ai link to the conversation, if it has one (Remote Control
    sessions record a bridge session id in the transcript; cloud sessions have
    theirs in CLAUDE_CODE_REMOTE_SESSION_ID), else None.
    REVIEW_CHAT_URL sets the link format; {id} is replaced by the id."""
    path = transcript_path(session)
    if not path and not no_transcript(session):
        return None
    bridge = None
    try:
        with open(path or os.devnull, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"bridge-session"' not in line:
                    continue
                try:
                    bridge = json.loads(line).get("bridgeSessionId") or bridge
                except ValueError:
                    continue
    except OSError:
        return None
    bridge = bridge or os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID")
    if not bridge:
        return None
    # The id is stored as cse_...; claude.ai links use the session_... form.
    web_id = re.sub(r"^cse_", "session_", bridge)
    return os.environ.get("REVIEW_CHAT_URL", "https://claude.ai/code/{id}").replace("{id}", web_id)


def thread_titles(session):
    """(the name you gave the conversation, e.g. with /rename; the title Claude
    Code generated), each None if the transcript doesn't have one."""
    path = transcript_path(session)
    if not path:
        return None, None
    titles = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '-title"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("type") in ("custom-title", "ai-title"):
                    # The last one wins: each rename adds an entry.
                    titles[e["type"]] = e.get("customTitle" if e["type"] == "custom-title" else "aiTitle")
    except OSError:
        pass
    return titles.get("custom-title") or None, titles.get("ai-title") or None


def log_entry(annotated, original, archived_name, thread=None, chat=None):
    """Markdown for feedback.md: the marks you added and your # Feedback notes.
    None if you only made plain edits (the archived copy still has those).
    thread names the conversation's sessions/ folder, if known; chat is a
    claude.ai link to the conversation, if it has one."""
    body, notes = split_feedback(annotated)
    already = {m for _, m in marks_in(split_feedback(original)[0])}  # markup Claude wrote itself
    added = [(before, m) for before, m in marks_in(body) if m not in already]
    if not added and not notes:
        return None

    when = re.search(r"^# Claude's reply · (.+)$", annotated, re.MULTILINE)
    prompt = re.search(r"^# Your prompt\n\n> (.*)$", annotated, re.MULTILINE)
    title = when.group(1) if when else archived_name
    if prompt and prompt.group(1).strip():
        snippet = prompt.group(1).strip()
        title += f' · "{snippet[:70]}{"…" if len(snippet) > 70 else ""}"'

    link = f"[annotated copy](history/{archived_name})"
    if thread:
        link += f" · conversation `{thread}`"
    if chat:
        link += f" · [open chat]({chat})"
    lines = [f"## {title}\n", link + "\n"]
    for before, m in added:
        lines.append(f"- {m}" + (f" ← …{before}" if before and m.startswith("%%") else ""))
    if added:
        lines.append("")
    if notes:
        lines.append(notes + "\n")
    return "\n".join(lines) + "\n"


def slug(prompt):
    """A few words of your prompt for the history filename, so you can find a
    reply with Ctrl+P. Slash commands drop their plugin prefix:
    "/claude-review:feedback" -> "feedback"."""
    text = re.sub(r"^/(?:[\w-]+:)?", "", prompt.strip())
    words = re.findall(r"[a-z0-9]+", text.lower())[:SLUG_WORDS]
    return "-".join(words)[:SLUG_CHARS].strip("-")


def history_name(stamp, prompt, reply=""):
    """<stamp>-<slug>.md. A slash command like /feedback says little on its own,
    so the first words of the reply follow it: feedback-your-notes-are-all. With no
    prompt (an event woke Claude), it's the reply's words alone."""
    s = slug(prompt)
    if (not s or prompt.strip().startswith("/")) and reply:
        s = "-".join(p for p in (s, slug(reply)) if p)[:SLUG_CHARS].strip("-")
    return f"{stamp}-{s}.md" if s else f"{stamp}.md"


def find_history(history_dir, stamp):
    """Filename of the reply saved at stamp (not an -annotated copy), or None."""
    try:
        names = sorted(os.listdir(history_dir))
    except OSError:
        return None
    return next((n for n in names if n.startswith(stamp) and n.endswith(".md")
                 and not n.endswith("-annotated.md")), None)


def render(prompt, messages, session_id, stamp, now):
    """The markdown file for one reply - shared with review_diff.py, which
    rebuilds originals from the transcript and needs the exact same output."""
    parts = [LEGEND]
    if env_flag("REVIEW_INCLUDE_PROMPT", 1) and prompt:
        parts.append(f"# Your prompt\n\n{format_prompt(prompt)}\n\n---\n")
    # H1 so it sits above any ## / ### headings inside the reply itself.
    parts.append(f"# Claude's reply · {now:%b} {now.day}, {now:%H:%M}\n")  # no %-d on Windows
    parts.append(f"<!-- session {session_id} | {stamp} -->\n")
    parts.append(format_reply(messages) + "\n")
    parts.append(FEEDBACK)
    return "\n".join(parts)


def sent_key(review_dir, path):
    """Key for a file in the "sent" record: the filename for history files (as
    before), the path inside REVIEW_DIR for latest.md files, since every
    conversation folder has one."""
    if os.path.basename(path) == "latest.md":
        return os.path.relpath(path, review_dir).replace(os.sep, "/")
    return os.path.basename(path)


def already_sent(review_dir, path):
    return load_state(review_dir).get("sent", {}).get(sent_key(review_dir, path)) == sha(path)


def mark_sent(review_dir, path, digest=None):
    """Remember that this version of the file has been handled, so /feedback
    doesn't pick it again or log it twice. digest is the version Claude saw,
    if the file may have changed since."""
    state = load_state(review_dir)
    state.setdefault("sent", {})[sent_key(review_dir, path)] = digest or sha(path)
    save_state(review_dir, state)


# A file /feedback has shown Claude is "pending" until that reply finishes:
# only then is it marked sent. Until then the Stop hook holds it - doesn't
# archive or replace it - so notes Claude never got to answer aren't lost.
# .state.json: "pending": {session: [{"path", "sha", "at"}]}

def norm(path):
    return os.path.normcase(os.path.abspath(path))


def add_pending(review_dir, session, path):
    state = load_state(review_dir)
    pending = state.setdefault("pending", {})
    items = [p for p in pending.get(session, []) if norm(p["path"]) != norm(path)]
    items.append({"path": os.path.abspath(path), "sha": sha(path), "at": time.time()})
    pending[session] = items
    save_state(review_dir, state)


def held(review_dir):
    """Normalized paths of files a /feedback showed Claude but didn't finish answering."""
    return {norm(p["path"]) for items in load_state(review_dir).get("pending", {}).values()
            for p in items if isinstance(p, dict) and p.get("path")}


def release(review_dir, session=None):
    """Stop holding this conversation's files (all conversations' if session is
    None). Returns how many were released."""
    state = load_state(review_dir)
    pending = state.get("pending", {})
    if session:
        n = len(pending.pop(session, []))
    else:
        n = sum(len(v) for v in pending.values())
        pending = {}
    if pending:
        state["pending"] = pending
    else:
        state.pop("pending", None)
    save_state(review_dir, state)
    return n


def finish_feedback(review_dir, session, since):
    """At the end of a /feedback reply: mark the files it answered as sent, and
    log a history file's marks to feedback.md (a latest.md is logged when it's
    archived). Files shown before `since` (an earlier, interrupted /feedback)
    stay held. Returns how many files the reply answered."""
    state = load_state(review_dir)
    pending = state.get("pending", {})
    items = pending.get(session, [])
    done = [p for p in items if since is None or p.get("at", 0) >= since]
    if not done:
        return 0
    rest = [p for p in items if p not in done]
    if rest:
        pending[session] = rest
    else:
        pending.pop(session, None)
    if not pending:
        state.pop("pending", None)
    save_state(review_dir, state)
    for p in done:
        path = p["path"]
        if not os.path.exists(path):
            continue
        if os.path.basename(path) == "latest.md":
            mark_sent(review_dir, path, p.get("sha"))
        else:
            import review_diff  # noqa: E402 - imports this module
            review_diff.log_history(review_dir, path, p.get("sha"))
    return len(done)


def write_text(path, text):
    """Write all at once (temp file, then rename), so a reader never sees half a file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


@contextlib.contextmanager
def locked(review_dir, wait=10, stale=30):
    """Let one hook or /feedback at a time change the review folder, so two
    conversations finishing together don't trip over each other. Gives up
    waiting after `wait` seconds and goes ahead rather than hang the session."""
    os.makedirs(review_dir, exist_ok=True)
    path = os.path.join(review_dir, ".lock")
    deadline = time.time() + wait
    fd = None
    while fd is None:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError):  # Windows: PermissionError while it's being deleted
            try:
                if time.time() - os.path.getmtime(path) > stale:  # left behind by a crash
                    os.remove(path)
                    continue
            except OSError:
                continue
            if time.time() > deadline:
                break
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                os.remove(path)
            except OSError:
                pass


def append_log(review_dir, entry):
    log = os.path.join(review_dir, "feedback.md")
    new_log = not os.path.exists(log)
    with open(log, "a", encoding="utf-8") as f:
        if new_log:
            f.write("# Feedback log\n\nYour notes on each reply, oldest first.\n\n")
        f.write(entry)


def session_of(text):
    m = SESSION_LINE.search(text or "")
    return m.group(1) if m else None


def orig_of(latest):
    """The untouched copy that sits next to a latest.md."""
    return os.path.join(os.path.dirname(latest), ".latest.orig.md")


def owner_of(latest):
    """Session id of the reply in a latest.md, read from its untouched copy."""
    try:
        return session_of(read_text(orig_of(latest)))
    except OSError:
        return None


def is_annotated(latest):
    orig = orig_of(latest)
    return os.path.exists(latest) and os.path.exists(orig) and sha(latest) != sha(orig)


def thread_name(review_dir, session_id):
    """Name of a conversation's sessions/ folder, or None if it has none yet."""
    return load_state(review_dir).get("sessions", {}).get(session_id)


def thread_dir(review_dir, session_id, prompt="", reply="", now=None):
    """sessions/<name>/ for a conversation, naming it on its first reply:
    <MMDD>-<first words of the prompt>, e.g. 1116-refactor-the-auth-flow."""
    state = load_state(review_dir)
    threads = state.setdefault("sessions", {})
    name = threads.get(session_id)
    if not name:
        now = now or datetime.datetime.now()
        base = history_name(f"{now:%m%d}", prompt, reply)[:-3]
        taken = set(threads.values())
        name, n = base, 2
        while name in taken or os.path.exists(os.path.join(review_dir, "sessions", name)):
            name, n = f"{base}-{n}", n + 1
        threads[session_id] = name
        save_state(review_dir, state)
    path = os.path.join(review_dir, "sessions", name)
    os.makedirs(path, exist_ok=True)
    return path


def unique(directory, name):
    """name, or name with -2, -3... before .md if that file already exists."""
    stem, n = name[:-3], 2
    while os.path.exists(os.path.join(directory, name)):
        name, n = f"{stem}-{n}.md", n + 1
    return name


def archive(review_dir, latest, stamp):
    """Keep a marked-up latest.md in history/ before it's replaced, and add what
    you wrote to the running log in feedback.md."""
    history_dir = os.path.join(review_dir, "history")
    original = read_text(orig_of(latest))
    # Name it after the reply you annotated, so it sorts next to that reply's
    # plain copy. The stamp comes from the untouched original, which you can't
    # have edited by accident.
    prev = STAMP_LINE.search(original)
    if prev:
        plain = find_history(history_dir, prev.group(1))
        name = f"{plain[:-3] if plain else prev.group(1)}-annotated.md"
    else:
        name = f"{stamp}-prev-annotated.md"
    archived = os.path.join(history_dir, unique(history_dir, name))
    shutil.copy2(latest, archived)
    mark_sent(review_dir, archived)  # logged below, so /feedback skips it
    annotated = read_text(latest)
    owner = session_of(original)
    entry = log_entry(annotated, original, os.path.basename(archived),
                      thread_name(review_dir, owner), chat_url(owner))
    if entry:
        append_log(review_dir, entry)


def get_review_dir(cwd=None):
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd or os.getcwd()
    review_dir = os.environ.get("REVIEW_DIR", os.path.join(".claude", "review"))
    if not os.path.isabs(review_dir):
        if not os.environ.get("CLAUDE_PROJECT_DIR") and os.environ.get("CLAUDE_CODE_REMOTE") == "true":
            # Commands Claude runs aren't told the project, and in a cloud
            # session often start in a repo inside it: look upwards for the folder.
            d = os.path.abspath(project)
            while not os.path.exists(state_path(os.path.join(d, review_dir))) and os.path.dirname(d) != d:
                d = os.path.dirname(d)
            if os.path.exists(state_path(os.path.join(d, review_dir))):
                project = d
        review_dir = os.path.join(project, review_dir)
    return os.path.normpath(review_dir)


def state_path(review_dir):
    return os.path.join(review_dir, ".state.json")


def load_state(review_dir):
    """Switches set by /review: {"enabled": bool, "open": bool}, either key optional."""
    try:
        with open(state_path(review_dir), encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def git_exclude(review_dir):
    """Keep the review folder out of `git status` by listing it in the repo's
    own .git/info/exclude, which is never committed. Without this, a cloud
    session is told to commit the saved replies as untracked files. Does nothing
    outside a repo, if the folder is already ignored, or if you track files in it."""
    def git(*args):
        return subprocess.run(["git", "-C", review_dir, *args], capture_output=True,
                              text=True, encoding="utf-8", timeout=5)
    try:
        where = git("rev-parse", "--show-prefix", "--git-path", "info/exclude")
        if where.returncode:
            return
        prefix, exclude = where.stdout.split("\n")[:2]
        if (not prefix or git("check-ignore", "-q", "latest.md").returncode != 1
                or git("ls-files", ".").stdout.strip()):
            return
        line = "/" + re.sub(r"([\\*?\[])", r"\\\1", prefix)
        exclude = os.path.join(review_dir, exclude)
        have = read_text(exclude) if os.path.exists(exclude) else ""
        if line in have.splitlines():
            return  # a .gitignore rule of yours un-ignores it
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as f:
            f.write(("" if not have or have.endswith("\n") else "\n") + line + "\n")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # no git, or a read-only .git


def save_state(review_dir, state):
    os.makedirs(review_dir, exist_ok=True)
    git_exclude(review_dir)
    write_text(state_path(review_dir), json.dumps(state, indent=2) + "\n")


def settings(review_dir):
    """Effective (enabled, open): /review switches win over environment variables."""
    state = load_state(review_dir)
    enabled = state.get("enabled", not env_flag("REVIEW_DISABLE", 0))
    want_open = state.get("open", env_flag("REVIEW_OPEN", 0))
    return bool(enabled), bool(want_open)


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))  # tolerate a BOM (PowerShell pipes add one)
    review_dir = get_review_dir(data.get("cwd"))
    enabled, want_open = settings(review_dir)
    if not enabled:
        return
    session_id = data.get("session_id") or "?"
    event = data.get("hook_event_name", "Stop")
    if not data.get("transcript_path"):
        if event != "Stop":
            with locked(review_dir):
                note_event(review_dir, session_id, event, data)
            return
        reason = after_thread_turn(review_dir, session_id, bool(data.get("stop_hook_active")))
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
        return
    if event != "Stop":
        return  # the Stop hook reads it all from the transcript
    entries = read_transcript(data.get("transcript_path"))
    prompt, messages = current_turn(entries)
    words = prompt.lower().split()
    phone = phone_on(review_dir, session_id)
    if "#nophone" in words:
        phone = False
    elif "#phone" in words:
        phone = True
    if phone and data.get("stop_hook_active"):
        return  # the phone-page publish this hook asked for; the reply is already saved

    if is_feedback(prompt):
        with locked(review_dir):
            answered = finish_feedback(review_dir, session_id, turn_start(entries))
        if not answered:
            # This /feedback answered no file: nothing was found, or you said
            # not to go ahead. Save nothing, so the files you marked up stay put.
            return

    # Incognito: save nothing for this conversation (/review incognito), this
    # reply (#incognito) or a /review help answer. Checked after the /feedback
    # step above, so a file a /feedback answered is still marked sent rather
    # than left held.
    if ("#incognito" in words or HELP_CMD.match(prompt.strip())
            or incognito_on(review_dir, session_id)):
        return

    # The transcript may not have the final message written yet when the hook fires.
    final = (data.get("last_assistant_message") or "").strip()
    if final and not (messages and messages[-1].endswith(final)):
        messages.append(final)
    reply = format_reply(messages) if messages else ""
    if not reply or len(reply) < env_int("REVIEW_MIN_CHARS", 0):
        return

    with locked(review_dir):
        target, kept = capture(review_dir, session_id, prompt, messages)

    if "#noopen" in words:
        want_open = False
    elif "#open" in words:
        want_open = True
    argv = open_command(target) if want_open and target else None
    if argv:
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    out = {}
    if kept:
        out["systemMessage"] = (
            "claude-review: kept " + " and ".join(kept) + " as you marked it up: a /feedback "
            "showed it to Claude but didn't finish answering. This reply went to history/. "
            "Run /feedback to answer it, or /review release to let it go.")
    own_held = any(k.startswith("sessions/") for k in kept)
    if phone and not own_held:
        import review_phone  # noqa: E402 - only needed in phone mode
        with locked(review_dir):
            reason = review_phone.auto_reason(review_dir, session_id)
        if reason:
            # Ask Claude for one more step: publishing the page. The hook runs
            # again after it with stop_hook_active set, and returns early above.
            out.update({"decision": "block", "reason": reason})
    if out:
        print(json.dumps(out))


def turn_file(review_dir, session_id):
    return os.path.join(review_dir, ".turns", re.sub(r"[^\w-]", "_", session_id) + ".json")


def load_turn(review_dir, session_id):
    """The turn in progress in a project thread: {"prompt", "posts": [{"text",
    "progress"}]}, both optional."""
    try:
        turn = json.loads(read_text(turn_file(review_dir, session_id)))
        return turn if isinstance(turn, dict) else {}
    except (OSError, ValueError):
        return {}


def save_turn(review_dir, session_id, turn):
    path = turn_file(review_dir, session_id)
    if not turn:
        with contextlib.suppress(OSError):
            os.remove(path)
        return
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))
        git_exclude(review_dir)
    write_text(path, json.dumps(turn) + "\n")


def note_event(review_dir, session_id, event, data):
    """A hook other than Stop, in a project thread."""
    tool = data.get("tool_name") or ""
    state = load_state(review_dir)
    # Trial: which hooks run there, with the time each last did.
    state.setdefault("hook_events", {})[f"{event} {tool}".strip()] = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"
    turn = load_turn(review_dir, session_id)
    hidden = incognito_on(review_dir, session_id)
    if event == "UserPromptSubmit":
        prompt = prompt_text({"message": {"content": data.get("prompt") or ""}})
        # Posts already noted stay: you can write while Claude is still working.
        turn["prompt"] = prompt if not hidden or PLUGIN_CMD.match(prompt) else ""
        set_saved(state, session_id, False)
    elif event == "PostToolUse" and tool.endswith("__post_message"):
        state["sees_posts"] = True
        args = data.get("tool_input") or {}
        text = str(args.get("text") or "").strip()
        if text and not hidden:
            turn.setdefault("posts", []).append({"text": text, "progress": args.get("update_type") == "progress"})
    save_state(review_dir, state)
    save_turn(review_dir, session_id, turn)


def set_saved(state, session_id, saved):
    """Note that a thread's reply is saved, so the next Stop leaves it alone.
    Returns whether it was before."""
    sessions = set(state.get("saved_replies", []))
    was = session_id in sessions
    (sessions.add if saved else sessions.discard)(session_id)
    state["saved_replies"] = sorted(sessions)
    return was


def after_thread_turn(review_dir, session_id, again):
    """The end of a turn in a project thread. Saves the reply from the messages
    the other hooks noted. Returns what to ask Claude to do for the phone page,
    or None. again: a Stop hook already made Claude go on once this turn."""
    with locked(review_dir):
        turn = load_turn(review_dir, session_id)
        save_turn(review_dir, session_id, {})
        # Without a prompt, nothing says whether this was the /feedback turn, so
        # count any file a /feedback showed Claude as answered.
        answered = finish_feedback(review_dir, session_id, None)
        state = load_state(review_dir)
        if set_saved(state, session_id, False):
            save_state(review_dir, state)
            return None  # Claude saved it, or this was the page update asked for below
        prompt = turn.get("prompt", "")
        words = prompt.lower().split()
        phone = (phone_on(review_dir, session_id) or "#phone" in words) and "#nophone" not in words
        if ("#incognito" in words or HELP_CMD.match(prompt) or incognito_on(review_dir, session_id)
                or (is_feedback(prompt) and not answered)):
            return None
        import review_phone  # noqa: E402 - imports this module
        posts = turn.get("posts", [])
        if not posts:
            # Nothing was posted, or the hook that notes posts doesn't run here.
            if again or not phone or state.get("sees_posts"):
                return None
            return review_phone.unseen_reason(session_id)
        # Progress updates aren't part of the reply, unless they're all there is.
        messages = [p["text"] for p in posts if not p.get("progress")] or [p["text"] for p in posts]
        if len(format_reply(messages)) < env_int("REVIEW_MIN_CHARS", 0):
            return None
        capture(review_dir, session_id, prompt, messages, keep_orig=True)
        reason = review_phone.auto_reason(review_dir, session_id, review_phone.POSTED_END) if phone else None
        if reason:
            state = load_state(review_dir)
            set_saved(state, session_id, True)
            save_state(review_dir, state)
        return reason


def incognito_on(review_dir, session_id):
    """Whether /review incognito is on for this conversation."""
    return bool(load_state(review_dir).get("incognito_sessions", {}).get(session_id))


def phone_on(review_dir, session_id):
    """Whether /review phone on is set for this conversation."""
    return bool(load_state(review_dir).get("phone_sessions", {}).get(session_id))


def orig_copy(review_dir, session_id, stamp):
    """Untouched copy of a reply that has no transcript to rebuild it from."""
    return os.path.join(review_dir, "history", ".orig",
                        f"{stamp}-{re.sub(r'[^A-Za-z0-9_-]', '_', session_id)[:8]}.md")


def capture(review_dir, session_id, prompt, messages, keep_orig=False):
    """Save the reply. Returns (the latest.md to open, or None if both are held;
    the held files that were left alone, relative to review_dir). keep_orig
    also keeps an untouched copy, for a conversation without a transcript."""
    history_dir = os.path.join(review_dir, "history")
    os.makedirs(history_dir, exist_ok=True)
    now = datetime.datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    own = os.path.join(thread_dir(review_dir, session_id, prompt, messages[0], now), "latest.md")
    latest = os.path.join(review_dir, "latest.md")
    holds = held(review_dir)
    rel = lambda p: os.path.relpath(p, review_dir).replace(os.sep, "/")
    kept = []

    # A file a /feedback showed Claude without finishing its answer is left as is.
    write_own = norm(own) not in holds
    if not write_own:
        kept.append(rel(own))
    # If you annotated the previous reply, keep that version instead of losing it.
    elif is_annotated(own):
        archive(review_dir, own, stamp)
    # The shared latest.md may hold another conversation's reply. If you've marked
    # it up and not sent it yet, leave it for that conversation's /feedback.
    write_latest = True
    if norm(latest) in holds:
        write_latest = False
        kept.append(rel(latest))
    elif is_annotated(latest):
        if owner_of(latest) in (session_id, None) or already_sent(review_dir, latest):
            archive(review_dir, latest, stamp)
        else:
            write_latest = False

    doc = render(prompt, messages, session_id, stamp, now)
    for path, write in ((own, write_own), (latest, write_latest)):
        if write:
            write_text(path, doc)
            write_text(orig_of(path), doc)

    # With both latest.md files held, history/ is the only place the reply goes.
    if env_flag("REVIEW_KEEP_HISTORY", 1) or not (write_own or write_latest):
        name = unique(history_dir, history_name(stamp, prompt, messages[0]))
        write_text(os.path.join(history_dir, name), doc)
        if keep_orig:
            copy = orig_copy(review_dir, session_id, stamp)
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            write_text(copy, doc)
    target = latest if write_latest else own if write_own else None
    return target, kept


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never break the session
        print(f"review_capture: {exc}", file=sys.stderr)
    sys.exit(0)
