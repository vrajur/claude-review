# claude-review

A Claude Code plugin for marking up Claude's replies like a draft.

After every reply, a Stop hook saves it to `.claude/review/latest.md` (plus an
untouched copy and a history). Annotate the file, then run `/feedback` and
Claude responds to each mark in order.

| Markup | Meaning |
|---|---|
| `==text==` | highlight: this matters / agree / say more |
| `%%comment%%` | your note on the text just before it |
| `~~text~~` | disagree / cut this |
| any other edit | treated as a correction or preference |

For notes on the reply as a whole, write under the `# Feedback` heading at the
bottom of the file.

When the next reply replaces `latest.md`, your annotated copy is archived in
`history/`, and the marks you added plus your `# Feedback` notes are appended
to `.claude/review/feedback.md`, so you can look back over everything in one
place.

## Which file `/feedback` reads

Without a file named, `/feedback` looks at these, in order, and uses the ones
you've edited and not sent yet:

1. the file open in your editor
2. this conversation's `sessions/<name>/latest.md`
3. the shared `latest.md`, unless it holds another conversation's reply
4. your phone edits, if phone mode is on for this conversation or its page
   shows the newest reply

If only one has edits, it's used. If several do, Claude lists them, with the
reply each one holds, how much you changed and your first marks, recommends
one, and asks which to use. It also asks before using a `latest.md` that
doesn't hold this conversation's newest reply (`/review` and `/feedback`
replies don't count). If none has edits, the most recently edited file in
`history/` is used, this conversation's first.

A file counts as sent only when Claude's `/feedback` reply finishes. If you
stop the reply partway, the file is held: later replies go to `history/` and
leave it as it is, until a `/feedback` answers it or `/review release` lets it
go. A `/feedback` that answers nothing (nothing found, or you said not to go
ahead) saves no reply, so it can't replace a file you've marked up.

## Several conversations at once

Each conversation also keeps its newest reply in its own folder, named after
the date and its first prompt:
`sessions/1116-refactor-the-auth-flow/latest.md`. With two conversations
running, mark up each one's own file. `/feedback` in a conversation looks at
its own file first, so the two never pick up each other's notes.

`latest.md` still shows the newest reply from any conversation. If you mark it
up, it waits for you: replies from other conversations go only to their own
folders until you run `/feedback` in the conversation it belongs to.
`/review status` shows the current conversation's folder.

## Mark up an older reply

Every reply is also saved in `history/`, named after the time and the first
few words of your prompt, e.g. `20261116-101204-can-we-start-by-brainstorming.md`.
To respond to an older reply, find it (in VS Code: Ctrl+P, then `hist brainstorm`),
mark it up in place, and run `/feedback`. There's nothing to copy: `/feedback`
uses the file you have open (see above). You can also name the file:
`/feedback brainstorm`, `/feedback 101204` or a full path.

`/feedback` rebuilds the untouched original from the session transcript, so it
sees plain edits as well as markup. Claude Code deletes transcripts after
`cleanupPeriodDays` (30 by default); for older replies only your markup and
`# Feedback` notes are picked up.

All three markup styles render natively in Obsidian (`%%…%%` is Obsidian's comment syntax:
visible while editing, hidden in reading view).

## Mark up on your phone

When you're driving a session from the Claude app with Remote Control,
`/review phone` puts this conversation's newest reply on a private claude.ai
page. Tap any part to edit it or type your thoughts in place; **Highlight**,
**Note** and **Cut** wrap the selection in the usual markup, and words you add
show in green. Edits save as you type. Then send `/feedback` as usual: it reads
the page's saved edits, writes them into that reply's file in `history/` and
diffs it like any other markup. Your notes end up in the same place as ones
made in VS Code, so you can start on the phone and finish at your desk.

Each conversation keeps one page link (in `sessions/<name>/phone.json`), and
edits are saved per reply, so publishing a newer reply doesn't lose notes you
made on an older one. If you also marked up the same reply on your computer,
the phone edits go to a separate `history/<name>-phone.md` instead of
overwriting yours.

The page is named after the conversation, e.g. "Reply markup · Refactor the auth
flow", so you can tell your artifacts apart. It uses the name you set with
`/rename`, else the generated title (in cloud sessions, the one claude.ai
shows), else the conversation's folder name. If you rename the conversation, the
page's name follows the next time it's published. Anyone you share the page with
sees that name.

`/review phone on` publishes the page after every reply in this conversation,
so there's nothing to type. Other conversations aren't affected. That costs one
short extra step per reply, in which Claude publishes the page and answers with
its link. `/review phone off` stops it; `#nophone` or `#phone` in a prompt skips
or forces it for that reply. `/feedback` reads the page only while phone mode is
on for the conversation or the page shows its newest reply.

`feedback.md` entries, and the phone page, link back to the conversation when
it's a Remote Control or cloud session. Set `REVIEW_CHAT_URL` if that link's format
ever changes (`{id}` stands for the session id).

## Install

Needs `python3` on PATH (macOS has it; on Windows use python.org, pyenv-win or
the Store build).

```
/plugin marketplace add <path-or-git-url-of-this-repo>
/plugin install claude-review@claude-review
```

Then restart Claude Code (or open `/hooks`) so the hook loads.

The review folder is kept out of git: the plugin adds it to the repo's
`.git/info/exclude`, which is never committed. It leaves that alone if the folder
is already ignored or you track files in it.

## Cloud sessions

Plugins installed on your computer don't carry over to Claude Code cloud
sessions (the ones you start from the Claude app or claude.ai/code). Use either:

- **Your claude.ai account.** At claude.ai/customize/plugins, choose Add > Add
  marketplace, enter this repo as `<owner>/<repo>`, and add the plugin from it.
  Turn on **Sync automatically** for the marketplace to get new versions, or
  select **Check for updates** there.
- **The cloud environment's setup script** (its result is cached for about two
  days, so new versions arrive later):

  ```
  claude plugin marketplace add <owner>/<repo>
  claude plugin install claude-review@claude-review
  ```

