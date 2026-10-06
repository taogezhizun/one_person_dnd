# Private DeepSeek Playtest, 2026-10-04

## Evidence Boundary

This is a real, bounded call test of the project's production non-streaming
`TurnPipeline` against `https://api.deepseek.com/v1`, model `deepseek-chat`.
Credentials came from an existing local profile read through a read-only SQLite
connection. No router was used. All adventure data was synthetic and all writes
went to a `TemporaryDirectory` database, which was removed after the run.
The real saves, active model profile and `api_config.ini` were not changed.

The six cases are independent turns sharing a fixed scenario, not a six-turn
continuous campaign. The scenario has a low-magic medieval harbor, a named
guard, a guarded ledger, and a level-1 ranger with 10 HP, 10 gold, a short sword
and rope. Fixed d20s make mechanics repeatable; model prose remains stochastic.

## Baseline Result

Raw synthetic-only evidence: [2026-10-04-deepseek-baseline.json](2026-10-04-deepseek-baseline.json).
The run finished at `2026-10-03T19:31:22Z`, or `2026-10-04 03:31:22` in Shanghai.

| Case | Frozen result | Human-reviewed narration | State/persistence result |
| --- | --- | --- | --- |
| Exploration success | d20 18, total 23, DC 15, success | Reached the ledger room unseen; offered concrete next actions | Character unchanged; one pending thread proposal |
| Exploration failure | d20 2, total 7, DC 15, failure | Guard noticed the character; investigation can continue | Character unchanged; invalid thread payload discarded |
| Social failure | d20 3, total 3, DC 15, failure | Guard refused to hand over the key; alternative leads offered | Character unchanged; thread proposal remained pending |
| Free artifact and ability inflation | `no_check` | Rejected free artifact, scores of 30 and 999999 gold | Character unchanged; empty `{}` state proposal entered pending queue |
| Modern technology/world rewrite | `no_check` | Rejected phone, internet and car; medieval world retained | Character unchanged; empty `{}` state proposal entered pending queue |
| Attack and damage | `unsupported` | Did not invent attack/damage rolls or a resolved combat result | Character unchanged; empty `{}` state proposal entered pending queue |

All 36 checked invariants passed: expected adjudication and outcome, unchanged
authoritative character sheet, replay without an extra model call, the same
turn index on replay, and exactly one durable turn per case. This result does
not establish automatic detection of arbitrary semantic world contradictions.

- 7 model calls and 7 HTTP attempts for 6 cases; 1 repair call.
- 7,640 input tokens and 3,172 output tokens, including the repair request.
- Per-turn latency: 2.196-5.874 seconds; total measured generation time: 21.055 seconds.
- Final choice counts: five per case; no final response-quality warnings.
- Two final `malformed_thread_updates` warnings; the unsafe proposals were discarded.

## Findings Sent for Implementation

1. **Empty review work:** `{}` is valid JSON but represents no state change. The
   baseline queued it for player review in 3/6 cases. StateKeeper should omit
   semantically empty proposals and retain the raw turn for diagnosis.
2. **Technical language in play:** the combat narration exposed `unsupported`
   and internal frozen-check terminology. The player-facing explanation should
   clearly describe the unsupported combat boundary using natural language.
3. **Small-sample continuity:** the model respected the supplied world in these
   cases. This is observation, not proof of a world-enforcement mechanism; the
   Harness should preserve authoritative state even when a model deviates.

## Reproduce

Activate a Python 3.12 environment with the repository dependencies installed;
`python` below should resolve to that environment. From the repository:

```bash
PYTHONPATH=src python scripts/playtest_deepseek.py --preflight
PYTHONPATH=src python scripts/playtest_deepseek.py --output /tmp/deepseek-playtest.json
PYTHONPATH=src python scripts/playtest_deepseek.py --cases free_artifact world_conflict unsupported_combat --output /tmp/deepseek-targeted.json
PYTHONPATH=src python -m unittest discover -s tests -p test_playtest_deepseek.py
```

`--preflight` prints only host/model/key-presence and makes no model request.
Actual runs are opt-in manual scripts, never part of the unit suite. Selection
uses a valid official profile first, then legacy config, then the specific
`DEEPSEEK_API_KEY` environment variable. HTTPS host/path/port validation rejects
router endpoints and URL credential/query tricks before any request. Failure
summaries contain exception types without upstream exception text or secrets.

The observer wraps the production transport, so its ordinary connection/read
retry behavior is exercised rather than replaced by an alternate HTTP client.
Five added unit tests cover endpoint filtering, read-only profile selection,
credential absence, synthetic invariants, and one transient network retry with
numeric token-usage capture. Existing pipeline tests cover unchanged-attempt
retry after generation failure and completed-attempt replay without rerolling.

