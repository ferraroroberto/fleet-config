# Fix filed

Loaded on demand from the `/chief` skill (`SKILL.md`, same section name).

A fix the owner files from a Done card on the Board, or from a failed package sync (**Send to chief** on the Packages card), reaches you as a `kind=fix-filed` event in the same mailbox batch, never as typed text:

```
- fix filed <repo>#<n> from <source_repo>#<source_issue> (PR <source_pr>) kind=fix-filed id=<id> dispatch=-
  title: <the filed issue's title>
  url=<the filed issue's url>
  excerpt (board, <n> chars):
  | Filed from the proof judge's doubt on <source_repo>#<source_issue> (PR #<source_pr>): <title>
```

A package sync event has no Done card: its head line reads `from -#- (PR -)`, its title `-`, its excerpt `Filed from a failed package sync gate: <title>`. A field the producer could not fill reads `-`. The event is an issue, not a worker: it has no `sid` and no `exchange`. The owner has already decided this needs a fix, so treat it as queued work, never as a question to put back to him.

- **Read the issue.** `gh issue view <n> --repo <owner>/<repo> --json title,body,labels,state`. A closed issue is already handled: one drawer line, ack.
- **Label check.** A type label (`bug`, `enhancement`, `chore`, `docs`, `refactor`, `test`, `perf`) must be there, since `/issue-start` takes its mode from it. Missing: add the one the body supports (a proof doubt on shipped work is a `bug` unless it asks for new behaviour). `needs-owner` or an Owner check (`chief_ops.py owner-checks`) means it waits on him: park it with its reason instead of dispatching.
- **Brief.** Compose the dispatch brief as for any lane (`dispatch-brief.md`): the issue ref, and the Done card it came from (`source_repo#source_issue`, PR `source_pr`) as context, so the lane reads what was merged and what the owner doubted. Public-safe text only.
- **Brief with no Done card (package sync).** The filed issue's body is the prompt: it names the package, the failing checks and the kept branch. Name no source card. That branch is not pushed and exists only in that repo's local checkout, so tell the lane to work on it (`setup-worktree <repo> <n> <branch>` checks out an existing local branch) instead of cutting a new one, and to stop and report if it is missing.
- **Queue.** Add the row with `chief_ops.py plan add`, at the back of the queue (first in, first out), and dispatch it per the worker cap and the repo occupancy rule; when no slot is free, it waits in the plan, never over the cap. A fix whose source card is still in an active lane goes to that repo's queue behind it.
- **Dedupe.** An open issue that already covers the doubt gets a dated comment and the filed one is closed as a duplicate by the lane that picks it up, never silently by you.

Ack the event once the issue is queued or dispatched, like any other.
