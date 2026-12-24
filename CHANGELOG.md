# Changelog

Bump `version` in `.claude-plugin/plugin.json` with every release; Claude Code
only refreshes an installed plugin when the version changes.

## 0.11.1 - 2026-12-24

- The hooks tried out in 0.11.0 do run in project threads, so the parts that
  were only for the trial are gone: the hooks on shell commands and before each
  posted message, and the `hook_events` record. Threads that started on an older
  version keep using the fallback.

## 0.11.0 - 2026-12-24

- Trial: in project threads, hooks note your prompt and the messages Claude
  posts, so replies are saved there without Claude writing them out again. If
  those hooks don't run in threads, phone mode works as in 0.10.0. The project's
  `.state.json` lists the hooks that ran, under `hook_events`.

## 0.10.0 - 2026-12-24

- Phone pages are named after their conversation, "Reply markup · <title>",
  instead of all being called "Reply markup". The title is the one you set with
  `/rename`, else the generated one (in cloud sessions, the one claude.ai
  shows), else the conversation's folder name. It's checked at every publish,
  so a page picks up a rename, and older pages get their new name, the next time
  they're published.
- Phone mode works in claude.ai project threads, where hooks can't read Claude's
  replies: after each reply, the Stop hook asks Claude to save it and put it on
  the page. `/review phone` does the same for the newest reply. Only replies put
  on the page are saved there.
- `/feedback` and `/review` find the review folder from a repo inside the
  project in cloud sessions.

## 0.9.0 - 2026-12-24

- Phone mode works in Claude Code cloud sessions, which don't have the Artifact
  tool: `/review phone` and `/feedback` can use the claude-artifacts server's
  tools instead.
- The review folder is added to the repo's `.git/info/exclude` (never
  committed), so saved replies don't show up as untracked files. Skipped if
  it's already ignored or you track files in it.
- Links back to the conversation work in cloud sessions too.

## 0.8.0 - 2026-12-16

- `/feedback` ranks the files you've marked up: the one open in your editor,
  this conversation's `latest.md`, the shared `latest.md`, then your phone
  edits. If more than one has edits, Claude summarizes each, recommends one and
  asks which to use.
- `/feedback` asks before using a `latest.md` that holds another conversation's
  reply or an older one than this conversation's newest (`/review` and
  `/feedback` replies don't count as newer).
- A file is marked sent only when the `/feedback` reply finishes. If it's
  interrupted, the Stop hook holds the file (later replies go to `history/`)
  until a `/feedback` answers it; `/review release` lets it go. A `/feedback`
  that answers nothing saves no reply.
- `/feedback` reads the phone page only when phone mode is on for the
  conversation or the page shows its newest reply.
- `/review incognito` stops saving the current conversation's replies until
  `/review incognito off`; other conversations keep saving. `#incognito` in a
  prompt skips just that reply.
- `/review help [question]` explains the plugin or answers a question about it.
  Its answers aren't saved, as if incognito.
- `/review phone on` applies to the current conversation only. The old
  project-wide setting is dropped: turn it on again where you want it.

## 0.7.1 - 2026-11-27

- `/feedback` can read phone edits again: they're saved to a temp folder, since
  Claude's file tools won't write into `.claude/`.
- With phone mode on, the diff no longer shows the page-publish step as a
  removed message.
- `/review phone on` / `off` show this conversation's page link instead of
  saying it has none.

## 0.7.0 - 2026-11-27

- Mark up replies on your phone. `/review phone` publishes this conversation's
  newest reply as a private claude.ai page: tap a part to edit it or type a
  note in place, and words you add show in green. `/feedback` reads the saved
  edits, writes them into the reply's history file and diffs it as usual.
- `/review phone on` publishes the page after every reply (the Stop hook asks
  Claude for one extra step); `#nophone` / `#phone` in a prompt skip or force
  it. `/review status` shows the setting and `/review reset` clears it.
