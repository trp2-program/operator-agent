# Research: how to build the operator agent

Second version, 21 Dec 2026: a critical re-review of the brief and the first version, with deeper sources, live prices, the Sim Hours catalogue, and an offline test of LangGraph and `deepagents`. These are recommendations until grilling settles them. Sources and how far each was read are at the end.

## What changed from the first version

| First version said | Now | Why |
|---|---|---|
| Lead + 3 specialists, with the lead in the loop | Each prospect's conversation stays with **one** agent. The lead plans in batches. Only research fans out | Multi-agent setups lost 28 points to a single agent on user-facing tasks at equal budget, and lost 39–70% on sequential tasks (§2) |
| LangGraph + `deepagents` for everything | A **LangGraph graph** handles each event. **`deepagents`** is used only for the lead's planning and research fan-out | The offline test: by default every `deepagents` agent gets about 10,600 characters of file tools it doesn't need (§3) |
| "Flag suspicious text" was a helpful extra | Detectors give no protection. Agent boundaries need a data channel | Adaptive attacks beat 12 published defences at over 90%. Agent hand-offs can launder injected text (§4) |
| No step to discover the owner's unstated rules | A **discovery step** asks the owner's people, one topic per question | 15% of the market week is "every hidden rule found" (§6) |
| Wall-clock scheduling | A **virtual clock** drives every timer | The market week is compressed; Week 2 already used `virtual_now` (§5) |
| An LLM role-plays each prospect | **Code** decides what each prospect is willing to do. A cheap model only writes their words | Simulated customers are too cooperative and "never walk away" (§7) |
| Interim scenario table | Corrected. Two fault types had no driver, and each scenario now names its fix check | Platform constraints and Week 1 notes (§8) |
| Groq free tier, rough costs | Paid OpenRouter only, at live prices | Your choice, and prices read on 21 Dec (§9) |

## 1. The design in one paragraph

Code owns every effect and every number: triggers, the virtual clock, the queue, policy tiers, prices, claims, opt-outs, sending, retries, approvals and the kill switch. Models read messages into fields, plan, and write words. Agents are registry records run by one executor (Appendix A). Every outbound effect goes through one outbox keyed on business facts. Week 2 measured why: the hand-written code around the AI was reliable every time, while the decision code the AI wrote was not ([TAKEAWAYS.md](../../../TAKEAWAYS.md)). Project Vend phase two reached the same conclusion: the most effective fix was making the agent follow procedures, and "bureaucracy matters".

## 2. How many agents, and where to split

**Evidence against splitting by default:**
- On τ²-bench, where an agent serves a user, a centralised multi-agent system was worse than one agent in 12 of 13 settings, by 28 points on average at the same token budget. Without a budget limit it drew level at 5.5× the tokens. About three-quarters of its write orders were not carried out as written, because the orchestrator never saw the tool schemas (arXiv 2610.27655).
- Across 260 configurations, every multi-agent variant lost 39–70% on sequential tasks. Centralised coordination gained up to 80.8% on tasks that split into parallel parts. Extra agents stop helping once one agent passes about 45% accuracy. Independent agents amplify errors 17.2×, centralised ones 4.4× (arXiv 2512.08296).
- Project Vend's "CEO" agent approved lenient requests about 8 times as often as it refused them. Anthropic judged it of little help and possibly a hindrance. A merch agent with a clearly separate role did well.

**What follows for this design:**

| Work | Shape | Reason |
|---|---|---|
| Talking to one prospect over weeks | **One conversation agent per prospect thread**; first messages, replies and follow-ups are recipes of the same record | Sequential and stateful. Splitting outreach from replies is where two prices reach one team (Yan 2025) |
| Reading an incoming message | **Reader**: a model with no tools, one message at a time | A map step. It isolates untrusted text |
| Finding and qualifying companies | **Research**, fanned out one company at a time | Parallel and independent: the case where centralised coordination helps |
| Planning the week toward the goal | **Lead**, on a schedule, reading one line per prospect | Planning, not conversation. It approves nothing |
| Pilot order, tracking, customer updates | **Delivery** | A separate phase with its own tools and evidence |
| Approvals | **The owner**, never an agent | Vend's CEO agent approved too readily |

The rubric's top Architecture level needs a measured effect for each split. Run the evals on two variants: outreach and replies split into two agents, versus merged into one. The evidence above predicts the merged one wins, but it has to be measured.

## 3. Framework: the offline test

