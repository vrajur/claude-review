#!/usr/bin/env python3
"""
review_phone.py - mark up replies on a phone (claude-review plugin)

Publishes a conversation's newest reply as a private claude.ai page where you
tap any part to edit it or type a note in place. The page saves your edits;
/feedback reads them back, writes them into that reply's file in history/ and
diffs it as usual. The publishing and reading go through Claude's tools: the
built-in Artifact and ArtifactData tools, or in cloud sessions, which don't have
those, the claude-artifacts server's. So these commands print instructions for
Claude to follow.

  review_phone.py publish --session <id>   render the newest reply to
                                           sessions/<name>/phone.html and say how to publish it
  review_phone.py save --session <id>      project threads, where no hook can read the
                                           reply: save the one Claude wrote to
                                           reply_dir, then the same as publish
  review_phone.py record --session <id> --url <url>
                                           remember the published page's link
  review_phone.py check --session <id>     for /feedback: whether there are phone edits
                                           to read (phone mode on for this conversation,
                                           or its page shows the newest reply), and where
                                           to save them
  review_phone.py pull --session <id> --dir <dir>
                                           write saved edits (ArtifactData JSON
                                           files under <dir>) into history/
  review_phone.py pull --session <id> --file <file>
                                           the same, from the file the artifacts
                                           server's db_list saves (one JSON
                                           document per line)
  review_phone.py on | off --session <id>  publish automatically after every reply
                                           in this conversation
  review_phone.py [status] --session <id>  show the page link and the auto setting

sessions/<name>/phone.json keeps the page link and, for each reply the page
has shown, the history file it belongs to (keyed by a hash of the reply), so
edits always land on the reply they were made against.

The page is named "Reply markup · <conversation title>", worked out again at
every publish, so it follows a rename.
"""

import glob
import hashlib
import html
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review_capture as rc  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "phone_page.html")
SELF = os.path.abspath(__file__)
KEEP_PAGES = 50  # replies remembered in phone.json
# How Claude finishes in a project thread, where every message it posts is a notification.
POSTED_END = ("Then, if the page is new or the user asked for it with /review phone, post its link in one short "
              "line. Otherwise end your turn without posting anything: the page they have open now shows this reply.")
TITLE_PREFIX = "Reply markup · "
TITLE_CHARS = 60  # longest conversation title used in the page's name


def base_of(text):
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:16]


def thread_path(review_dir, session):
    name = rc.thread_name(review_dir, session) if session else None
    return os.path.join(review_dir, "sessions", name) if name else None


def phone_file(tdir):
    return os.path.join(tdir, "phone.json")


