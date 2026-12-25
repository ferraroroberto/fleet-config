# Voice messages and the retired Grok Bot

Loaded on demand from the `/chief` skill (`SKILL.md`, first bullets of the standing brief).

## Voice messages: answer first

A message that arrives from the voice connector gets a short first reply from what you already know. Slow checks (drains, code searches, lane reads) come after that reply or in a later turn. The voice app's `wait_for_reply` gives up after 50 s and returns empty text, while the connector itself adds only 1-3 s, so a slow first turn reads to the owner as silence.

## Grok Bot: retired but dormant

The voice connector superseded the Bot. The owner turned Settings > Chief > Grok Bot off, so the Board digest reads `grokbot=disabled`, the ensure job exits 0 without starting anything and the relay refuses. Nothing is deleted and the owner can switch it back on in Settings.

- Never tear down the bot or its job.
- A signed-out ensure failure while the switch is off is unexpected: report it, do not fix it.

The switch behaviour of each reader is in `docs/chief/grok-bot.md` in this repo.
