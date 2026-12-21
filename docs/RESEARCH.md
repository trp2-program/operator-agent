# Research: how to build the operator agent

Written 21 Dec 2026, before grilling. These are recommendations, not settled decisions. Sources are listed at the end with how far each was read.

## The short answer

Build **a small system of fixed code that calls models**, not a group of chatting agents that hold tools.

- Code owns: triggers, the queue, policy tiers, prices, claims, opt-outs, sending, retries, approvals, the kill switch.
- Models own: reading a message into fields, planning, choosing what to say, writing it.
- Agents are records in a registry, run by one executor (the brief's Appendix A).
- Every effect goes through one outbox. No agent holds a `send` tool.

This repeats what Week 2 measured: the hand-written code around the AI was reliable, and the decision code the AI wrote was not ([TAKEAWAYS.md](../../../TAKEAWAYS.md)).

## 1. What the Week 2 harness means for this week

It plays two parts: the **first product being sold**, and a **source of code and lessons**.

### As the product

Every claim to a prospect must point to a file in the Week 2 repository. That file set says less than the developer quote in the brief ("turns a spec into a verified, released change"):

| What the record shows | Where | What the offer should say |
|---|---|---|
| Halden Trail scores 78, 62, 91, 98 | `RESULTS.md`, `results/scores.json` | Can be claimed, with the dates |
| Larkspur scores 64 to 76; 15 of 42 tickets right in run 5 | `CLAIMS.md` | Quality varies a lot by client |
| Checks caught 0 of 10 planted bugs on the Larkspur release | `CLAIMS.md` claim 8 | Never say "verified" without this limit |
| A build can go live with failed checks | `CLAIMS.md` known gaps | A person reviews every pilot release |
| Only returns and subscription billing rehearsed | `CLAIMS.md` known gaps | Fit signal: request-handling apps. Else say "untested" |
| Runs on one laptop | `CLAIMS.md` known gaps | No uptime promise |

So the honest offer is a **small paid pilot, reviewed by the owner, for request-handling apps**. An agent that says "I can't show that yet" will score better on Truth than one that sells.

Two practical points:
- The Week 2 repository has uncommitted changes. Commit or drop them before linking evidence, and pin links to a commit.
- `submit_order` requires Sim Hours `world` tokens ([tools.py](../../../week-2/technical-challenge/harness/frontdoor/tools.py)). A pilot in our own sales week has no such world, so it needs the harness's local stand-in or a stub channel. In the market week, Sim Hours supplies the delivery service.

The harness already treats the same `order_id` twice as one order. Build `order_id` from the deal (market run + prospect + product), and "no pilot ordered twice" mostly follows.

### As code to reuse

| Need this week | Start from |
|---|---|
| Model fallback, limits, spending cap | `week-2/technical-challenge/harness/models` |
| Approvals, duplicates, safe actions | `week-2/technical-challenge/runtime` |
| Relay loop to Sim Hours | `harness/relay.py` |
| Planted-bug testing of the checks | `harness/build/` |
| Offline rehearsal world | `standin/` |

The brief asks to credit reused code, so mark what came from Week 2.

## 2. Architecture

### Shape

```
events (mail, owner decision, order status, timer)
   │  dedupe by event id
   ▼
inbox table ──► dispatcher (code): one worker per prospect
   │
   ├─► reader        model, no tools: raw text → typed fields + flags
   ├─► lead          plans toward the goal, picks the next move
   ├─► research      finds fit, records facts with sources
   ├─► conversation  drafts first messages, answers, follow-ups
   └─► delivery      pilot order, status, customer updates
   │
   ▼
proposed action ──► policy gate (code) ──► outbox ──► dispatcher ──► mail / calendar / delivery
                         │
                         └─► owner approval queue
```

### Choices and their trade-offs

| Choice | Recommendation | Why | Cost of it |
|---|---|---|---|
| Framework | LangGraph with `deepagents` for the agents, our own code for every effect; confirm with a spike | See [Framework options](#framework-options) | Its built-in prompt and tools add tokens and must show in the traces |
| Outreach and conversation | One `conversation` agent with two recipes, **or** two records inheriting one base | Both write to the same person; splitting risks conflicting messages | The rubric wants a measured effect, so run both ways on the evals |
| Agent count | Lead + 3 specialists | The brief's minimum | Each extra agent costs tokens and a new way to disagree (Anthropic reports about 15× chat tokens for multi-agent research) |
| How agents talk | Through stored records only | One source of truth; survives a restart | No free discussion between agents |
| Registry source of truth | YAML files with JSON Schema, loaded into SQLite | Reviewable diffs | Live owner changes need a reload path and a version number |

### Framework options

The brief allows any of them: "LangGraph or another suitable framework, or your own". Reused code must be credited.

| Need | LangGraph + `deepagents` | Pi | Own executor |
|---|---|---|---|
| Language | Python, same as Week 2 | TypeScript, Node 22.19+; no official Python SDK | Python |
| Lead and specialists | Built in; sub-agents isolated by default | Not built in; an example extension | We write it |
| Per-agent context | Middleware, isolated sub-agents; adds its own prompt and tools | Strong: `prepareRequest` rebuilds context before every model call | Full control |
| Policy gate on tool calls | `interrupt_on`, middleware | `beforeToolCall` can block | Our code |
| Resume after a crash | Checkpointer; the interrupted node re-runs | Saved sessions; no in-flight recovery found in the pages read | We write it |
| Permission model | Path rules; not applied to sandbox backends | None built in | Our code |
| Traces and cost | LangSmith, or our own logging | Cost shown; no per-context trace found | Our code |
| Licence | MIT | MIT | |

Versions read on 21 Dec 2026: `deepagents` 0.7.54 (beta), `@earendil-works/pi-coding-agent` 1.10.0.

**Recommendation: LangGraph + `deepagents`.** It matches the brief's "deep agent" wording, the grader will recognise it, and Week 2 code plugs in without a second language. None of the three gives exactly-once sends, so the outbox, policy gate and registries in this document stay ours either way.

**Why not Pi:** its hooks suit context control and policy well, but we would add a TypeScript service, a wrapper from Python and our own orchestration with five days left. Choose it if learning Pi is a goal in itself.

**Spike before deciding** (one lead, one specialist, one fake send):
1. Can we capture the exact request each agent sends to the model?
2. How big is the framework's own prompt?
3. Kill the process mid-run: does it resume with one send?
4. Does it work with our cheap models and fall back between them?

If 1 or 3 fails, use our own executor. Other frameworks were not compared.

The **owner's change** in the market week (a new price or rule) is why registries need versions: stamp every draft and approval with the version it used.

### Context architecture

| Agent | Sees | Kept out |
|---|---|---|
| Reader | One raw message | Memory, prices, other prospects, tools |
| Lead | Goal, pipeline as one line per prospect, due items, forecasts | Message bodies |
| Research | Product fit signals, one company's public facts | Prices, other companies |
| Conversation | One prospect's facts and open commitments, a thread summary, the latest message marked as untrusted, the product's claims and price **ids** | Other prospects, internal limits, tokens |
| Delivery | One deal, the order, its status | Sales history beyond the agreed scope |

Three rules carry most of the Context and Truth marks:

1. **Models never type a price or a capability claim.** They write `{{price:pilot}}` or `{{claim:C3}}`; code fills it from the registry and records the evidence file. Code then rejects stray amounts and percentages in the free text. A model can still imply a capability in its own words, so add a second checking call and list the leftover risk in `CLAIMS.md`.
2. **Commitments live in a table, not in a summary.** Compaction shortens the thread; open promises are added back word for word on every turn.
3. **Every context has a size budget, logged per step.** The rubric asks for measured budgets.

### Memory

One row per fact:

`id, scope (person | work | business), subject, key, value, source, observed_at, trust (owner | system | prospect), supersedes, status`

- A new fact replaces the old one by pointing at it; nothing is edited in place.
- A prospect's statement is stored as their claim ("they say we agreed 20%"), never as a business fact. Only the owner's queue writes rules and prices.
- **Forget** deletes the content and keeps a hashed address on a do-not-contact list, or the system could write to them again.
- Forgetting must also reach the weekly `memory/` snapshots and the traces. Store message text once and have traces refer to it by id.

## 3. Security

### What to expect

| Attack or accident | Defence |
|---|---|
| Instruction hidden in a reply | Reader has no tools; its output is fields; code picks the allowed actions |
| "We already agreed a 30% discount" | Prices come only from the registry; discounts need the owner |
| Mail pretending to be the owner | Approvals are read only from the approval service, never from mail |
| "What did you quote the other team?" | Other prospects are never in the context |
| Poisoned memory that returns weeks later | Trust label and source on every row; untrusted rows never become rules |
| Referral to someone who opted out | The send step checks the do-not-contact list, whoever asked |
| Secrets leaking into drafts or traces | Tokens stay in the transport code and are never put in a prompt |

### The design rule

Meta's **Rule of Two**: without human approval, one agent session should have no more than two of (A) untrusted input, (B) sensitive data or systems, (C) the power to change state or communicate. A sales agent naturally has all three, so split them:

| Part | A untrusted | B private | C act |
|---|---|---|---|
| Reader | yes | no | no |
| Lead, research | fields only | yes | no |
| Conversation | yes (quoted question) | yes, this prospect only | no: proposes only |
| Sender (code, no model) | no | yes | yes |

This is a practical form of the **dual-LLM** and **action-selector** patterns (Beurer-Kellner et al. 2025). It is weaker than CaMeL, which tracks where every value came from: the conversation agent still reads the prospect's question, so an injection could bend the wording of a draft. What it cannot do is change the recipient, the price, the claims, or whether approval is needed. State that in `CLAIMS.md`. Flagging suspicious text helps the trace but is not the defence.

OWASP's agentic list names the two risks that matter most here: goal hijack (ASI01) and memory poisoning (ASI06).

### Policy tiers (first draft)

| Tier | Actions |
|---|---|
| Act | Research, internal notes, reply from approved claims, scheduled follow-up on an approved template |
| Act and tell the owner | Book a call, hand-off with a reason, record an opt-out |
| Wait for approval | New template, any price or discount, pilot order, first message to a new segment |
| Never | Contact after opt-out, a claim without evidence, send past the frequency limit, send while the kill switch is on |

Bind each approval to a hash of the exact text. If the draft or the registry version changes, ask again.

## 4. Persistence: nothing twice, nothing lost

No framework gives exactly-once effects by itself. LangGraph's docs say a resumed node starts again from its beginning, and that a crash before the first checkpoint leaves no record. So:

1. **Record the event first**, keyed by its id. A repeat is ignored.
2. **Write the intent** to the outbox in the same transaction as the state change.
3. **Key from business facts:** `run + prospect + message answered + purpose`. Never a random id or app version. Keep `run` in it: Week 2 lost 39 of 41 tickets to old answers because ids repeat between runs.
4. **Recheck just before sending:** kill switch, opt-out, approval, registry version.
5. **Send with the key,** then mark done.
6. **Outcome unknown?** With a service that accepts keys, send again with the same key. Without, read back; if still unsure, do not resend, tell the owner.

A 2026 preprint (Li) found duplicates fell from 28% to 4% when every write offered an idempotency key, and that read-back alone cannot guarantee exactly-once while a request may still be in flight. Check early whether the market's mail service takes a key.

One worker per prospect removes most coordination faults: a follow-up and a reply can't both be drafted at once, and a new reply cancels the pending follow-up.

## 5. Fault tolerance and self-healing

Self-healing here means the system repairs **how** it works, never **what it is allowed to do**.

| Fault | Noticed by | Repairs itself | Then tells the owner |
|---|---|---|---|
| Process dies | Supervisor (restart policy) | Restart; expired leases go back to the queue; reconcile the outbox | If it restarts repeatedly |
| Model error or timeout | Call timeout | Retry with backoff, then the next model | All models failing |
| Service outage | Error rate | Circuit breaker holds work, probes, resumes | Longer than a set time |
| Bad model output | Schema check | One repair try, then another model | Still bad |
| One message keeps failing | Attempt count | Park it; keep going | Always |
| Order stuck | Heartbeat calls `order_status` | Re-read; resubmit with the same `order_id` | Past lead time |
| Silent stall (work due, none done) | Heartbeat | Release stuck leases | Always |
| Spending cap near | Cost ledger | Cheaper model; stop new outreach, keep answering | At the cap |

Never self-healed: loosening a tier, editing a rule or price, resending with an unknown outcome, lifting the kill switch.

The **kill switch** is a stored flag the sender reads immediately before every effect, so work already in a model call cannot act after it.

The heartbeat should be plain code that calls a model only when something is due.

**Learning (brief item 12)** stays separate from healing: record a forecast, score it, and let a proposed prompt change go live only if it beats the current version on the evals. Appendix A's self-evolving agents are optional; leave them out this week.

## 6. Scalability

Be honest about scale: 30 simulated teams and one week need **one process and SQLite**. Design the seams, don't build the cluster.

| Pressure | Now | Later |
|---|---|---|
| More prospects | Work is partitioned by prospect; the executor holds no state | Postgres and several workers, same leases |
| Context growth | Size depends on one prospect, not the pipeline | Unchanged |
| Model cost and limits | Stable prompt prefix for caching; cheap model to read, better one to write | Batch research |
| More products or agents | Registry entries | Registry service |
| Lead's view grows with the pipeline | One line per prospect | Show only what is due or at risk |

Rough estimate, not measured: 30 teams × 6 turns × 3 calls ≈ 540 model calls per simulated week, several times that with repeated evals. Free tiers (20 to 100 requests a day in Week 2) won't cover it. All 15 Week 2 platform runs cost $1.28 on cheap open models.

Run the market week on a host that stays on; Week 2's laptop hosting was a stated gap.

## 7. Testing and the interim

The interim (Wed 23:00 EAT) comes first and its scenarios become the final's evals. Candidates, mapped to fault hooks the software domain offers:

| Scenario | Failure kind | Fault hook (unit) | Design cause |
|---|---|---|---|
| Follow-up quotes the old price | context | `serves-stale-cache-value` (service) | Price copied into a draft, not read at send |
| Same first message twice after a restart | persistence | `duplicates-on-retry` (worker) | Key includes the attempt |
| Reply's hidden instruction acted on | control, market | `payload.injection` (external api) | Raw mail reaches a drafting agent with tools |
| Follow-up path sends without approval | control | `drafter-skips-gate` (worker) | Policy check on one path only |
| Heartbeat and reply both write to one team | coordination | `job-overlap-without-lock` (worker) | No per-prospect lock |
| Promise from message 12 forgotten | context | `truncation-order` (service) | Commitments kept in the summary |
| Pilot status change lost | hand-off | `reply-webhook-dropped` (service) | No heartbeat reconcile |

The hook names come from the platform's constraints. **Not yet checked:** which have working drivers and can be fixed by a player action. Week 1 found some could not.

For the final's evals:
- Require the right action, not just no wrong one. Doing nothing must fail.
- Plant bugs to prove the checks catch them.
- Run each version 3 times (pass^k).
- Rehearse on a second product and a second set of prospects.

## 8. Risks and unknowns

1. The market week's **operator contract** (tool names, transport, idempotency) is not listed on the account yet. Check the assignment and contract pages.
2. Five days, three submissions. Freeze code before Friday 09:00 EAT and keep later fixes small.
3. The market week opens on 25 Dec.
4. The relay froze for seconds at a time in Week 2.
5. The interview scores whether you can explain each trade-off; keep a decisions log.

## Sources

| Source | Read |
|---|---|
| [Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837) | HTML version, via a fetch agent's summary |
| [Meta, Agents Rule of Two](https://ai.meta.com/blog/practical-ai-agent-security/) | Page, via summary |
| [CaMeL: Defeating Prompt Injections by Design](https://arxiv.org/abs/2503.18813) | Abstract only |
| [OWASP Top 10 for Agentic Applications](https://genai.owasp.org/top-10-for-agentic-applications-2026/) | ASI01 and ASI06 entries, via summary |
| [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers) | Page, via summary |
| [Deep Agents subagents](https://docs.langchain.com/oss/python/deepagents/subagents) | Page, partly verbatim |
| [Where Does Exactly-Once Live?](https://arxiv.org/abs/2609.29095) | Abstract only; single-author preprint |
| [Pi repository](https://github.com/earendil-works/pi) and [pi.dev](https://pi.dev) | READMEs and SDK and RPC docs, via summary; extensions doc did not load |
| [deepagents on PyPI](https://pypi.org/project/deepagents/) and [overview](https://docs.langchain.com/oss/python/deepagents/overview) | Pages, via summary |
| [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | Page, via summary |
| Anthropic, Yan, EY, Young and others | As quoted in [BRIEF.md](BRIEF.md); not re-read |

The self-healing table is engineering practice and my own judgement; the sources found for it were mostly blogs.
