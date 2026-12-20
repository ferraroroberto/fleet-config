# Resting check (four questions before a branch is handed back or shipped)

Weekly audit findings trace back mostly to recent changes, and the largest class is one copy changed while its mirror is left stale. The independent reviewer judges a branch against its acceptance criteria, not against these questions. So every branch answers four questions about its own diff, at three points: `/issue-start` before fast-mode work is handed back, `/issue-yolo` in its validation phase, and `/issue-finish` before the PR opens.

1. **Second owner.** Did the diff add a second owner of something that already has one (a helper, a poller, a reader, a run tracker)?
2. **Stale mirror.** Did it leave a mirror stale: a docstring, doc, brief or skill text that restates what changed?
3. **Copy, not reuse.** Did it copy instead of reusing an existing helper?
4. **Vendored edit.** Did it edit a vendored file in place?

## The helper

`skills/_lib/resting_check/check.py [repo] [--base REF]` answers what a script can, against the merge-base with the default branch. Committed, staged, unstaged and untracked files all count.

`resting_check/branch_diff.py` is the one reader of that diff (paths, added lines with their numbers, numstat, untracked files); `debug_tags/check.py` and `instruction_delta/delta.py` call it rather than running their own `git diff`.

| Line | Meaning |
|---|---|
| `RESTING_Q4=yes\|no\|unknown` | Question 4, as a fact: a changed path sits under a `.fleet.toml` `[vendored]` dest. Each one is a `VENDORED_EDIT=<path> component=<key>` line. A dest that changed together with its component's `sha` is a re-vendor (`REVENDOR=<key>`), not an edit |
| `RESTING_Q2_HINTS=<n>` | Question 2 leads: each `MIRROR_HINT=<code> doc=<markdown>` is a tracked Markdown file the diff left alone that names a changed code file (by path, last two path parts, or a file name unique in the repo) |
| `RESTING_Q3_HINTS=<n>` | Question 3 leads: each `DUP_NAME=<name> new=<path> existing=<path:line>` is a top-level Python or JavaScript function the diff adds whose name is already defined at top level in another file. Test files and common entry names (`main`, `run`, `report`) are left out |

`unknown` (no merge-base, an unreadable manifest, git failed) is its own state, never `no` or `0`, and the exit code is 3.

## Answering

Question 1, and the docstring and brief side of question 2, have no script; answer them from the diff. For each hint line, open both files and decide. A hint is a place to look, not a verdict. Fix each `yes` before finishing, or keep it and say why.

The PR body carries one line, which `pr_body/check.py` requires (rule `resting-check`):

```
**Resting check:** Q1 no · Q2 no · Q3 yes (<what>: <why it stays, or the follow-up issue>) · Q4 no
```

Each answer is `no`, or `yes` with what it is; a bare `yes` is refused. The checker re-runs question 4 in the `--gate-repo` checkout and refuses `Q4 no` when a vendored file was edited in place. When that answer is unknown, the check is NOT CONFIRMED, never a pass.
