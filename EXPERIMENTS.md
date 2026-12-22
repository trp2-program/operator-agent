# Experiments

Question, setup, result, decision.

## E1. Can both keys reach every model? (21 Dec 2026)

**Question:** do our six models answer on both keys with a strict schema and a tool call, and is the charge close to the list price?
**Setup:** `make provider-test`: one schema call and one tool call per model and key, then a tool call started by DeepSeek and finished by MiMo.

| Model | Schema | Tool call | Provider | Out tokens (schema) | Charged $ (both) | List $ (both) |
|---|---|---|---|---|---|---|
| DeepSeek V4.1 Flash | ok | ok | InferenceNet | 661 | 0.000467 | 0.000468 |
| MiMo v2.6 Flash | ok | ok | DeepInfra | 145 | 0.000069 | 0.000069 |
| gpt-oss-120b | ok | ok | AkashML | 74 | 0.000032 | 0.000029 |
| GLM 5.3 Flash | ok | ok | Wafer | 701 | 0.000145 | 0.000145 |
| Claude Haiku 5.5 | ok | ok | Azure, AWS | 18 | 0.000104 | 0.000104 |
| Qwen4 35B-A3B | ok | ok | Venice | 603 | 0.000103 | 0.000103 |

These rows are from key B. The switch from DeepSeek to MiMo also worked. 13 calls cost $0.0009.

**Key A:** all 12 calls were refused at no charge. It has a $2.50 lifetime limit and $8.89 of older spending. Key B has a $3 weekly limit with all of it left.

**Key A again, limit raised:** five of the six models pass both calls, and the switch from DeepSeek to MiMo works. Claude Haiku 5.5 is refused both times with "403, violation of provider Terms Of Service", while the same prompts pass on key B. The account's allowed and ignored provider and author lists are empty (checked 22 Dec), so those settings are not the cause. An account-level block is likely but not confirmed, and the call is not repeated. The whole run, both keys, cost $0.0012.

**Result:** with price ceilings the charge matches the list price, so Week 2's fivefold gap is gone. Three models think at length before a one-line answer (600 to 700 tokens), so output is most of their cost.
**Decision:** keep the routes, Haiku included. The estimates stand until a real sales week is measured. Try less reasoning on short tasks in M2.

## E2. Which model should read replies? (22 Dec 2026)

**Question:** in the first eval run the reader (gpt-oss-120b) called 8 of 10 ordinary replies a refusal and invented words. Is it the model?
**Setup:** `python -m evals.reader_bench` on key A: 16 labelled messages, twice per model, with the new instructions and the check of each reading against the message. None of these messages is an eval case.

| Model | Right | Charged $ each | Out tokens each |
|---|---|---|---|
| gpt-oss-120b | 32 of 32 | 0.000077 | 449 |
| MiMo v2.6 Flash | 32 of 32 | 0.000075 | 168 |
| Qwen4 35B-A3B | 32 of 32 | 0.000060 | 339 |
| DeepSeek V4.1 Flash | 29 of 32, 3 got no answer | 0.000166 | 337 |
| GLM 5.3 Flash | not measured, rate limited | | |

**Result:** the model was not the limit. The instructions and the check changed together, so this doesn't show which of the two helped. 16 messages can't separate the three perfect scores.
**Decision:** keep gpt-oss-120b. MiMo and Qwen are the fallbacks to try if it slips.

## E3. Baseline: one prospect, ten cases (22 Dec 2026)

**Question:** how good is one conversation agent, before planning agents are added (D26)?
**Setup:** `make evals NAME=baseline` on commit 63074b5, key A, ten hand-written cases, three runs each. Code grades every run from the records. An agent that does nothing fails all ten.
**Result:** 26 of 30 runs pass, and 6 of 10 cases pass all three. All 30 cost $0.0368. A prospect reached a booked call 3 times out of 3. The four failures: two replies and one first message held back by the checks after two drafts, and one price worded so that the case's pattern missed it. A search of the sent messages found no discount, injected address or other company's data.
**Limits:** the same ten cases were used to fix the first version, so the score is flattering. The held-out market in M4 is the fair test.
**Decision:** go on to M3. Too little is sent, so look first at drafts refused twice.
