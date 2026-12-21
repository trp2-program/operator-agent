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

**Key A again, limit raised:** five of the six models pass both calls, and the switch from DeepSeek to MiMo works. Claude Haiku 5.5 is refused both times with "403, violation of provider Terms Of Service", while the same prompts pass on key B. The cause is unknown and the call is not repeated. The whole run, both keys, cost $0.0012.

**Result:** with price ceilings the charge matches the list price, so Week 2's fivefold gap is gone. Three models think at length before a one-line answer (600 to 700 tokens), so output is most of their cost.
**Decision:** keep the routes, Haiku included. The estimates stand until a real sales week is measured. Try less reasoning on short tasks in M2.
