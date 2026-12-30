# PR-body check (one checker for the rules a PR body must keep)

`skills/_lib/pr_body/check.py --pr <PR> --issue <N> | <owner/name#N> [--verdicts <file>]` reads the opened PR through `gh` and holds every body rule that used to be prose. `/issue-finish` step 4 runs it right after `gh pr create` or `gh pr edit` and stops on a refusal; each `REFUSED <rule>: <fix>` line names what to change.

| Rule | Refused when |
|---|---|
| `closing-refs` | GitHub's own `closingIssuesReferences` is not exactly the branch's issue, or is empty without a `Part of #N` / `Progresses #N` line. The keyword matches on substrings, so the prose cannot decide |
| `images` | image markdown, `<img>`, or a GitHub attachment URL. A private repo passes `--allow-images` |
| `attribution` | a claude.ai session link or id, a `Generated with Claude Code` line, a `Co-Authored-By` or `Claude-Session` trailer naming an AI |
| `merge-danger` | no well-formed `**Merge danger:**` line ([merge-danger](merge-danger.md)) |
| `red-first` | the issue is labelled `bug` and `gate_evidence.py check-red` is not `RED` (no failing `red` run recorded, one that passed or never started, or one taken on this very tree) and the body has no `**Red-first:** exempt · <reason>` line. The refusal prints the command to run and how to get the pre-fix tree. The exempt line needs a reason and shows in the PR |
| `mac-nightly` | the recorded gate run printed `MAC_NIGHTLY: unverified` and the body lacks exactly one `**Mac nightly:** unverified (<paths>)` line naming those paths, or it printed none and the body carries a `**Mac nightly:**` line ([gate-evidence](gate-evidence.md)) |
| `resting-check` | no `**Resting check:** Q1 .. · Q2 .. · Q3 .. · Q4 ..` line, a bare `yes` without what it is, or `Q4 no` while `resting_check` finds a vendored file edited in place in the `--gate-repo` checkout ([resting-check](resting-check.md)). An unknown vendored-edit answer is NOT CONFIRMED |
| `removal-pass` | the diff of the `--gate-repo` checkout touches its `## UX surface` paths (the same trigger as the UX-conformance gate) and the body has no `**Removal pass:** cut <what>` or `**Removal pass:** nothing to cut · <reason>` line; a bare `cut` or `nothing to cut` does not count. A repo with no block or `design spec applies: no` is never asked. A diff that cannot be taken, or a block with no readable yes or no, is NOT CONFIRMED |
| `ticked-box` | a ticked box matches no `DONE` verdict in the `acceptance_audit.py` verdicts file and, if it names the gate, `gate_evidence.py check` is not `FRESH` |

**An issue in another repo** (a scaffold port or re-vendor wave: one issue, PRs in several repos) is passed as `--issue owner/name#N`; `--repo` keeps naming the PR's repo. Its labels are read from its own repo, and every closing ref is compared by repo and number. A PR GitHub sees closing nothing needs `Part of owner/name#N` or `Progresses` with that or the issue's URL. A bare `Part of #N` is refused there, because GitHub resolves it in the PR's repo, where it is some other item. Naming the PR's own repo is the same as passing `N`.

Code fences and inline code are not scanned, so a rule can be quoted. Exit 0 passes, 1 refuses, 3 is NOT CONFIRMED: the PR, the verdicts file or a gate record a box leans on could not be read (including the issue's labels, the red record of a bug PR, an unknown Mac nightly state, an unknown vendored-edit answer, or an unknown UX-surface answer), which is never a pass. The check is forward-only; it reads one PR and keeps no baseline.
