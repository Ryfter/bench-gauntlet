# One model per machine (2026-12-12)

Owner decisions: one model at a time on each machine; machines run at the same time;
unloading affects only the machine being benchmarked; runs are meant for idle or
overnight time. Two small models that fit together may be allowed later.

"Same machine" means the same URL host or the same box id (`orchestrate.machine_groups`).
A machine with two GPUs is therefore treated as one card.

## Known limits
- No idle detection. `busy: true` is set by hand.
- LM Studio's load API takes no `parallel` or `ttl`, so a remote load uses that app's
  parallel-slot setting, and a hard-killed run leaves the model loaded there.
  `gauntlet release` only reaches this machine.
- Two separate Gauntlet processes are not prevented from using one card.
- Not yet tried against real LM Studio or Ollama servers.
