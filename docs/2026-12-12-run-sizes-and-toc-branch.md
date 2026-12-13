# Run sizes, and what came over from `WT-bg-toc-wire` (2026-12-12)

## Run sizes
`quick`, `medium`, `full` (see `batteries/README.md`). Default stays `full`, so existing
commands and the scorecards a router reads do not change meaning. A smaller suite is a
fixed prefix of one ordering, so the three nest and are the same on every machine.

## The branch
Ported as one commit: eight batteries, prompt-lab instruction deltas, topic themes, the
at-a-glance report section and the opt-in ToC planner.

| Difference from the branch | Why |
|---|---|
| `gauntlet dashboard` not ported | second HTML renderer beside `report --html`; two would drift |
| theme `quick` removed | the name now means a run size; one word, one meaning |
| added theme `judging` | the `judge` battery arrived on `master` after the branch forked |
| `--share` covers the new report sections | they read unredacted names |

## Known limits
- `--planner toc` is opt-in and has not been timed on real multi-box runs.
- `orchestrate` has `--suite` and `--theme` but no `--smoke`, `--resume` or `--planner`.
