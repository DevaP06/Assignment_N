# Status

Last updated 2026-12-30.

| Milestone | State | Evidence |
|---|---|---|
| M0 scaffold | Done | Clean virtualenv install from `requirements.txt`; `run.py` starts and `/api/health` answers with no key |
| M1 contract | Done | `test_blueprint.py`, 34 passed; rail derives 8 routes |
| M2 engine | Done | `test_engine.py`, 26 passed; `test_demo.py`, 6 passed |
| M3 Nugen | Done, live generation verified | `test_nugen.py`, 26 passed against simulated replies. Live rail generation matched the expected blueprint exactly (see below) |
| M4 UI | Done | `test_ui.py`, 2 passed in Chrome (golden demo; simulated generation, clarification and error states) |
| M5 readiness | Done | Golden trace on a real `run.py` process, killed and restarted against the same database, state intact |
| M6 optional | Scripts and OpenAPI export built, **two alignments trained, deployed and evaluated live; no improvement measured** | `test_scripts.py`, 9 passed against simulated replies |

103 tests in total: 101 run by default, 2 browser tests are opt-in.

## Nugen steps actually executed

2026-12-29: live, read-only model listing with the real key. 18 base models (10 inference-ready) and 1 aligned model (UNDEPLOYED) returned.

2026-12-29, run by the owner in the UI (reported, not independently logged): a Qwen model answered the conference prompt with an INVALID_BLUEPRINT (no `version`, extra `actions`) and was rejected; Llama-3.3-70B-Instruct returned HTTP 500.

2026-12-29, 10 earlier generation requests sent with the owner's approval, none successful:

| Model | Request | Result |
|---|---|---|
| openai/gpt-oss-120b | conference prompt | HTTP 403, model access requires approval |
| deepseek-ai/DeepSeek-V4.1-Flash | conference prompt | HTTP 403, model access requires approval |
| zai-org/GLM-5.3-Flash | conference prompt | HTTP 403, model access requires approval |
| Llama-3.3-70B-Instruct | conference prompt | HTTP 500 |
| Llama-3.3-70B-Instruct | one short message, no options | HTTP 500 |
| Llama-3.3-70B-Instruct | one short message, streaming | HTTP 500 |
| DeepSeek-V4.1-Flash, DeepSeek-V4-Pro, Kimi-K2.6 | conference prompt, one each | HTTP 500 |
| meta-llama/Llama-3.2-3B-Instruct | conference prompt, 13.5 s | Valid JSON, rejected as INVALID_BLUEPRINT: references written as objects. It also left out `conferences` and released capacity on `check_in` instead of `cancel` |

The bare request also fails, so the 500 does not come from MockFlow's prompt or parameters.

The system prompt then gained one worked example from an unrelated domain (museum tours). All results above used the earlier prompt, v1-c7f366ad.

2026-12-29, alignment run with the owner's approval:

- Knowledge `blueprint-guide.txt` uploaded: `document_01mb14kr3y8cdvdd`, READY.
- Alignment `alignment_01mb14m6ffstvdf7` on meta-llama/Llama-3.2-3B-Instruct: READY, 79 s from created to completed according to Nugen.
- Resulting model: `model_01mb14pd82z2ahef`, deployed, evaluated, then **undeployed** on 2026-12-29.

2026-12-29, prompt v1-17f26039 (final), development prompts, one generation each:

| Prompt | Base meta-llama/Llama-3.2-3B-Instruct | Aligned |
|---|---|---|
| Rail | Exact match, 11.8 s | Exact match, 11.4 s |
| Conference | Rejected, INVALID_BLUEPRINT | Rejected, same output as base |
| Library | Rejected, capacity placed inside workflow | Not run |

2026-12-29, held-out evaluation, 20 generations, no outages (`evaluation/results/20261229T145811Z.md`, not in git):

| Model | JSON /10 | Exact /8 | Clarified /2 | Behavior /2 | Correct /10 | Median latency |
|---|---|---|---|---|---|---|
| Base | 7 | 4 | 0 | 1 | 4 | 10.1 s |
| Aligned | 7 | 3 | 0 | 1 | 3 | 10.5 s |

This alignment did not improve results. One case of difference in ten is too small to say it made them worse. The models ran side by side, so latency is indicative only. These cases have now been seen: any later prompt change makes them a development set.

2026-12-30, second round, run with the owner's approval:

- Fresh held-out cases, `evaluation/cases-v2.json`, written before any change in this round.
- Two longer prompts (a workflow-only example, a clarification example, a list of unsupported features) broke the rail example, so v1-17f26039 was restored. It is the prompt used for every score on this page.
- One model repair (`POST /api/drafts/repair`) was tried on 4 real rejected outputs from the base model: 0 of 4 passed.
- 70 validated description/answer pairs (`nugen/training.jsonl`) uploaded: `document_01mb2pq5p1sywkw2`. Alignment `alignment_01mb2pqf192yy1j0` READY.
- Resulting model: `model_01mb2pt3npnk18gp`, **DEPLOYED and still running**. Remove it with `scripts\align.py --undeploy --execute`.
- Development prompts on that model: rail exact match (11.3 s), library and conference rejected.

Held-out evaluation on cases-v2, 20 generations, no outages (`evaluation/results/20261230T053315Z.md`, not in git):

| Model | JSON /10 | Exact /8 | Clarified /2 | Behavior /2 | Correct /10 | Median latency |
|---|---|---|---|---|---|---|
| Base | 8 | 4 | 0 | 1 | 4 | 6.8 s |
| Aligned on pairs | 8 | 4 | 0 | 1 | 4 | 6.5 s |

No measured improvement; 7 of 10 answers were identical to the base. In both evaluations every wrong answer was rejected by validation, so none could be launched. Both case sets have now been seen.

## PRD test matrix

| ID | Where |
|---|---|
| T01, T02 | `test_blueprint.py`; renamed domain in `test_engine.py::test_engine_has_no_domain_names` |
| T03, T04, T12 | `test_nugen.py` |
| T05, T10 | `test_demo.py`; every fixture fails on any provider call |
| T06 | `test_engine.py::test_last_unit_race`, 10 rounds, one connection per request |
| T07 | `test_engine.py::test_failure_between_decrement_and_insert_rolls_back` |
| T08, T09 | `test_engine.py` |
| T11 | `test_ui.py`; an HTTP client stands in for Postman, which was not opened |

## Decisions

- Static HTML/JS instead of React, which the PRD allows when time is short: one process and no build step.
- The request body is exactly the one in the PRD. An extra `prompt_truncate_len` was removed on 2026-12-29 while chasing an HTTP 500; it was not the cause.
- Only models returned by the latest refresh can be used, so the base/aligned label is verified rather than assumed.
- `prompt_version` columns were added to the drafts and mocks tables to carry provenance.

## Next

1. Generate the rail draft in the UI, launch it and keep it as the interview backup.
2. Undeploy the aligned model after the interview.