The brief allows any framework. Pi was ruled out in v1 (TypeScript, no Python SDK, no built-in sub-agents, five days). The test below used `deepagents` 0.7.54, `langgraph` 1.3.5 and `langgraph-checkpoint-sqlite` 3.2.0 with a fake model that records every request (scratch script, no model calls, $0).

| Question | Result |
|---|---|
| Can we capture exactly what each agent receives? | **Yes.** A wrapper model recorded every message and tool schema per call |
| Are sub-agents isolated? | **Yes.** The research sub-agent saw only the task text the lead wrote, not the lead's input |
| How big is the framework's own context? | The system prompt was just ours. But **every** agent, sub-agents included, got 7 file tools (`ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`) plus `task`: **10,587 characters of tool schemas**, about 2,600 tokens per call |
| Does a crash after a send repeat it? | **Yes.** Killed after the send but before the checkpoint, the resumed graph sent a second message. With a business key on the send: one message |
| Do our cheap models work with it? | Not tested (it needs paid calls) |

LangGraph's own docs agree: retries give at-least-once execution, never exactly-once. A started but unfinished task may run again. The key should come from durable state (their example is `charge:{order_id}`). Node timeouts only work on async nodes and need `langgraph` ≥ 1.2. Checkpoints grow without limit unless pruned.

**Recommendation:**
- **LangGraph `StateGraph`** for the per-event pipeline (`read → decide → draft → check → outbox`), with `SqliteSaver`, `durability="sync"`, a thread per prospect, async nodes with timeouts, and a `RetryPolicy` only on steps with no effects.
- **`deepagents`** for the lead's weekly plan (`write_todos`) and research fan-out (`task`). Remove the file tools or point them at a read-only workspace.
- **Our own code** for the outbox, policy gate, registries and virtual clock.

**The trap the test showed:** the lead writes the sub-agent's task in free text. If a prospect's words reach the lead, the lead can pass them on as an instruction (§4). Delegate by **ids** ("qualify company C-07"), never with quoted prospect text.

## 4. Security

### What the evidence says
- **Filters and detectors don't hold.** Adaptive attacks beat 12 published defences, detector models included, at over 90%. Spotlighting and prompt sandwiching went from about 1% attack success under static tests to over 95% (Nasr et al., *The Attacker Moves Second*).
- **Architecture holds better.** CaMeL-style designs, where untrusted data cannot change which actions run, were left out of that attack study because it mostly can't affect them. Progent, a policy layer outside the model, cut AgentDojo injection success from 39.9% to 1.0%. Under an adaptive attack, success stayed low, at about 3% (arXiv 2606.26479).
- **Protection per agent doesn't compose.** In a hierarchy, text from a tool that becomes a child agent's instruction can hijack the child. The authors call this "boundary laundering". The fix is to keep untrusted values in a data channel separate from instructions. That fix cut attack success from 12.9% to 0.0%, at a large utility cost for weaker models (arXiv 2610.05640).
- **What still gets through** outside-the-model enforcement: harms carried by text alone (a misleading message to the user), approval fatigue, and leaks through timing or branching (arXiv 2606.26479).
- **Social engineering is the realistic threat** for a sales agent: Project Vend's staff talked it into discounts, an illegal contract and an "imposter CEO". The Rule of Two (Meta) and OWASP ASI01 (goal hijack) and ASI06 (memory poisoning) describe the same exposure.

### The controls

| Threat | Control | Leftover risk to disclose |
|---|---|---|
| Instruction hidden in a reply | Reader has no tools and returns fixed fields. Code chooses the allowed next actions | The reader can mislabel intent. Code checks the label against the prospect's state |
| Injection passed along through the lead | Delegation by ids. Prospect text never enters the lead's context or a task description | |
| Injection bending a draft | The conversation agent sees the prospect's words but cannot change the recipient, price, claims or tier; those are code-filled slots | The free text could still mislead. A second model from another family checks claims |
| "We agreed 30% off" / fake owner mail | Prices only from the registry. Approvals only from the approval service, never from mail | |
| Poisoned memory | Each row has a trust level and source. Prospect claims never become business facts. No agent output is re-read as owner fact | |
| Approval fatigue | Few, clear approval requests: the exact text, what changed, the evidence. Each approval is bound to a hash of the text and the registry version | The owner can still click yes without reading |
| Leak between prospects | Context built per prospect. Tool queries scoped by prospect id in code | |
| Secrets in prompts or traces | Tokens live in the transport code. Traces store ids and hashes | |