- `feedback.md` entries link to the conversation on claude.ai when it's a
  Remote Control session (`REVIEW_CHAT_URL` sets the link format).

## 0.6.0 - 2026-11-16

- Several conversations can run in one project. Each gets its own
  `sessions/<MMDD>-<first words of its first prompt>/latest.md`, so they no
  longer overwrite each other. `latest.md` still shows the newest reply from
  any conversation.
- If you've marked up `latest.md` and not sent it, a reply from another
  conversation no longer replaces it (and no longer hides your notes from
  `/feedback`). It goes only to that conversation's own folder until you run
  `/feedback`.
- `/feedback` looks in its own conversation first: its `sessions/` file, then
  `latest.md` if the reply there is its own, then history files, newest of its
  own first. If it finds nothing, it lists marked-up files waiting in other
  conversations.
- `feedback.md` entries name the conversation they came from.
- `/review view` opens this conversation's newest reply. `/review status` shows
  this conversation's folder. `/review clear` also removes the `sessions/`
  folders.
- `/review reset` forgets only the on/off and open switches, not the record of
  what's been sent.
- Writes are atomic and locked, so two conversations finishing together don't
  corrupt `.state.json` or interleave lines in `feedback.md`.

## 0.5.0 - 2026-11-16

- Mark up any reply in `history/` in place and run `/feedback`; no copying.
  The untouched original is rebuilt from the session transcript, and your
  marks and `# Feedback` notes go into `feedback.md` as usual.
- `/feedback <file>` takes a path, a stamp (`203155`) or words from a history
  filename (`brainstorm`). With no argument it uses the review file open in
  your editor, then `latest.md` if changed, then the most recently edited
  history file not yet sent.
- History files are named `<time>-<first words of your prompt>.md`, so Ctrl+P
  can find them. After a slash command, the first words of the reply are added
  (`<time>-feedback-your-notes-are-all-under.md`), since `/feedback` alone
  tells replies apart. Annotated copies follow: `<same name>-annotated.md`.

## 0.4.1 - 2026-10-26

- `latest.md` captures everything Claude said since your prompt, not just the
  last message. When a reply has several messages (text between tool calls),
  each gets a `## Message N of M` heading, separated by `---`.
- `# Your prompt` shows the prompt that started the turn, including slash
  commands with their arguments (e.g. `/claude-review:feedback ...`), instead
  of falling back to an older typed prompt.

## 0.4.0 - 2026-10-19

- `latest.md` ends with an empty `# Feedback` section for notes on the reply
  as a whole; `/feedback` responds to it last.
- `feedback.md` keeps a running log of your annotations: each time a new reply
  replaces one you marked up, the marks you added and your `# Feedback` notes
  are appended, with a link to the archived copy.
- Annotated copies in `history/` are named after the reply they belong to
  (`<time>-annotated.md`, next to `<time>.md`) instead of the time the next
  reply arrived (`<time>-prev-annotated.md`).

## 0.3.0 - 2026-10-08

- `/review view` opens `latest.md` straight away.
- `/review clear` deletes the archived replies in `history/`.
- `latest.md` is easier to scan: `# Your prompt` and `# Claude's reply · <time>`
  headings, and a one-line legend instead of five.
- Prompts longer than 10 lines show their first 5; the rest is folded into a
  collapsible section.

## 0.2.0 - 2026-10-08

- `/review on | off | open | noopen | reset | status` changes capture and
  auto-open per project, stored in `<REVIEW_DIR>/.state.json` and taking
  precedence over the `REVIEW_*` variables.

## 0.1.1 - 2026-10-08

- Quote the prompt you actually typed when the IDE attaches editor context.

## 0.1.0 - 2026-10-08

- First release: a Stop hook saves each reply to `.claude/review/latest.md`
  (plus an untouched copy and a history), and `/feedback` responds to your
  markup.
- Per-message `#open` / `#noopen` overrides for opening `latest.md`.
