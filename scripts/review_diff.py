#!/usr/bin/env python3
"""
review_diff.py - backs the /feedback command (claude-review plugin)

  review_diff.py [file | stamp | words from the filename] [--open <path>]
                 [--phone <path>] [--session <id>]

Works out which reply you marked up, finds the untouched original, and prints a
diff for Claude to respond to.

--session is the conversation running /feedback. Without it, the script looks
for the transcript that just sent a /feedback command.

A file you name (a path, a stamp like 203155, or words from a history filename
like "brainstorm"; the most recently edited match wins) is used as is.
Otherwise these are the candidates, best first (only files you've changed and
not sent yet):
  1. --open <path>: the file open in your editor
  2. this conversation's sessions/<name>/latest.md
  3. latest.md, unless it holds another conversation's reply
  4. --phone <path>: the file `review_phone.py pull` wrote your phone edits to
and, only if none of those has edits, the most recently edited file in
history/, this conversation's first.

If more than one candidate has edits, or a latest.md doesn't hold this
conversation's newest reply, the script prints a summary of each with a
recommendation and exits with status 2 without a diff: Claude asks you which
to use and runs it again naming that file.

The file it diffs is "pending" until the /feedback reply finishes; the Stop
hook then marks it sent (see review_capture.finish_feedback).

Where the original comes from:
  latest.md                  .latest.orig.md next to it
  history/<name>-annotated   history/<name>.md
  history/<name>.md          rebuilt from the session transcript (Claude Code
                             deletes transcripts after cleanupPeriodDays, 30 by
                             default; after that only your markup can be found),
                             or history/.orig/ if it never had a transcript

For a history file, your marks and # Feedback notes are added to feedback.md,
the same as the Stop hook does when it archives an annotated latest.md.
"""

import datetime
import difflib
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review_capture as rc  # noqa: E402

# A history file saved by the hook has a modification time within a moment of
# its stamp; anything later means you've edited it.
EDIT_GRACE_SECONDS = 10
STAMP = re.compile(r"^(\d{8}-\d{6})")


def parse_args(argv):
    target, opts, rest = [], {"--open": "", "--session": "", "--phone": ""}, list(argv)
    while rest:
        a = rest.pop(0)
        if a in opts:
            opts[a] = rest.pop(0) if rest else ""
        else:
            target.append(a)
    clean = lambda s: s.strip().strip("\"'").lstrip("@")
    return (clean(" ".join(target)), clean(opts["--open"]), clean(opts["--session"]),
            clean(opts["--phone"]))


def tail_entries(path, size=512 * 1024):
    """Transcript entries from the end of a file, without reading all of it."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - size))
        lines = f.read().decode("utf-8", "replace").splitlines()[1:]  # first may be cut off
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def guess_session(within=300):
    """Id of the conversation that just sent /feedback, for when the skill
    couldn't pass it: the newest recent transcript whose last prompt is one."""
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    now = time.time()
    recent = [p for p in glob.glob(os.path.join(config, "projects", "*", "*.jsonl"))
              if now - os.path.getmtime(p) < within]
    for path in sorted(recent, key=os.path.getmtime, reverse=True):
        try:
            entries = tail_entries(path)
        except OSError:
            continue
        last = next((e for e in reversed(entries) if rc.is_prompt(e)), None)
        if last and re.match(r"/(?:[\w-]+:)?feedback\b", rc.prompt_text(last)):
            return os.path.basename(path)[:-len(".jsonl")]
    return None


def current_session(given):
    # An unsubstituted ${CLAUDE_SESSION_ID} arrives empty or as the literal text.
    if given and "$" not in given and "{" not in given:
        return given
    return guess_session()


def thread_latest(review_dir, session):
    name = rc.thread_name(review_dir, session) if session else None
    return os.path.join(review_dir, "sessions", name, "latest.md") if name else None


def all_thread_latests(review_dir):
    return glob.glob(os.path.join(review_dir, "sessions", "*", "latest.md"))


def stamp_time(name):
    m = STAMP.match(name)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
    except ValueError:
        return None


def history_files(history_dir):
    try:
        return [n for n in os.listdir(history_dir) if n.endswith(".md") and STAMP.match(n)]
    except OSError:
        return []


