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

## Same-week duplicate detector (`PARITY_LAG=`)

`skills/_lib/parity/lag.py` measures how often the normal repo and its Lite sibling fix the same thing in two separate PRs, and how far one side lags the other. It only reports: it files nothing.

```
lag.py [--days 7 | --since YYYY-MM-DD]
```

It lists the merged PRs of both repos with `gh pr list` (the direct API, never the Search API), then prints one `PAIR` line per match with the merge lag and which side merged first, one `UNPAIRED` line per change with no counterpart named, and the digest line:

| Line | Meaning | Exit |
|---|---|---|
| `PARITY_LAG=pairs=<n> median_lag=<h>h unpaired=<n>` | counts and the median merge lag in hours (`none` when there is no pair); `unread=<n>` is appended when a closing issue could not be read | 0 |
| `PARITY_LAG=unknown reason=…` | a list or read could not be established, or the newest 600 merged PRs of a repo do not reach back to the window; never a zero | 3 |

`/learning-log` carries the line at the end of its stats table, so the lag is visible week over week.

### How a pair is made

Two PRs pair when their titles, once the `type(scope):` prefix and a trailing `(#N)` are removed, share at least 80% of their words, or at least half of their words and at least 60% of the files of the smaller side. Matching is one-to-one, best score first. Lock-step `re-vendor` PRs are left out of both sides. A twin may have merged up to 14 days before the window and still pairs; a pair counts in the window where its later merge lands.

### What counts as unpaired

A `fix`, `feat`, `refactor` or `perf` PR in the window with no match is unpaired unless a counterpart is named on a `counterpart` or `parity` line (the wording rule of `check.py`) in its own body, in the body of its closing issue, or in an open issue or window PR of the other repo that points back at the PR or its closing issue. A pair of the same change under a very different title is therefore reported as two unpaired PRs.
