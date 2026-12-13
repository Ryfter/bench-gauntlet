# One model per machine (2026-12-12)

Owner decisions: one model at a time on each machine; machines run at the same time;
unloading affects only the machine being benchmarked; runs are meant for idle or
overnight time. Two small models that fit together may be allowed later.

"Same machine" means the same URL host or the same box id (`orchestrate.machine_groups`).
A machine with two GPUs is therefore treated as one card.

## LM Link (added 2026-12-13)
With LM Link connected, a linked machine's loaded model appears in this machine's model
list, over the API too, with nothing to say where it is. Runs with LM Studio targets are
refused then. It is only detected from a computer that is part of the link, and only at
the start of a run; `depth`, `embed` and `baseline` do not check.

## Known limits
- No idle detection. `busy: true` is set by hand.
- LM Studio's load API takes no `parallel` or `ttl`, so a remote load uses that app's
  parallel-slot setting, and a hard-killed run leaves the model loaded there.
  `gauntlet release` only reaches this machine.
- Two separate Gauntlet processes are not prevented from using one card.
- Not yet tried against real LM Studio or Ollama servers.