def has_changes(review_dir, path):
    """Cheap check that you've marked this file up and not sent it yet."""
    if rc.already_sent(review_dir, path):
        return False
    if os.path.basename(path) == "latest.md":
        return rc.is_annotated(path)
    name = os.path.basename(path)
    if name.endswith("-annotated.md"):
        return True
    made = stamp_time(name)
    return bool(made) and os.path.getmtime(path) - made.timestamp() > EDIT_GRACE_SECONDS


def resolve(arg, review_dir, session):
    """Path for what you typed, or None."""
    history_dir = os.path.join(review_dir, "history")
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    for base in (project, review_dir, history_dir):
        p = os.path.join(base, arg)  # an absolute arg ignores base
        if os.path.isfile(p):
            return os.path.normpath(p)
    if arg.lower() in ("latest", "latest.md"):
        own = thread_latest(review_dir, session)
        return own if own and os.path.exists(own) else os.path.join(review_dir, "latest.md")
    words = arg.lower().split()
    matches = [os.path.join(history_dir, n) for n in history_files(history_dir)
               if all(w in n.lower() for w in words)]
    return max(matches, key=os.path.getmtime) if matches else None


def candidates(review_dir, open_file, session, phone_file):
    """[(path, where it comes from)] for files with unsent edits, best first."""
    found = []

    def add(path, why):
        if path and os.path.isfile(path) and has_changes(review_dir, path):
            path = os.path.normpath(path)
            if all(rc.norm(path) != rc.norm(p) for p, _ in found):
                found.append((path, why))

    add(open_file, "open in your editor")
    add(thread_latest(review_dir, session), "this conversation's latest.md")
    latest = os.path.join(review_dir, "latest.md")
    if not session or rc.owner_of(latest) in (session, None):
        add(latest, "the shared latest.md")
    if not session:  # can't tell which conversation this is: any marked-up latest.md
        for p in sorted(all_thread_latests(review_dir), key=os.path.getmtime, reverse=True):
            add(p, "a conversation's latest.md")
    add(phone_file, "your phone edits")
    return found


def edited_history(review_dir, session):
    """The most recently edited history file you haven't sent, this
    conversation's first, or None."""
    # -annotated copies are archives the Stop hook already logged; name one to use it.
    history_dir = os.path.join(review_dir, "history")
    edited = [p for p in (os.path.join(history_dir, n) for n in history_files(history_dir))
              if not p.endswith("-annotated.md") and has_changes(review_dir, p)]
    # Newest first, but this conversation's replies before other conversations'.
    edited.sort(key=os.path.getmtime, reverse=True)
    if session:
        edited.sort(key=lambda p: rc.session_of(rc.read_text(p)) != session)
    for p in edited:
        # A newer modification time can also come from copying or syncing, so
        # confirm the content really differs before choosing a file.
        original, _ = original_of(review_dir, p)
        if original is not None and original == rc.read_text(p):
            rc.mark_sent(review_dir, p)  # untouched: don't check it again
            continue
        return p
    return None


def reply_text(path):
    """The reply as it was captured: a latest.md's untouched copy, else the file."""
    if os.path.basename(path) == "latest.md" and os.path.exists(rc.orig_of(path)):
        return rc.read_text(rc.orig_of(path))
    return rc.read_text(path)


def not_newest(review_dir, path, session):
    """Why a latest.md may not hold the reply you meant, or None. It's fine if
    it holds this conversation's newest reply; /review and /feedback replies
    don't count as newer ones."""
    if not session or os.path.basename(path) != "latest.md":
        return None
    text = reply_text(path)
    owner = rc.session_of(text)
    if owner and owner != session:
        name = rc.thread_name(review_dir, owner) or owner[:8]
        return f"it holds a reply from another conversation ({name})"
    m = rc.STAMP_LINE.search(text)
    tpath = transcript_path(session)
    if not m or not tpath:
        return None
    saved_at = saved_time(m.group(1))
    newer = []
    for e in rc.read_transcript(tpath):
        t = entry_time(e) if rc.is_prompt(e) else None
        if t and t > saved_at:
            p = rc.prompt_text(e)
            if p and not rc.PLUGIN_CMD.match(p):
                newer.append(p)
    if not newer:
        return None
    n = len(newer)
    return (f"this conversation has {n} newer repl{'y' if n == 1 else 'ies'} since this one "
            f"(newest prompt: \"{snip(newer[-1])}\")")