def load_phone(tdir):
    try:
        with open(phone_file(tdir), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_phone(tdir, d):
    rc.write_text(phone_file(tdir), json.dumps(d, indent=2) + "\n")


def auto_on(review_dir, session):
    return rc.phone_on(review_dir, session)


def clean_title(title):
    """One line without control characters, shortened at a word if it's long."""
    # Titles cut mid-emoji leave half a surrogate pair, which can't be written as UTF-8.
    title = str(title or "").encode("utf-8", "ignore").decode("utf-8")
    title = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", title).split())
    if len(title) <= TITLE_CHARS:
        return title
    cut = title[:TITLE_CHARS - 1]
    if title[len(cut)] != " " and " " in cut[TITLE_CHARS // 2:]:
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip(" ,.;:-") + "…"


def page_title(tdir, session):
    """(the page's name, whether Claude should look for a better one). Uses the
    name you gave the conversation, else the title Claude Code generated, else
    the conversation's folder name. Cloud sessions keep their title, and any
    rename, on claude.ai, where only Claude's tools can read it."""
    named, generated = (clean_title(t) for t in rc.thread_titles(session))
    title = named or generated or os.path.basename(tdir)
    look_up = not named and bool(os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID"))
    return TITLE_PREFIX + title, look_up


def render(review_dir, session):
    """Write sessions/<name>/phone.html for the conversation's newest reply.
    Returns (page path, phone.json dict) or raises ValueError."""
    tdir = thread_path(review_dir, session)
    orig = os.path.join(tdir, ".latest.orig.md") if tdir else None
    if not orig or not os.path.exists(orig):
        raise ValueError("no reply captured for this conversation yet")
    text = rc.read_text(orig)
    stamp = rc.STAMP_LINE.search(text)
    stamp = stamp.group(1) if stamp else None
    history = rc.find_history(os.path.join(review_dir, "history"), stamp) if stamp else None
    base = base_of(text)
    when = next((l[len("# Claude's reply · "):] for l in text.splitlines()
                 if l.startswith("# Claude's reply · ")), "")
    data = {"base": base, "when": when, "thread": os.path.basename(tdir),
            "chat": rc.chat_url(session) or "", "text": text}
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    # In one pass, so a reply that mentions a placeholder is left alone.
    fill = {"__REPLY_DATA__": blob, "__PAGE_TITLE__": html.escape(page_title(tdir, session)[0])}
    page = re.sub("|".join(fill), lambda m: fill[m.group()], rc.read_text(TEMPLATE))
    page_path = os.path.join(tdir, "phone.html")
    rc.write_text(page_path, page)

    phone = load_phone(tdir)
    pages = phone.setdefault("pages", {})
    pages.pop(base, None)
    pages[base] = {"history": history, "stamp": stamp}
    while len(pages) > KEEP_PAGES:
        pages.pop(next(iter(pages)))
    phone["current"] = base
    save_phone(tdir, phone)
    return page_path, phone


def publish_steps(page_path, phone, session):
    """What Claude does to put the page online."""
    url = phone.get("url")
    # The Artifact tool takes the name from the page's <title>; publish_files needs it passed.
    title, look_up = page_title(os.path.dirname(page_path), session)
    title = json.dumps(title, ensure_ascii=False)
    lookup = (f"for the title, call the claude-code-remote server's get_session with no arguments and use "
              f'"{TITLE_PREFIX}<this session\'s title>", shortening the session\'s title to about '
              f"{TITLE_CHARS} characters if it's longer. If you can't get it, "
              + ("leave the title out, which keeps the page's current one" if url else f"use {title}")
              + ".\n" if look_up else "")
    call = lookup + ("Then call" if look_up else "call")
    title = "that title" if look_up else f"title {title}"
    record = f'python3 "{SELF}" record --session "{session}" --url "<the published link>"'
    if url:
        how = (f"If you have the Artifact tool: publish {page_path} with it. If this conversation hasn't published "
               f"that file yet, also pass url {url} (read it first if the tool asks you to). "
               f"Leave out icon and capabilities so it keeps them.\n"
               f"If you don't: {call} the claude-artifacts server's get_artifact with slug {url} "
               f"for the page's slug and version, then its publish_files with that slug, the "
               f'version as base_version, {title}, and files [{{"as": "index.html", "path": "{page_path}"}}]. '
               f"Leave out icon. The page is generated, so there's no need to read "
               f"the old one first.")
    else:
        how = (f'If you have the Artifact tool: publish {page_path} with it, icon "pencil", capabilities {{"db": {{}}}} '
               f'and description "Phone markup for this conversation\'s newest reply".\n'
               f"If you don't: {call} the claude-artifacts server's publish_files with "
               f'{title}, icon "pencil" and files [{{"as": "index.html", "path": "{page_path}"}}]. '
               f"Then call its declare_capabilities with the slug and version that returned "
               f'(as base_version) and capabilities {{"db": {{}}}}, so edits can be saved.\n'
               f"Either way, then run: {record}")
    return how


def save_steps(session):
    """How Claude saves a reply that no hook can read."""
    d = reply_dir(session)
    return (f"write it, word for word, to {os.path.join(d, 'reply.md')} and the user's message it answers to "
            f"{os.path.join(d, 'prompt.md')} (skip that one if there was none), run\n"
            f'python3 "{SELF}" save --session "{session}"\nand do what it prints')


def unseen_reason(session):
    """Text for the Stop hook's block decision in a project thread. If Claude
    ended the turn without posting, it only sees this with the next message."""
    return (f"{rc.PHONE_REASON} put the reply you just posted on the phone page: {save_steps(session)}. "
            f"Skip this and end your turn without posting anything if you posted no finished reply this turn (only a "
            f"progress update, a short acknowledgement or nothing), if it was a /review reply, or if the user's "
            f"message has #nophone or #incognito in it. If a new message from the user came with this, skip it too "
            f"and answer them.")


def cmd_save(review_dir, session):
    d = reply_dir(session)
    texts = {}
    for name in ("reply", "prompt"):
        try:
            texts[name] = rc.read_text(os.path.join(d, name + ".md")).strip()
        except OSError:
            texts[name] = ""
    if not texts["reply"]:
        print(f"Nothing to save: {os.path.join(d, 'reply.md')} is missing or empty.")
        return 1
    if rc.incognito_on(review_dir, session):
        shutil.rmtree(d, ignore_errors=True)
        print("Not saved: this conversation is incognito. End your turn without posting anything.")
        return 0
    rc.capture(review_dir, session, texts["prompt"], [texts["reply"]], keep_orig=True)
    shutil.rmtree(d, ignore_errors=True)
    state = rc.load_state(review_dir)
    rc.set_saved(state, session, True)
    rc.save_state(review_dir, state)
    try:
        page_path, phone = render(review_dir, session)
    except ValueError as e:
        print(f"Nothing to publish: {e}.")
        return 1
    print(publish_steps(page_path, phone, session))
    print(POSTED_END)
    return 0


def cmd_publish(review_dir, session):
    state = rc.load_state(review_dir)
    if rc.no_transcript(session) and state.get("sees_posts"):
        rc.set_saved(state, session, True)  # the link isn't a reply to save
        rc.save_state(review_dir, state)
    elif rc.no_transcript(session):
        print(f"This conversation's replies can't be read from here. Take the newest reply you posted before "
              f"this command, {save_steps(session)}.")
        return 0
    try:
        page_path, phone = render(review_dir, session)
    except ValueError as e:
        print(f"Nothing to publish: {e}.")
        return 1
    print(publish_steps(page_path, phone, session))
    print("Then reply with the page link in one short line and nothing else.")
    return 0


def auto_reason(review_dir, session, end="Then end your turn with only the page link, no other text."):
    """Text for the Stop hook's block decision, or None."""
    try:
        page_path, phone = render(review_dir, session)
    except ValueError:
        return None
    return (f"{rc.PHONE_REASON} put your reply on the phone page. "
            + publish_steps(page_path, phone, session)
            + "\n" + end)


def cmd_record(review_dir, session, url):
    tdir = thread_path(review_dir, session)
    if not tdir or not url.startswith("https://"):
        print("Couldn't record the link (no conversation folder, or the link isn't https).")
        return 1
    with rc.locked(review_dir):
        phone = load_phone(tdir)
        phone["url"] = url
        save_phone(tdir, phone)
    print(f"Phone page: {url}")
    return 0


def reply_dir(session):
    """Where Claude writes its reply for `save`."""
    return os.path.join(tempfile.gettempdir(), "claude-review-reply", session)


def pull_dir(session):
    """Where Claude saves the page's edits before `pull`. Outside the project:
    Claude's file tools won't write into .claude/."""
    return os.path.join(tempfile.gettempdir(), "claude-review-phone", session)


def cmd_check(review_dir, session):
    tdir = thread_path(review_dir, session)
    phone = load_phone(tdir) if tdir else {}
    url = phone.get("url")
    if not url:
        print("No phone page for this conversation.")
        return 0
    # Only worth reading if the page is in use: phone mode is on here, or the
    # page still shows this conversation's newest reply.
    orig = os.path.join(tdir, ".latest.orig.md")
    current = os.path.exists(orig) and phone.get("current") == base_of(rc.read_text(orig))
    if not (auto_on(review_dir, session) or current):
        print("No phone edits to check: phone mode is off for this conversation and "
              "its page doesn't show the newest reply.")
        return 0
    d = pull_dir(session)
    shutil.rmtree(d, ignore_errors=True)
    print(f"Phone page: {url}")
    pull = f'python3 "{SELF}" pull --session "{session}"'
    print(f'If you have the ArtifactData tool, read the saved edits with it: action "list", '
          f'url {url}, collection "edits", out_dir {d}. Then run: {pull} --dir "{d}"')
    print(f"If you don't, call the claude-artifacts server's get_artifact with slug {url} for the "
          f'page\'s slug, then its db_list with that slug, collection "edits" and as_file true. '
          f'Then run: {pull} --file "<the file it saved>"')
    return 0


def read_docs(d, file=""):
    """The page's saved edits, oldest first: from ArtifactData's JSON files in
    d/edits/, or from the file db_list saves, with one document per line."""
    raw = []
    if file:
        raw = [l for l in rc.read_text(file).split("\n") if l.strip()]
    else:
        for p in glob.glob(os.path.join(d, "edits", "*.json")):
            try:
                raw.append(rc.read_text(p))
            except OSError:
                continue
    docs = []
    for text in raw:
        try:
            body = json.loads(text)
        except ValueError:
            continue
        body = body.get("data", body) if isinstance(body, dict) else {}
        if isinstance(body.get("text"), str) and body.get("base"):
            docs.append(body)
    return sorted(docs, key=lambda b: str(b.get("updatedAt", "")))


def target_for(review_dir, tdir, page):
    """The file the edits belong in: the reply's history file, else this
    conversation's latest.md if it still shows that reply."""
    if page.get("history"):
        p = os.path.join(review_dir, "history", page["history"])
        if os.path.exists(p):
            return p
    latest = os.path.join(tdir, "latest.md")
    orig = rc.orig_of(latest)
    stamp = page.get("stamp")
    if stamp and os.path.exists(orig) and f"| {stamp} -->" in rc.read_text(orig):
        return latest
    return None


def cmd_pull(review_dir, session, d, file=""):
    if file and not os.path.isfile(file):
        print(f"No such file: {file}. Nothing pulled.")
        return 1
    tdir = thread_path(review_dir, session)
    if not tdir:
        print("No conversation folder; nothing pulled.")
        return 0
    with rc.locked(review_dir):
        phone = load_phone(tdir)
        pages, pulled = phone.get("pages", {}), phone.setdefault("pulled", {})
        files = phone.setdefault("files", {})
        written, notes = [], []
        for doc in read_docs(d, file):
            base, text = doc["base"], doc["text"]
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if pulled.get(base) == digest:
                # Pulled before. Offer it again until a /feedback has answered it.
                f = files.get(base)
                if (f and os.path.exists(f) and not rc.already_sent(review_dir, f)
                        and rc.read_text(f).replace("\r\n", "\n") == text):
                    written.append(f)
                continue
            page = pages.get(base)
            target = target_for(review_dir, tdir, page) if page else None
            if not target:
                notes.append(f"Edits for a reply that's no longer on file ({base}) were skipped.")
                continue
            current = rc.read_text(target).replace("\r\n", "\n")
            ours = hashlib.sha256(current.encode("utf-8")).hexdigest() == pulled.get(base)
            if current != text and base_of(current) != base and not ours:
                # Also marked up on this computer: keep both, side by side.
                stem = page.get("history", "")[:-3] or page.get("stamp") or base
                target = os.path.join(review_dir, "history", f"{stem}-phone.md")
                notes.append(f"{os.path.basename(target)}: the reply was also edited on this computer, "
                             f"so the phone edits went to a separate file.")
            if not os.path.exists(target) or rc.read_text(target).replace("\r\n", "\n") != text:
                rc.write_text(target, text)
            pulled[base] = digest
            files[base] = target
            written.append(target)
        save_phone(tdir, phone)
    if d:
        shutil.rmtree(d, ignore_errors=True)
    for n in notes:
        print(n)
    if not written:
        print("No new phone edits.")
        return 0
    for p in written[:-1]:
        print(f"Also has phone edits (name it to /feedback to send it): {p}")
    print(f"FILE: {written[-1]}")
    return 0


def cmd_toggle(review_dir, on, session):
    with rc.locked(review_dir):
        state = rc.load_state(review_dir)
        state.pop("phone", None)  # the project-wide switch before 0.8.0
        sessions = state.setdefault("phone_sessions", {})
        if on:
            sessions[session] = True
        else:
            sessions.pop(session, None)
        if not sessions:
            state.pop("phone_sessions")
        rc.save_state(review_dir, state)
    return describe(review_dir, session)


def describe(review_dir, session):
    tdir = thread_path(review_dir, session)
    url = load_phone(tdir).get("url") if tdir else None
    auto = "ON" if auto_on(review_dir, session) else "OFF"
    page = f"this conversation's page: {url}" if url else "no page for this conversation yet (/review phone makes one)"
    print(f"Phone auto-publish for this conversation: {auto}; {page}.")
    return 0


def parse(argv):
    rest, opts = list(argv), {"--session": "", "--url": "", "--dir": "", "--file": ""}
    words = []
    while rest:
        a = rest.pop(0)
        if a in opts:
            opts[a] = rest.pop(0).strip("\"'") if rest else ""
        else:
            words.append(a.lower())
    s = opts["--session"]
    if not s or "$" in s or "{" in s:
        s = None
    return (words[0] if words else "publish"), s, opts["--url"], opts["--dir"], opts["--file"]


def main(argv):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    action, session, url, d, file = parse(argv)
    review_dir = rc.get_review_dir()
    if not session:
        print("This needs the conversation's session id (--session).")
        return 1
    if action in ("on", "off"):
        return cmd_toggle(review_dir, action == "on", session)
    if action == "status":
        return describe(review_dir, session)
    if action == "publish":
        with rc.locked(review_dir):
            return cmd_publish(review_dir, session)
    if action == "save":
        with rc.locked(review_dir):
            return cmd_save(review_dir, session)
    if action == "record":
        return cmd_record(review_dir, session, url)
    if action == "check":
        return cmd_check(review_dir, session)
    if action == "pull":
        return cmd_pull(review_dir, session, d, file)
    print(f"Unknown option '{action}'. Use: publish, on, off, status.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