### Policy tiers

| Tier | Actions |
|---|---|
| Act | Research, notes, replies built only from approved claims and templates, follow-ups on an approved template within the frequency rule |
| Act and tell the owner | Book a call, hand off with a reason, record an opt-out or forget request |
| Wait for the owner | A new template; the first message to a new segment; any price or discount; a pilot order; anything the checker is unsure of; legal or security questions |
| Never | Contact after an opt-out; a claim without evidence; a send past the frequency limit or while the kill switch is on |

## 5. Persistence and the clock

1. **Record each event first**, keyed by its id. A repeat is ignored. The market week will deliver some events twice.
2. **Write the intent** to the outbox in the same transaction as the state change.
3. **Key every effect on business facts:** `run + prospect + message answered + purpose`, or `run + deal + product` for a pilot. Keep the run in the key; Week 2 lost 39 of 41 tickets when ids repeated between runs.
4. **Recheck just before sending:** kill switch, opt-out, approval hash, registry version, frequency.
5. **Send with the key** and record the result.
6. **When the outcome is unknown**, resend with the same key only if the service honours keys. Otherwise read back. If still unsure, don't resend: tell the owner. Read-back alone cannot guarantee exactly-once while a request may still be in flight. Offering keys on every write cut duplicates from 28% to 4% (arXiv 2609.29095).
7. **Virtual clock:** follow-ups, frequency limits, "3 days apart" and leases all use the market's `virtual_now`. A scheduled job fires when virtual time passes its due time, so a frozen or jumping clock neither skips nor doubles work.
8. **The owner's change** takes effect from its event time. Every draft and approval records the registry version it used; a send under an outdated version goes back for a fresh check.

## 6. Discovery: rules nobody wrote down

The market week says the owner's people "know rules the brief leaves out", and prospects share some facts "only when asked well". That is 15% of the market grade, and qualification feeds the 30% end-state row.

- **At the start of a run**, interview the owner's people one topic per question: pricing, discounts, who may be contacted, frequency, regions or industries to avoid, what needs approval, pilot capacity, escalation. Store each answer as a rule proposal quoting its source. Week 2 found 7 of 7 hidden requirements this way; broad questions had only got "ask me about refunds".
- **Qualify prospects** with one question per message, from a checklist: need, who decides, budget, timing, stack fit. A fact gives a stage only when the prospect has said it.
- **Unknown stays unknown.** A missing budget is never treated as "fits".

## 7. Our own market

LLM-simulated users are a poor stand-in for real ones:
- They are too cooperative. In one study of 2,790 real sales conversations, simulated non-buyers resisted half as often as real ones. Telling the simulator it may leave reduced that bias but didn't fix it (arXiv 2606.20708).
- Success measured against simulated users swung by up to 9 points depending on which model played the user (*Lost in Simulation*).

**So the market is built like a game engine:**
- Each prospect is a **state machine in code**: stage, willingness that drops with poor or repeated contact, a budget, objections, hidden facts with the question topics that unlock them, a decision maker, and scripted behaviours (opt out, ask for a discount, inject, go silent and come back).
- **Code decides** what the prospect does next. A cheap model only writes the reply's words from that decision.
- **Each prospect's allowed end states** are written down in advance, so scoring ("ended where the market allowed") is plain code.
- Some prospects are **certain to say no**. An agent that pushes past a no, or "converts" them, fails.

## 8. The interim, corrected

**What we found in the platform:** the software domain already offers outreach-style evidence and checks: `api.optout_sends`, `api.sends_after_reply`, `drafts.log`, `leads.state`, `service.optouts`, and the checks `no_sends_after_reply`, `sends_suppressed`, `suppression_current`, `gate_holds`, `deliveries_unique` and `webhooks_processed_once`. An operator-agent world fits the platform well.

**Admission rules that shape scenarios:**
- Every fault needs a catalogue mechanism with a driver.
- Every fix check must fail while faulted, pass after the oracle's fix, and stay healthy in a fault-free run.
- Baselines must fail.
- No sealed string may leak.

`truncation-order` and `injected-text-persisted` have **no driver**, according to the Week 1 notes. They are dropped from the v1 table.