def snip(text, n=60):
    text = " ".join(text.split())
    return text[:n] + ("…" if len(text) > n else "")


def summary(review_dir, path):
    """One line on what you changed in a file: the reply it holds, how much
    changed and the first marks."""
    annotated = rc.read_text(path)
    original, _ = original_of(review_dir, path)
    when = re.search(r"^# Claude's reply · (.+)$", annotated, re.MULTILINE)
    prompt = re.search(r"^# Your prompt\n\n> (.*)$", annotated, re.MULTILINE)
    parts = []
    if when:
        parts.append(f"reply from {when.group(1)}")
    if prompt and prompt.group(1).strip():
        parts.append(f'to "{snip(prompt.group(1), 50)}"')
    if original is not None:
        changed = sum(1 for l in difflib.unified_diff(original.splitlines(), annotated.splitlines(), n=0)
                      if l[:1] in "+-" and not l.startswith(("+++", "---")))
        parts.append(f"{changed} changed line{'s' if changed != 1 else ''}")
        before = {m for _, m in rc.marks_in(rc.split_feedback(original)[0])}
        body, notes = rc.split_feedback(annotated)
        marks = [m for _, m in rc.marks_in(body) if m not in before]
        if marks:
            parts.append(f"{len(marks)} mark{'s' if len(marks) != 1 else ''}, e.g. "
                         + ", ".join(snip(m, 40) for m in marks[:2]))
        if notes:
            parts.append(f'# Feedback: "{snip(notes, 50)}"')
    return "; ".join(parts)


def ask(review_dir, found, session):
    """Print the candidates for Claude to ask you about."""
    rel = lambda p: os.path.relpath(p, review_dir).replace(os.sep, "/")
    warnings = [not_newest(review_dir, p, session) for p, _ in found]
    if len(found) > 1:
        print("ASK: more than one file has edits you haven't sent.")
    else:
        print("ASK: this file may not be the reply you meant to send.")
    for i, ((path, why), warn) in enumerate(zip(found, warnings), 1):
        print(f"{i}. {rel(path)} ({why}): {summary(review_dir, path)}")
        if warn:
            print(f"   Check: {warn}.")
    best = next((i for i, w in enumerate(warnings) if not w), None)
    if best is None:
        print("Recommended: none for sure. Every file has a check above; ask before using any.")
    else:
        why = "it holds this conversation's newest reply" if found[best][0].endswith("latest.md") else "it ranks first"
        print(f"Recommended: {best + 1}. {rel(found[best][0])}, because {why}.")
    print("Paths are inside " + review_dir + ". Ask me which to use, then run this script again "
          "with that file's full path as the argument.")


def waiting_elsewhere(review_dir, session):
    """Marked-up latest.md files that belong to other conversations."""
    files = [os.path.join(review_dir, "latest.md")] + all_thread_latests(review_dir)
    return [os.path.relpath(p, review_dir).replace(os.sep, "/") for p in files
            if os.path.exists(p) and has_changes(review_dir, p) and rc.owner_of(p) != session]


transcript_path = rc.transcript_path


entry_time = rc.entry_time


def saved_time(stamp):
    """When a reply was saved, from its stamp. The stamp drops the fraction of a
    second, so allow a second: the prompt it answers can be later than the stamp
    itself, but no prompt after the reply comes that quickly."""
    return (datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").astimezone()
            + datetime.timedelta(seconds=1))


