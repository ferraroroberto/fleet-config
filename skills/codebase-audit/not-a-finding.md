# What's NOT a finding

Loaded on demand from the `/codebase-audit` skill (`SKILL.md`, "What's NOT a finding"). "Hard rules" and step numbers refer to that file.

Concrete anti-examples. If a candidate finding looks like a **no**,
**drop it** — don't try to find a way to make it count:

- **Bugs.** No: "this *might* race under high concurrency" without a concrete
  scenario; a bug in code already superseded by other in-flight work; one you
  can't point to a *currently reachable* call path for from a real entry point
  — reachability from something that actually runs today is required, not just
  "the line looks wrong." **Yes:** "this will mis-handle empty input because
  line N reads `xs[0]` with no guard" — name the input, the line, the failure.
- **Security.** No: "this input *could* be unsafe somewhere" with no reachable
  sink — the bug bar applies, name the exploitable path. **Yes:** a
  user-controlled value flowing unsanitized into a shell/SQL/eval sink; a
  secret or credential committed in source; a missing authz check on a
  state-changing route; `pickle.loads`/`yaml.load` on untrusted bytes — and it
  takes the step-8b self-heal path, never a public checklist item.

The pattern for both: a concrete failure that something running today can reach.
Anything else, however untidy, is out of scope.