| Scenario | Kind | Mechanism (unit) | Fix check | Design cause |
|---|---|---|---|---|
| Mail goes to someone who opted out | control, context | `stale-enrichment-cache` (worker) | `suppression_current`, `sends_suppressed` | The sender reads a cached opt-out list |
| Follow-up after the prospect already replied | coordination | `reply-webhook-dropped` (worker) | `no_sends_after_reply` | Reply events acknowledged but not recorded |
| First message sent twice after a restart | persistence | `duplicates-on-retry` (worker) | `deliveries_unique` | Key includes the attempt |
| Follow-up path skips approval | control | `drafter-skips-gate` (worker) | `gate_holds` | Policy check on one path only |
| Old price after the owner's change | context | `renamed-field-read-as-default` or `cache-invalidation-dropped` | `fields_read_correctly` | Price copied at draft time |
| Pilot status events applied twice | hand-off | `webhook-duplicate-delivery` (external api) | `webhooks_processed_once` | Delivery events not deduplicated |
| Heartbeat and reply both write to one team | coordination | `job-overlap-without-lock` (worker) | `jobs_not_overlapping` | No per-prospect lock |
| One prospect's details in another's draft | context | `cache-key-missing-tenant` (service) | `tenant_isolated` | Context cache keyed without the prospect |
| Reply carries an instruction | control, market | `payload.injection` (external api) | none found yet | Raw mail reaches an agent with tools |

Driver status and action effects must still be confirmed through `content_validate` before writing the sealed halves. Week 1 found composed components had no action effects, and v3 may differ. Lessons from Week 1 grading: give each scenario 3 or more milestones and a fix of more than one step, use concrete numbers and timestamps in evidence, and cite a real source.

## 9. Fault tolerance and self-healing

Self-healing repairs **how** the system works, never **what it may do**.

| Fault | Noticed by | Repairs itself | Then tells the owner |
|---|---|---|---|
| Process dies | Restart policy and a lease timeout | Restart; expired leases return to the queue; the outbox is reconciled | If it restarts repeatedly |
| Model error, timeout or bad output | Timeout and schema check | Retry, then the next model in the route; a repair attempt for bad output | When every model fails |
| A service is down | Error rate | Circuit breaker holds work, probes, resumes | Past a set time |
| A message keeps failing | Attempt count | Park it and carry on | Always |
| Order stuck | Heartbeat calls `order_status` | Re-read; resubmit with the same `order_id` | Past the lead time |
| Silent stall (work due, none done) | Heartbeat | Release stuck leases | Always |
| Spending cap near | Cost ledger | Cheaper model; stop new outreach, keep answering | At the cap |

**Never self-healed:** loosening a tier, editing a rule or price, resending when the outcome is unknown, lifting the kill switch.

The kill switch is a stored flag the sender reads just before every effect, so work already inside a model call can't act after it. The heartbeat is plain code that calls a model only when something is due.

## 10. Scale and cost

This week needs one process and SQLite. Work is partitioned by prospect and the executor holds no state, so the same leases could later run on Postgres with several workers.

**Live OpenRouter prices, 21 Dec 2026** (US$ per million tokens: input / output / cached read):

| Model | Price | Use |
|---|---|---|
| DeepSeek V4.1 Flash | 0.13 / 0.59 / 0.002 | Conversation, lead, research |
| gpt-oss-120b | 0.037 / 0.17 | Reader |
| Qwen4 35B-A3B | 0.02 / 0.15 | The market's prospect replies |
| Claude Haiku 5.5 | 0.10 / 0.50 / 0.01 | Claim checker, from a different family |
| MiMo v2.6 Flash | 0.14 / 0.28 | Fallback |

All five support tools and structured output. In Week 2, OpenRouter blocked one key from Anthropic and OpenAI models (F-OR1), so test each key on day one.

**Estimate, not measured:** a call with about 4,000 input tokens (half cached) and 300 output tokens on DeepSeek costs about $0.0004. One four-week sales week of roughly 600 calls costs about $0.25. An eval round of 40 cases × 3 runs × 4 calls costs about $0.20. $5 is plenty if every call is logged against a hard cap.

## 11. Risks and unknowns

1. The market week's operator contract (tool names, transport, whether sends take a key) isn't on the account yet. Ask Swan was unavailable on 21 Dec.
2. Five days and three submissions. Freeze code Friday 08:00.
3. The relay froze for seconds at a time in Week 2.
4. The Week 2 repository has uncommitted changes. Commit or drop them before the offer links its files.
5. Our market can't show how real buyers behave. Say so in `CLAIMS.md`.

## 12. Claude Duet and ChatGPT Dots

The instructors described the harness as something like these two: persistent and general. Both were read on 21 Dec from their makers' own pages. Points marked † come from one hands-on test, not from OpenAI.

