# Part down

Loaded on demand from the `/chief` skill (`SKILL.md`, the event-handling step).

A moving part of the launcher that stayed down (the session host, a channel bot's plugin server) reaches you as a `kind=part-down` event in the same mailbox batch, never as typed text. Contract: `docs/chief-mailbox.md`, "Part events".

```
- part-down <part> since=<first_seen> kind=part-down id=<id> dispatch=-
  reason: <why the supervisor flagged it>
  owner runs: <recover command>
```

A field the producer could not fill reads `-`; the `owner runs:` line is left out when the part has no recipe. The event is a part, not a worker: it has no `sid` and no `exchange`.

- **Relay it, never run it.** The `recover` command is the owner's. A `session-host` restart ends every live session, including yours, so `escalate` the part, the reason, `since` and the command to the owner and do nothing else. A `channel-plugin:<profile>` event is relayed the same way: a `telegram:*` session is never touched.
- **One incident, one relay.** `part-down` carries `first_seen`: a second event for a `<part>` and `first_seen` you already relayed is the same incident, so ack it with no new message.
- **Not confirmed is not recovered.** Silence after the relay does not mean the part came back; say "not confirmed" until the owner or a fresh read of the part says so.
- Journal it (`chief_ops.py note "part-down <part> since <first_seen>: relayed to owner" --kind note`), then ack.