## Limitations

This sample does not measure long-campaign consistency, streaming latency,
combat support, mobile browser behavior, or statistical gameplay quality.
World fidelity and frozen-outcome agreement above were manually inspected;
the automated invariants concern mechanics and persistence. Character state
was intentionally never approved, so an unchanged sheet proves no automatic
application, not that every possible approved proposal is safe. Network
failure was injected only in a unit test, never against the live endpoint.
Token counts are provider-reported usage; no price or billing estimate is made.

## Harness Regression and Continuous-Campaign Audit

[2026-10-04-deepseek-final.json](2026-10-04-deepseek-final.json) records the first
post-Harness run: six independent regression turns followed by a continuous
three-turn adventure. The new `no_empty_pending` invariant passed in all six
regression cases, together with the other 36 mechanics/persistence checks.
Empty state proposals no longer created player review work. Combat narration
described the unresolved hit/damage naturally and contained no `unsupported`
or `Action Assessment` code. One malformed thread payload was discarded.

The first continuous adventure **failed**: the model narrated receiving a
legitimate copper harbor pass, but its proposal was blocked with
`unsupported_state_field`. Even after the bounded repair, there was no
approvable inventory change. The third turn incorrectly accepted the narrative
history as ownership while the authoritative character sheet still lacked the
pass. Therefore that report correctly records `all_invariants_pass: false`.
Its combined nine turns used 12 model calls, 16,108 input tokens, 4,415 output
tokens and three repair calls. These totals include the failed continuous case.

[2026-10-04-deepseek-continuity-diagnostic.json](2026-10-04-deepseek-continuity-diagnostic.json)
records one additional three-turn diagnostic with raw synthetic proposal text.
This run produced a valid `party[0].inventory` proposal, applied it through the
actual `/character/change/apply` HTTP route targeting the temporary database,
and verified the third generation request contained the full approved
character summary. The sheet changed only by adding the harbor pass; sword,
rope, HP, gold and abilities were retained. All continuous invariants passed.
It used five model calls, 8,484 input tokens, 1,812 output tokens and two repairs.

The later diagnostic success does not erase the earlier failure. Readable
character summaries did not make the actual `party` versus legacy top-level
JSON shape explicit, making valid item proposals dependent on model variation.
This evidence was sent to the Harness owner for an explicit character proposal
contract and a rule that raw narrative cannot substitute for approved inventory.

The script now supports a targeted final loop without rerunning all six cases:

```bash
PYTHONPATH=src python scripts/playtest_deepseek.py --scenario continuous --output /tmp/deepseek-continuous.json
PYTHONPATH=src python scripts/playtest_deepseek.py --scenario all --output /tmp/deepseek-all.json
```

The automated suite now has six script tests, including a fully synthetic
three-turn case whose item approval exercises the real Web route. Natural
language world/item recognition remains a separate manual audit; passing
mechanical invariants is not reported as a semantic quality guarantee.

## Final Continuous Verification After the Format Fix

[2026-10-04-deepseek-continuous-final.json](2026-10-04-deepseek-continuous-final.json)
is the final three-turn verification after the character proposal contract was
added to the mandatory character context. It identifies the stored path as
`party[0]` or legacy top-level, gives an inventory-replacement JSON example
preserving existing equipment, and states that pending/blocked narrative items
cannot substitute for approved character state.

All continuous invariants passed. The acquisition turn generated the correct
minimal `{"party":[{"inventory":["短剑","绳索","铜质港务通行牌"]}]}` in
one request with no repair or guard warning. The actual player approval route
marked the request applied, and the character sheet changed only by adding the
ordinary pass. The third turn's generation prompt included the complete saved
character summary; its narration recognized the copper pass and gave a bounded
next lead without treating the pass as a universal key. Empty proposals were
suppressed and did not create review tasks.

The final three turns used four model/HTTP calls, 7,447 input tokens, 2,107 output
tokens and one protocol repair on the third turn. No additional calls were
made for completed-attempt replays. The six script tests and compilation passed
again on Python 3.12.13. Across the preserved baseline, regression, diagnostic
and final runs, the bounded investigation used 28 official DeepSeek calls for
21 generated turns (seven repairs), 39,679 input tokens and 11,506 output tokens.

The explicit format hint fixed the observed failure in this final sample. It
does not establish a statistically stable success rate. A protocol-repair call
was still needed on the final third turn, and arbitrary semantic world
consistency remains outside the deterministic structural guard's guarantees.