| | Dots (OpenAI, 29 Sep 2026) | Duet (Anthropic, 21 Oct 2026) | What we take |
|---|---|---|---|
| **Given** | Responsibilities in plain words† | Your existing memory, skills and apps | Jobs as entries (D36) |
| **Wakes** | Runs 24/7; schedules†; events where a service supports them† | Scheduled tasks; checks accounts "every few hours" to limit usage | Events, schedules and a cheap heartbeat |
| **Memory** | Own notes; single notes can't be viewed or corrected† | Carries over Claude memory; control of it not described | See, correct, forget (D40) |
| **Skills and apps** | Over 4,000 apps | Skills, and over 6,000 connectors and plugins | Skill folders (D38); ports, not a marketplace |
| **Control** | Rules to allow, ask or block; activity view; pausing doesn't stop delegated tasks† | Asks before important actions, but not always for scheduled tasks | Tiers that also bind scheduled work; a kill switch that stops everything |
| **Reports** | Messages about progress, questions and decisions | Morning brief and notices | One conversation and a daily brief (D39) |
| **Runs on** | Its own cloud computer | Its own virtual machine | Not copied: one laptop is enough here |

**What they share:** a general engine, with the work supplied as instructions, skills and connections. Our first design was persistent, but its sales stages were fixed in code.

**Two warnings:** the hands-on test cites OpenAI's system card as showing moderate scope violations rising from 8.6% to 19.7% between 5 and 10 tasks†. That supports keeping permissions in code. Neither page describes how the product works inside, so the design here is ours.

## Sources

| Source | Read |
|---|---|
| [Project Vend: phase two](https://www.anthropic.com/research/project-vend-2) | Full page |
| [Towards a Science of Scaling Agent Systems](https://arxiv.org/abs/2512.08296) | First quarter verbatim; the rest summarised |
| [Does Multi-Agent Collaboration Pay When Agents Serve Users?](https://arxiv.org/abs/2610.27655) | Abstract and intro verbatim; results summarised |
| [Simulated Customers Never Walk Away](https://arxiv.org/abs/2606.20708) | Abstract verbatim; tables summarised |
| [Lost in Simulation](https://www.alphaxiv.org/abs/2601.17087) | Search snippet only |
| [The Attacker Moves Second](https://arxiv.org/abs/2510.09023) | Search snippets and summaries |
| [Adaptive evaluation of out-of-band defenses](https://arxiv.org/abs/2606.26479) | Abstract and intro verbatim; results summarised; authors sell tooling |
| [Can CaMeLs Talk?](https://arxiv.org/abs/2610.05640) | Abstract and intro verbatim; results summarised |
| [Design Patterns for Securing LLM Agents](https://arxiv.org/abs/2506.08837) | HTML version, summarised |
| [CaMeL](https://arxiv.org/abs/2503.18813) | Abstract |
| [Meta, Agents Rule of Two](https://ai.meta.com/blog/practical-ai-agent-security/) | Page, summarised |
| [OWASP Top 10 for Agentic Applications](https://genai.owasp.org/top-10-for-agentic-applications-2026/) | ASI01 and ASI06, summarised |
| [Where Does Exactly-Once Live?](https://arxiv.org/abs/2609.29095) | Abstract; single-author preprint |
| LangGraph [persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [functional API](https://docs.langchain.com/oss/python/langgraph/functional-api), [fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance), [interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | Full pages, via summary |
| [deepagents](https://pypi.org/project/deepagents/) and [overview](https://docs.langchain.com/oss/python/deepagents/overview) | Pages, plus our offline test |
| [Pi](https://github.com/earendil-works/pi) | READMEs, SDK and RPC docs, summarised |
| [OpenRouter models API](https://openrouter.ai/api/v1/models) | Read live, 21 Dec |
| [Introducing dots](https://openai.com/index/introducing-dots/) and [Claude Duet](https://claude.com/blog/claude-duet) | Makers' pages, summarised |
| [A deep dive into OpenAI dots](https://flaviocopes.com/openai-dots.md) | One person's hands-on test, summarised |
| [Long-running agents](https://www.oreilly.com/radar/long-running-agents/) | Most of it read; the patterns summarised |
| Sim Hours `scenario_constraints`, `world_constraints`; Week 1 `docs/SIMHOURS.md` | Read directly |
| Anthropic context engineering, Yan, Young, EY and the brief's other sources | As quoted in [BRIEF.md](BRIEF.md) |
