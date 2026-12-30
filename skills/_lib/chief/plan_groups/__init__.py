"""The rules that keep the chief plan's groups true: what a row waits on, read live, and what follows.

`status` and `holds` say where a row stands and why, `history` keeps the finished rows apart, `conditions` is the grammar of a gate, `facts` reads GitHub and Tailscale, `reconcile` moves the rows and
`audit` lists what a person must still settle. `chief_plan.update` runs them on every write
(`docs/chief-plan.md`, "Rules the writer enforces").
"""
