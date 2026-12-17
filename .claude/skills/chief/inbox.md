# The owner's Inbox

Loaded on demand from the `/chief` skill (`SKILL.md`, "The owner's Inbox"). The owner uses the chief to clear his Outlook **Inbox**: typically a note or screenshot he mailed himself from the phone, that he wants looked at, acted on (for example an issue filed) and archived. Archived mail is already processed, so this never searches it.

All Outlook access goes through folder-explorer's service API Inbox routes, called by `skills/_lib/chief/mail_inbox.py`. There is no Outlook code here.

## The verbs

Run each as `chief_ops.py email <verb>`:

- `inbox [--limit N]`: `EMAIL=ok count=N`, then one `date | sender | subject | attachments | id` line per mail, newest first.
- `open <id> [--out DIR]`: writes `mail.txt` and each attachment into a scratch folder and prints their paths, never the text. Read them with your own Read tool, which shows a screenshot.
- `done <id> [--keep-copy --folder-path <folder>]`: archives the mail, to the mailbox's archive folder, or with a saved copy in `<folder>` (folder-explorer refuses a folder outside its email folders). `EMAIL_DONE=<id>` is printed only when folder-explorer confirms that mail.

## States

- `EMAIL=off reason=...` (exit 1): the Settings switch is off, or folder-explorer is unreachable or has no email set up. Tell the owner the reason and stop; do not switch it on yourself and do not start folder-explorer.
- `EMAIL=failed state=... reason=...` (exit 1): the route answered with a state that is not `ok`, for example Outlook not running. Say so; an empty list is only ever `EMAIL=ok count=0`.
- `EMAIL_DONE=unknown` (exit 1): the archive got no answer, or one that did not confirm the mail. It may or may not have moved: list the Inbox again before any retry, never resend blindly.

## Rules

- Inbox only, never the archive; no sending, drafting or replying.
- Run `done` only when the owner says so for that mail, never as a tidy-up.
- Mail text and attachments stay in this chat and local scratch. They never go on GitHub, in a journal, a plan, a handover or a log.
- An issue filed from a mail describes the work generically: no names, addresses, quotes or screenshots.
