# Sibling counterpart report (`PARITY=`)

Some fixes belong in two repos, such as an app and its Lite sibling. Filing the counterpart is a habit; `skills/_lib/parity/check.py <repo>#<N>` is the check that says whether the other side has landed. `/issue-finish` runs it after the issue closes and carries the line into its report, so the sibling can be queued straight away.

| Line | Meaning | Exit |
|---|---|---|
| `PARITY=none` | no counterpart is linked | 0 |
| `PARITY=done` | every linked counterpart is closed, completed or not | 0 |
| `PARITY=open <owner/name#N>...` | these counterparts are open; `(also unread: …)` follows when something else could not be read | 0 |
| `PARITY=unknown reason=…` | the issue, a counterpart or the search for one could not be read, or the issue has a `parity` label and no link | 3 |

It is a report, never a blocker.

## What counts as a link

A line that says `counterpart` or `parity` and names an issue in another repo, as a URL, `owner/name#N` or `name#N`. The line may be in this issue's body or comments, or in the sibling's body naming this issue: often only the later-filed side carries it.

The sibling's side is looked up twice, because neither source is complete. GitHub's cross-reference timeline sees URLs and `owner/name#N`; it records nothing for a bare `name#N`, which an issue search finds. Both only propose candidates: the state is read from the issue itself.

## What it cannot see

Prose that claims a counterpart without naming it ("the same sheet exists in the sibling") reads as `none` unless the sibling's body links back. Name the issue on the line to make it count. A same-repo `#N`, a pull-request link and a cross-reference without that wording are not counterparts.