Then start a new session. There's no editor in a cloud session, so mark replies
up with `/review phone`.

In a claude.ai project thread, the plugin's hook can't read Claude's replies, so
it saves the messages Claude posts instead (without its progress updates). In a
thread that started before version 0.11.0, only replies put on the phone page
are saved: with `/review phone on`, the hook asks Claude to put each finished
reply there right after posting it, and Claude has to write it out a second
time, which uses more tokens. `/review phone` does that once, for the newest
reply.

`.claude/review/` lives in the session's container and is lost when that is
reclaimed after a period of inactivity. Edits saved on the phone page survive,
but `/feedback` can no longer match them to a reply, so send `/feedback` before
leaving a session for long.

## Configure

Optional, in the `env` block of `~/.claude/settings.json`:

```json
"env": {
  "REVIEW_OPEN": "1",
  "REVIEW_MIN_CHARS": "200"
}
```

| Variable | Default | Effect |
|---|---|---|
| `REVIEW_DIR` | `.claude/review` | where files go (relative to the project, or absolute) |
| `REVIEW_OPEN` | `0` | `1` opens `latest.md` after each reply |
| `REVIEW_OPEN_CMD` | VS Code (`code -r`) | command to open it with; the file path is appended |
| `REVIEW_MIN_CHARS` | `0` | skip replies shorter than this |
| `REVIEW_KEEP_HISTORY` | `1` | archive every reply in `history/` |
| `REVIEW_INCLUDE_PROMPT` | `1` | quote your prompt at the top |
| `REVIEW_DISABLE` | `0` | `1` turns the hook off |
| `REVIEW_CHAT_URL` | `https://claude.ai/code/{id}` | link to a Remote Control or cloud conversation, used in `feedback.md` and on the phone page |

## Switch it on and off

`/review` changes settings for the current project. It stores them in
`<REVIEW_DIR>/.state.json`, and they take precedence over the variables above:

| Command | Effect |
|---|---|
| `/review off` / `/review on` | stop / resume capturing replies |
| `/review noopen` / `/review open` | stop / resume opening `latest.md` after each reply |
| `/review view` | open this conversation's newest reply now |
| `/review clear` | delete the archived replies in `history/` and the `sessions/` folders |
| `/review status` | show the current settings, where they come from, and this conversation's folder |
| `/review reset` | forget the switches, back to the `REVIEW_*` variables |
| `/review release` | let go of files an interrupted `/feedback` left held |
| `/review incognito` / `/review incognito off` | stop / resume saving this conversation's replies |
| `/review help [question]` | explain how the plugin works, or answer a question about it |
| `/review phone` | put this conversation's newest reply on a page to mark up on your phone |
| `/review phone on` / `/review phone off` | publish that page after every reply in this conversation, or stop |

Per message: put `#noopen` in your prompt to skip opening for that reply, or
`#open` to force it. These win over everything else.

## Incognito

`/review off` stops saving replies for the whole project. To leave one
conversation out while others go on saving, run `/review incognito` in it:
nothing from it reaches `latest.md`, `history/`, `feedback.md` or the phone
page until `/review incognito off`. For a single reply, put `#incognito` in
your prompt. `/review help` answers are always incognito. A `/feedback` you run while incognito still marks the file it
answered as sent; its own reply just isn't saved.

Tip: in VS Code, set `"workbench.editor.revealIfOpen": true` so reopening
`latest.md` reuses its existing tab instead of opening a duplicate.
