---
name: review
description: Turn reply capture for /feedback on or off, change whether latest.md opens automatically, open this conversation's newest reply now, clear the history and per-conversation folders, let go of files an interrupted /feedback left held, or put the newest reply on a page you can mark up on your phone. Usage - /review on | off | open | noopen | view | clear | reset | release | status | phone [on | off | status]
disable-model-invocation: true
argument-hint: on | off | open | noopen | view | clear | reset | release | status | phone [on | off | status]
---

If the first word of `$ARGUMENTS` is `phone`, run this with the Bash tool from the project root, replacing `<skill base directory>` with the base directory shown above for this skill and `<rest>` with whatever followed `phone` (nothing if it was just `phone`):

```
python3 "<skill base directory>/../../scripts/review_phone.py" <rest> --session "${CLAUDE_SESSION_ID}"
```

Do what its output says (publishing a page goes through the Artifact tool, and the script names the file, the options and the command to run afterwards), then reply in one short line with the page link or the script's status line, and nothing else.

Otherwise run this:

```
python3 "<skill base directory>/../../scripts/review_toggle.py" $ARGUMENTS --session "${CLAUDE_SESSION_ID}"
```

Then reply with the script's output in one short line and nothing else. Don't change any other files.