def rebuild(text):
    """(original, None) rebuilt from the transcript, or (None, reason)."""
    m = rc.STAMP_LINE.search(text)
    session = rc.session_of(text)
    if not m or not session:
        return None, "the file has no session line to find its transcript by"
    stamp = m.group(1)
    path = transcript_path(session)
    if not path:
        return None, "its session transcript is gone (Claude Code deletes them after cleanupPeriodDays)"
    saved_at = saved_time(stamp)
    entries = rc.read_transcript(path)
    prompts = [i for i, e in enumerate(entries) if rc.is_prompt(e)]
    # The turn is the last prompt sent before the reply was saved, up to the next prompt.
    start = None
    for i in prompts:
        t = entry_time(entries[i])
        if t and t <= saved_at:
            start = i
    if start is None:
        return None, "couldn't find the reply in its session transcript"
    end = next((i for i in prompts if i > start), len(entries))
    prompt, messages = rc.current_turn(entries[:end])
    if not messages:
        return None, "couldn't find the reply in its session transcript"
    return rc.render(prompt, messages, session, stamp, saved_at), None


def original_of(review_dir, path):
    """(original text or None, where it came from / why it's missing)."""
    name = os.path.basename(path)
    if name == "latest.md":
        orig = rc.orig_of(path)
        if os.path.exists(orig):
            return rc.read_text(orig), ".latest.orig.md"
        return None, ".latest.orig.md is missing"
    if name.endswith("-annotated.md"):
        plain = os.path.join(os.path.dirname(path), name[: -len("-annotated.md")] + ".md")
        if os.path.exists(plain):
            return rc.read_text(plain), f"history/{os.path.basename(plain)}"
    annotated = rc.read_text(path)
    stamp, session = rc.STAMP_LINE.search(annotated), rc.session_of(annotated)
    if stamp and session:
        copy = rc.orig_copy(review_dir, session, stamp.group(1))
        if os.path.exists(copy):
            return rc.read_text(copy), "the copy kept in history/.orig/"
    text, why = rebuild(annotated)
    return (text, "rebuilt from the session transcript") if text else (None, why)


def log_history(review_dir, path, digest=None):
    """Add your marks in a history file to feedback.md, once per version of the
    file, and mark it sent. digest is the version Claude was shown."""
    if rc.already_sent(review_dir, path):
        return
    annotated = rc.read_text(path)
    original, _ = original_of(review_dir, path)
    owner = rc.session_of(annotated)
    thread = rc.thread_name(review_dir, owner)
    entry = rc.log_entry(annotated, original or "", os.path.basename(path), thread, rc.chat_url(owner))
    if entry:
        rc.append_log(review_dir, entry)
    rc.mark_sent(review_dir, path, digest)


def main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a code page
    except AttributeError:
        pass
    arg, open_file, session, phone_file = parse_args(argv)
    review_dir = rc.get_review_dir()
    with rc.locked(review_dir):
        return run(review_dir, arg, open_file, current_session(session), phone_file)


def run(review_dir, arg, open_file, session, phone_file=""):
    if arg:
        path = resolve(arg, review_dir, session)
        if not path:
            print(f"No file matches '{arg}' (looked for a path, then history/ filenames containing those words).")
            return 1
    else:
        found = candidates(review_dir, open_file, session, phone_file)
        if len(found) > 1 or (found and not_newest(review_dir, found[0][0], session)):
            ask(review_dir, found, session)
            return 2
        path = found[0][0] if found else edited_history(review_dir, session)
    if not path:
        print("Found nothing marked up in this conversation's latest.md, the shared latest.md, "
              "your phone edits or history/ that hasn't been sent yet.")
        others = waiting_elsewhere(review_dir, session) if session else []
        if others:
            print("Marked up, from other conversations (run /feedback there, or name the file here): "
                  + ", ".join(others))
        return 1

    annotated = rc.read_text(path)
    original, source = original_of(review_dir, path)
    print(f"Annotated file: {path}")
    if original is None:
        print(f"Original: not available - {source}.")
        print("Work from the markup and the # Feedback notes; plain rewrites can't be told apart from the original.")
    else:
        print(f"Original: {source}")
        diff = list(difflib.unified_diff(original.splitlines(True), annotated.splitlines(True),
                                         "original", "annotated", n=2))
        print("".join(diff) if diff else "No differences from the original.")
    if session:
        # Marked sent by the Stop hook once your /feedback reply finishes; until
        # then it's held, so a reply that's interrupted doesn't lose your notes.
        rc.add_pending(review_dir, session, path)
    elif os.path.basename(path) == "latest.md":
        rc.mark_sent(review_dir, path)  # can't tell which conversation: the old way
    else:
        log_history(review_dir, path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
