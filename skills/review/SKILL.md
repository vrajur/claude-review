---
name: review
description: Turn reply capture for /feedback on or off, change whether latest.md opens automatically, open this conversation's newest reply now, clear the history and per-conversation folders, let go of files an interrupted /feedback left held, go incognito (stop saving this conversation's replies), put the newest reply on a page you can mark up on your phone, or explain how the plugin works. Usage - /review on | off | open | noopen | view | clear | reset | release | incognito [on | off] | status | phone [on | off | status] | help [question]
disable-model-invocation: true
argument-hint: on | off | open | noopen | view | clear | reset | release | incognito [on | off] | status | phone [on | off | status] | help [question]
---

If the first word of `$ARGUMENTS` is `help`, explain how this plugin works. Read `<skill base directory>/../../README.md` (replacing `<skill base directory>` with the base directory shown above for this skill). If a question follows `help`, answer it from the README; if the README doesn't settle it, look in the scripts under `<skill base directory>/../../scripts/` and say that the answer comes from the code. With no question, give a short overview: the markup, what `/feedback` does and which file it reads, and the `/review` options, each in a line. Use the settings shown by `review_toggle.py status --session "${CLAUDE_SESSION_ID}"` where they matter to the answer. Don't change any files.

If the first word of `$ARGUMENTS` is `phone`, run this with the Bash tool from the project root, replacing `<skill base directory>` with the base directory shown above for this skill and `<rest>` with whatever followed `phone` (nothing if it was just `phone`):

```
python3 "<skill base directory>/../../scripts/review_phone.py" <rest> --session "${CLAUDE_SESSION_ID}"
```

Do what its output says (publishing a page goes through the Artifact tool, or the claude-artifacts server's tools if you don't have it; they may need loading with ToolSearch first. The script names the file, the options and the command to run afterwards), then reply in one short line with the page link or the script's status line, and nothing else.

Otherwise run this:

```
python3 "<skill base directory>/../../scripts/review_toggle.py" $ARGUMENTS --session "${CLAUDE_SESSION_ID}"
```

Then reply with the script's output in one short line and nothing else. Don't change any other files.
