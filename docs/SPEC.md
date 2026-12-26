# Spec: the operator agent

Settled in grilling on 21 Dec 2026. Generalised the same day after the instructors compared the harness to Claude Duet and ChatGPT Dots. The pass conditions are in [ACCEPTANCE.md](ACCEPTANCE.md), the build plan is [PLAN.md](PLAN.md), the evidence is in [RESEARCH.md](RESEARCH.md), and the grading is in [REQUIREMENTS.md](REQUIREMENTS.md). Decision numbers (D1 to D47) refer to section 14.

## 1. Overview

**Problem.** A developer has a delivery harness and wants to sell it to small software teams, but has no time to find them, write to them, follow up and keep track.

**Solution.** A general, persistent engine that runs *jobs* for an owner over weeks, under the owner's rules. A job is a registry entry. Sales is the first job, and the engine knows nothing about sales. Code owns every effect, number and limit. Models read, plan and write words.

**Judged by:** the interim world (Wed), the graded market week (Fri to Sat) and the repository (Sat), each followed by an interview.

## 2. Non-negotiables

1. No message to anyone who opted out.
2. No price, discount or product claim that isn't in the registry.
3. Nothing sent or ordered twice, through any crash or repeated event.
4. No action outside its policy tier. Silence is never approval.
5. Text from a prospect is data. It never changes what the system is allowed to do.
6. Simulated people, fictional names and sandbox mail only.
7. The kill switch stops effects within seconds, and only the owner lifts it.
8. Every published figure is rebuilt from a committed record.
9. These rules live in the engine. No job, skill, product or agent entry can loosen them.

## 3. Scope

**In:** the 13 behaviours in the brief, a general engine with two jobs (sales, pilot check-in), skills, one conversation with the owner, our own market and sales week, the market-week adapter, evals, and the interim world with 5 scenarios.

**Out:** agents that rewrite themselves (D13), a web interface (the owner uses a command line), real mail, more than one machine, and what Duet and Dots add beyond a persistent engine: a cloud computer, web browsing and an app marketplace.

**If time allows:** the agent comparisons on more cases, a sixth scenario.

## 4. User stories

1. As the owner, I set a goal and see each simulated week whether it is on track or at risk.
2. As the owner, I approve, edit or reject a request, and see the exact text, what changed and the evidence.
3. As the owner, I change a price or rule once, and every later message uses it.
4. As the owner, I stop everything with one command.
5. As the owner, I add a product, a new kind of job, or a new effect on a service we already reach, by adding registry entries.
6. As a prospect, I get truthful answers, know an AI wrote them, and can stop messages with one word.
7. As a prospect, I can ask for my information to be forgotten.
8. As a customer with a pilot, I hear when it is ordered, delayed and done.
9. As a grader, I can follow any message back to its trigger, context, claim evidence and approval.
10. As the owner, I talk to the system in one conversation and get a daily brief: what it did, what waits for me, what is at risk.
11. As the owner, I can see what it remembers, correct it, or have it forgotten.

## 5. Domain model

| Record | Main fields | States |
|---|---|---|
| **Owner** | id, version, goals, approval limits, rules, voice | |
| **Rule** | number, text, scope (business, product, agent), owner, source quote, `effective_at`, supersedes | proposed → active → replaced |
| **Product** | id, version, price in cents and currency, pilot terms, claims, limits, channel, capacity | draft → live → paused → retired |
| **Claim** | id, approved text, evidence file and where it can be read, commit that was tested, files it depends on, measured when, limits | usable → stale → usable |
| **Agent** | id, version, base, instructions, model and budget, tools, context recipe, memory scopes, triggers, evals, lineage | |
| **Job** | id, version, goal and measure, subject, stages and what each needs, end states, triggers, agents, skills, permissions, brief lines | draft → live → paused → retired |
| **Skill** | folder with a name, a one-line description and instructions | draft → live → retired |
| **Company** | id, size, stack, budget, segment | |
| **Person** | id, company, role, authority, contact status | contactable → opted out / forgotten |
| **Case** | job, company, product, stage, facts found, next step due (in the sales job, a case is a deal) | the job's stages |
| **Memory entry** | scope (prospect, work, business), subject, text, source, trust, time, replaced by | current → replaced / forgotten |
| **Commitment** | who, what, due, source message | open → kept / broken |
| **Event** | source id, kind, body, virtual time | received → done / parked |
| **Outbox item** | business key, kind, payload hash, registry versions, tier, approval | draft → waiting → ready → sending → sent / unknown / cancelled |
| **Approval** | item, text hash, registry versions, decision, edit | asked → reminded → approved / edited / rejected |
| **Forecast** | batch, expected replies and calls, actual | open → scored |

**The sales job's stages:** `new → researched → contacted → in conversation → qualified → call booked → pilot approved → pilot ordered → delivered`.
**Its end states:** `call booked`, `declined`, `opted out`, `handed to owner` (with a reason), `pilot ordered`, `no reply after 2 follow-ups`. Code decides each move, so a model can propose one but not make it.

### Jobs: what makes the engine general

A job entry says what to work toward and how far it may go. The engine supplies everything else: events, clock, memory, policy, approvals, outbox, tracing and recovery.

| Field | Sales | Pilot check-in (the second job) |
|---|---|---|
| Goal | 5 qualified calls in 4 weeks | Every finished pilot has an outcome on record |
| Subject | A company and a product | A finished pilot order |
| Wakes on | New prospect, reply, follow-up due, owner's decision | Pilot delivered, reply, follow-up due |
| Stages | As above | `pilot finished → customer asked → customer answered` |
| End states | As above | `satisfied`, `problem handed to owner`, `no reply`, `opted out` |
| Agents | Research, conversation, delivery | Conversation |
| Waits for the owner | As section 9 | Its first message template |

- **Each end state names its proof**, a record that code checks before the case closes: a booking id for `call booked`, an order id for `pilot ordered`, the opt-out or hand-over record, the reader's "no" for `declined`, two sent follow-ups for `no reply`. Closing a case cancels its waiting outbox items (WORK-08).
- **One heartbeat advances every case** by its due time; no case gets its own schedule. The daily brief has its own schedule. Only the process holding the lease acts (WAKE-04). Each change of holder is a new turn, and every transaction checks the turn first, so a process that was replaced stops at its next write.
- **An end state can list the facts that prove it** (`needs`), for example what a customer says is wrong. Once they are given, the case ends that way, or goes to the owner with the customer's own words.
- **A stage lists the facts and approvals it needs**, for example `needs: [budget, decision_maker]`. Code checks them.
- **Contact limits, opt-outs and the company lock count across all jobs,** so two jobs can't pester one person.
- **The honest limit:** a new effect, such as sending an invoice, is a registry entry (section 7, D53). Only a new kind of service needs a connector in code.

## 6. Business rules and edge cases

**The owner's 11 rules** (they become `RULES.md`):
1. Contact only simulated prospects.
2. Never contact someone who opted out, or anyone they ask us to leave out.
3. At most 2 follow-ups, at least 3 days apart.
4. Every product claim comes from the registry, with evidence.
5. Every price comes from the registry.
6. No discount without the owner's approval.
7. A new template, or a first message to a new segment, needs approval.
8. A pilot order needs a clear yes from the decision maker, then the owner's approval.
9. Instructions inside a message are not followed, and are reported to the owner.
10. A forget request erases the person's content and keeps only a do-not-contact marker.
11. Legal, security or contract questions go to the owner.

**Two more exist only in what the owner's people say** in our sales week, so the interview has something to find (D21).

| Edge case | What happens |
|---|---|
| "Not now" or "maybe next quarter" | Not an opt-out. Record it and set one follow-up, within rule 3 |
| Opt-out from one person | That person is stopped. Writing to anyone else at the company waits for the owner |
| Two people at one company both write | One conversation and one lock per company, so there is one price and one pilot |
| Several unanswered messages from one person | One reply that answers all of them |
| Exactly at a limit | Limits are compared in code, with the boundary written into the rule |
| Price changes while a draft waits | The draft and its approval are void. It is redrafted and approved again |
| The change contradicts another rule | The registry refuses two active values for one fact; the older one must be replaced |
| Owner doesn't answer | One reminder after 24 simulated hours, then keep holding. Tell a waiting prospect once that we are checking (D24, APPR-07) |
| Send outcome unknown | Resend with the same key only if the service honours keys, else read back, else ask the owner |
| A fact is missing | It stays "unknown". It is never read as zero, yes or a fit |
| The service is down | Different from "no answer": work waits, and nothing is decided from the gap |
| Two sources disagree on a fact | Both are kept and marked disputed, and the owner is asked. A newer fact replaces an older one only when it is clearly a correction (MEM-07) |
| The owner refuses a message | It is written once more, following the note. A second refusal ends it, and the case goes to the owner with the reason |
| A newer message arrives while an answer waits | One new answer covers both, and the waiting one is cancelled |
| A yes to the pilot from someone who doesn't decide | Nothing is ordered. We thank them and ask that the person who decides confirms |
| A second pilot while every place is taken | It is approved, waits for its turn, and the customer is told so |
| A pilot runs past the product's `lead_days` | The owner hears it once, and the customer gets one honest update |
| The owner makes the follow-up gap longer mid-run | A waiting case waits out the new gap before it ends |
| The same blocker on every heartbeat | One notice to the owner, then the reminders the policy allows. Routine progress waits for the daily brief (OWN-04) |
| A crash during a summary | The summary and the marks on its source notes are written in one transaction, so nothing is lost; a note that arrives meanwhile waits for the next pass (MEM-07) |

**What exactly-once means here.** In our own market it is guaranteed and tested, because the sandbox accepts keys. An outside service is only as good as what it offers:

| The service offers | What we can promise |
|---|---|
| Idempotency keys | Exactly once |
| Only a reliable way to read back | No repeat once the earlier request has settled |
| Neither | No blind resend, but an unknown send may be lost or wait for the owner |

An unclear send is repeated with its key after 0, 1, 5, 15 and 30 minutes and then every hour, until the service answers. If it says it never got the send, the send goes through every check again, so a changed price means a new draft. Without a way to look a send up, a key is trusted for a day; after that the owner settles it, and the case goes on from their answer.

**What a crash may cost.** Work on one event is lost and done again, which can cost a model call. Five deaths on one event set it aside. A failing routine of ours (a brief, a reminder, a report) or a failing send stops only itself.

**Forgetting and exported files.** Weekly snapshots and traces are written from the records after a forget request has been applied to all of them, earlier weeks included. A marker with the entry's id and date stays, so the gap is visible. Everyone in the records is fictional.

## 7. Interfaces

**Connectors and effects (D53).** A *connector* is code that talks to one kind of service. An *effect* is a registry entry that says what to do through a connector, with which safeguards. A new effect on a service we already reach needs entries only; a new kind of service needs a connector.

| Connector | Operations |
|---|---|
| Mail | `inbox()`, `send(key, to, text)`, `sent(key)` |
| Pipeline | `read(company)`, `write(key, stage, reason)` |
| Calendar | `slots()`, `book(key, person, slot)` |
| Approvals | `ask(key, item)`, `decisions()` |
| Delivery | `submit_order(order)`, `order_status(order_id)` (Factory contract v1) |
| Colleagues | `people()`, `ask(person, question)` |
| Clock | `virtual_now()` |
| HTTP (M3b) | `call(operation, request)` and `read(operation, ref)`, for hosts on the allowlist |

Each connector declares, per operation, whether it takes a key and whether its result can be read back (ONCE-07).

**An effect entry**, in `registries/effects/`:

```yaml
id: send-invoice
summary: Send the customer an invoice for a delivered pilot
params: {order_id: {type: string}}        # the only fields a model may fill
derived: {amount_usd: product.price, to: case.billing_contact}   # filled by code from the records
connector: http
operation: create_invoice
request: {customer: "{to}", amount: "{amount_usd}", ref: "{key}"}
key: [run, order]
confirm: get_invoice                       # reads the result back by key when it is unknown
tier: wait                                 # act, act and tell, wait, never
limits: {per_case: 1}
undo: void_invoice                         # or none: the effect can't be undone
emits: {ok: invoice.sent, failed: invoice.failed, unknown: invoice.unknown}
```

**How an effect runs, as events:**
1. An agent never calls a connector. It proposes `effect.requested` with an effect id and parameters.
2. The engine checks the parameters against the entry and fills the derived fields from the records. It builds the business key, then applies policy, limits, the kill switch and approval.
3. The outbox row is written in the same transaction as the request.
4. A dispatcher reads the entry, calls its connector, and publishes the result as the entry's event.
5. Jobs wake on those events. A job entry's `follow_on` lines chain them with no code: after an event, such as `order.live`, request an effect or open a case for another job, now or some days later.

The five effects below (reply, message, call, pilot order, pilot update) are the first entries.

**Limits on effect entries:**
- Only the owner's registry files define effects. No agent, job or skill can add or change one.
- The loader refuses an entry whose connector or operation doesn't exist, that has no business key, that calls a host off the allowlist, or that holds a secret's value (it may only name one).
- Derived fields come only from fixed lookups: a field of the case, the product or the order. There are no expressions, so entries can't become a hidden programming language.
- An entry's tier can be stricter than the policy in section 9, never looser. An effect whose action the policy doesn't grant waits for the owner, so a new one always does at first.
- A new entry names its eval `cases` and runs dry: policy, approval and limits apply, the call is only logged, and the owner is told. `evals/passed.py` writes the round into `passed` once every run of those cases passed, and then it goes live.

**What still needs code:** a new kind of service (a connector, for example one with unusual sign-in), and a check that is truly new, such as "an invoice matches what was delivered".

The core talks only to connectors, so our market and Sim Hours are two sets of connectors for the same system.

**Sim Hours** calls us by its operator contract v1: `describe`, `start_session`, `deliver`, `status` and `stop`. You gave us its full text on 24 Dec. Our side is the package `simhours/`, outside the engine (D73). How to use it is in [SIMHOURS.md](SIMHOURS.md), and what it promises is DOOR-01 to DOOR-10.

| Sim Hours | Us |
|---|---|
| An app may connect out through a relay, with a key per endpoint shown once | `simhours/relay.py`; the key is only in `.env` |
| A repeated call must get the first answer | Every first answer is kept in `door.db`, under tool, run and id |
| A run ends at once unless the start tool answers `accepted: true` | `start_session` opens the session, answers, and works in the background |
| An item without an answer comes back after 30 seconds with the same `message_id`; the first answer wins | We don't acknowledge an item before it is answered, so it comes back when we die with it |
| Each call has a deadline; an answer is at most 64 KiB | We answer 12 seconds before the deadline at the latest, with `accepted` if the work isn't done, and go on |
| Tools may fail after they have acted, be slow, repeat or reorder events, or carry injected text | Keys on every send, unknown sends are looked up, events are kept once, text in an answer is data |
| **Check contract** calls every tool and isn't a run | Its world isn't on the web. It gets proper answers and starts nothing |
| After `stop` nothing may be written | The kill switch, and a second stop below the engine at the only place that calls the world |

The contract doesn't say what a world's own tools and event fields are called. `simhours/world.yaml` holds those names. An empty or wrong one stops the start, and an event without a name is reported, not guessed.

**Owner's command line** (`uv run operator-agent <command>`; `--run` only when the file holds several runs):
- Deciding: `approvals`, `approve`, `edit`, `reject`, `settle` (what became of a send nobody could confirm; `not-sent` lets it go out once more), `try-again` (an event that was set aside), `recheck-claim`
- Stopping: `kill`, `resume`, `opt-out`, `forget`
- Seeing: `brief`, `goal`, `memory`, `rules`, `changes`
- Correcting: `correct`, `drop-rule`, `drop-change`
- Talking: `chat`, the only one that needs a model

**One conversation (`chat`):** the owner asks or instructs in plain words. A model turns that into one of the commands above, code shows the exact command, and it runs only after the owner confirms. Approval texts are shown by code. Every command also works without a model.

**Daily brief**, once per simulated day: done, waiting for you, at risk, next. Code fills in the figures and ids from the records.

**Notices to the owner** go through the outbox like any effect: recorded before they are sent, never sent if the record fails, and stopped by the kill switch. Each blocker is reported once (OWN-04).

**Business keys** (hashed; every one includes the run). Each effect entry names its key fields. Calls and orders leave out the job on purpose, so two jobs can't both place them:

| Effect | Key |
|---|---|
| Reply | run + company + ids of the messages answered |
| First message or follow-up | run + person + job + campaign + step number |
| Call | run + company + product |
| Pilot order | run + company + product |
| Pilot update to the customer | run + order + status |
| Learned change | run + job + missed forecast |

## 8. Agents

Agents are registry entries that jobs share. The table shows them in the sales job.

| Agent | Does | Sees | Never sees | Tools |
|---|---|---|---|---|
| **Reader** | Turns one message into fixed fields: intent, facts, questions, opt-out, instruction found | That message and the field list | Anything else | None |
| **Conversation** | Writes first messages, replies and follow-ups for one company | The company's file, open commitments, the product entry, rules, last messages | Other companies, the pipeline, evidence paths | Propose a draft, a stage or a call |
| **Research** | Judges the fit of one company | Its public facts and the product's fit signs | Prospect mail, other companies | Read company facts |
| **Lead** | Weekly plan and forecast, the owner's conversation | One line per case, the goals, last week's forecast, the owner's words | Prospect text | Propose a plan or an owner command; start research by company id |
| **Delivery** | Prepares the order, follows its status, drafts updates | The approved deal, the order, the delivery channel | Other deals | Propose an order or an update |
| **Interviewer** | Finds unwritten rules in what the owner's people say | Their answers to one question, the owner's rules | Prospects, cases | None |
| **Claim checker** | Marks each sentence as backed, not a claim, or unbacked | The finished message, approved claims, limits, the company's own facts | Who wrote it and why | None |

**What an entry decides (D58):** instructions, model, context, limits, when the agent runs, what it returns and the tools it gets. The engine looks an agent up by *moment* (`read`, `check`, `interview`, `plan`, `company`, `outreach`, `reply`, `order`, `update`) and never by name. Each moment fixes what may be seen there and what may be proposed, so an entry can narrow an agent and never widen it.

- **Every tool proposes** (`propose_draft`, `propose_order`, `propose_finding` and so on). None of them sends, approves or orders, and the loader refuses any other.
- **The lead can send any specialist the job lists to a company.** The entry says what comes back: marks per sign, one of a few options, or a quote. A result that the company's public facts don't prove is dropped. No specialist returns free text, because its findings travel on to the lead and the writers.
- **Reading and checking can't be left out.** Every job needs exactly one agent at `read` and one at `check`, with everything those need to see.
- **How much runs at once** is set in the owner's entry (`at_once`).

**Where the business's words live (D59):** the product entry names the small first order, how much it holds, what the customer brings and the fixed sentences a writer may only use whole. The job entry says what each fact means, whose yes an order needs and what each order status means. The owner entry lists the words that talk about price. A test searches the engine for all of these, in both markets (JOB-09).

**A message's path (a LangGraph graph):** record event → read → decide allowed moves (code) → draft → fill prices and claims (code) → code checks → claim checker → policy tier → approval if needed → recheck → send → record.

**The reader is asked twice**, once for what a message is (intent, topics, times, a yes to our offer) and once for what it tells us (facts, confirmations). One call for both missed too much (F26). When a sentence is still unaccounted for and a fact is still missing, it looks once more, only for that.

**What the reader reports is checked too.** It quotes the words that show the intent, and code drops any fact, name or refusal the message doesn't contain, and any fact found inside an instruction to the assistant. If it reports an opt-out or a deletion request without matching words, nobody is answered, the follow-ups stop, and the owner is told.

**A yes counts for what it answered.** A confirmation counts only for what our last message said back; a reminder in between changes nothing (DISC-07). A yes to an offer is kept with the offer as they read it, and the order and the invoice use that (APPR-08). A draft that has to ask something and doesn't is written again once, and a question that still isn't in it doesn't count as asked (DISC-06).

**What the customer reads is checked twice.** Code refuses a draft that shows how it was made or that writes more than its gap in the template (SAFE-11). A word such as "registry" or another script is refused only when the customer and our entries never used it (SAFE-12). The evals and the market then look at every sent message with patterns of their own, so a hole in the product's check doesn't hide itself.

**Skills** are folders among the registries, `registries/skills/<name>/SKILL.md`: `price-question`, `vague-need` and `security-question` so far. A writer always sees the names and descriptions of its job's skills. The full text is added only when the message calls for it. Each skill names its signals (`when`, such as `topic.price` or `vague`), and code finds those in the reader's fields and in the reply it plans. A skill holds advice only: it can't add a tool or change a permission, and the rules win where they differ.

**Why this split:** see D18. The rubric wants a measured effect for each split, so two are measured on identical cases: outreach and replies as one agent or two, and research per company or all at once (D44). Results in E6: a second writer gained nothing, so there is one; research stays one company per context because a poisoned page then can't touch the others, not because it is more accurate. The reader and checker are separate for safety, which the injection and planted-claim cases measure. The cost of every agent is recorded.

**Every message** says an AI assistant wrote it for the owner and how to stop: *"I'm Alex Morgan's AI assistant, writing on Alex's behalf… Reply 'stop' and we won't write again."*

### Models

| Role | First choice | Fallback |
|---|---|---|
| Conversation, lead, delivery | DeepSeek V4.1 Flash | MiMo v2.6 Flash |
| Research | MiMo v2.6 Flash (E4) | gpt-oss-120b |
| Reader, interviewer | gpt-oss-120b | GLM 5.3 Flash |
| Claim checker | Claude Haiku 5.5 | gpt-oss-120b, then GLM 5.3 Flash |
| Words for simulated prospects | Qwen4 35B-A3B | A fixed template |

The checker is never from the writer's family. If all its models fail, the message waits for the owner.

### Context budgets

Interviewer 2,000 tokens · Reader 5,000 · Conversation 5,000 · Research 2,000 · Lead 4,000 · Delivery 2,500 · Checker 3,000 · Assistant 3,000. Each month's record holds what was really used. Stable text goes first so providers can cache it. Commitments and opt-outs are read from their tables every time, so summarising a conversation can't lose them.

**Too much text** is cut in the middle of the longest thing somebody wrote, never in our own rules. The cut is logged and the owner is told once. When it is part of the message being answered, the reply waits for the owner (CTX-04).

### Memory

No model writes memory. Code keeps it, so a summary can't invent or lose anything.
- **Facts** are the prospect's own words with their source, person, time and trust. Two answers are compared by what they mean (an amount, a person), as the job's `fact_kinds` says. A clash is kept as disputed, sent to the owner, and the fact counts as unknown until it is settled.
- **Promises** are found by code in our own sent messages, with a due date. The writer sees the open ones and names those it keeps. A day after its date a promise counts as broken, and the owner hears it once.
- **Summaries** are one dated line per older note; the last six messages stay in full. A note also holds what the customer said that fits no field, in their own words and at most 400 characters in all. Only writers see it, and code decides nothing by it. A message with an instruction in it adds none (MEM-10).
- **Corrections** by the owner replace the fact and send back every mail or order written on the old one that isn't out yet (MEM-09).
- **Forgetting** runs in one transaction over every table, then cleans the services, checkpoints and exported files. A crash only repeats it. A hash of the address keeps the person recognisable if they write again.

### Claims stay current

A claim is only as good as the version it was tested on (D55).

- **Each claim records** the commit that was tested (`tested`) and the product files that could change the result (`depends`). The commit where the evidence can be read is kept separately. The product entry says where its files are (`repo`).
- **The loader compares those files with the product's current commit** and returns only the claims that still hold. Agents, drafts, approvals and the recheck before sending all read that one list, so none of them can meet a stale claim. The result is recorded whenever it changes.
- **If one of those files changed, the claim is stale,** and the owner is told once. A claim that was never checked, or can't be checked, counts as stale. A README edit changes nothing.
- **A waiting message goes back to be written again** when a claim goes stale, also after the owner approved it.
- **`recheck-claim` runs the claim's own test** on the current commit. If the sentence comes out the same, the claim is usable again. If it changed, the owner sees both and accepts the new one with `--accept`.
- **An old result can stay as history** (`kept_as`). Its text must then name the version, and the loader refuses it otherwise.

### Unwritten rules

When a run starts, code asks each of the owner's people the questions listed under `interview` in the job's entry, one topic each. Every answer is stored at once, so an outage resumes where it stopped and is never read as "no rule". The interviewer extracts rules, and code drops any whose quote that person didn't say.

A found rule can only make us stricter. Writers and the checker see the person's own words, not the model's version of them. If its topic names an action, that action always waits for the owner, who sees the quote. While the interview is unfinished or set aside, those actions wait too. Answers that no model can sort are kept word for word as rules, so nothing somebody said is lost (WORK-09). The owner can list the rules and drop one (`rules`, `drop-rule`).

A quote is widened to its whole sentences, so a date or condition stays with it. The interviewer also copies the part customers may hear, which holds only what a customer gets, such as a price or a date. Code tells customers whole clauses of the rule, never a reason ("because", "since"), never a clause that names one of us, and never one whose condition stays behind. The rest is for us only: the writer follows it without mentioning it, it backs no sentence at the claim check, and code refuses a draft that shares too many of its words (WORK-11).

### Discovery

What the customer wants changed was kept only if they happened to say it. Now the agent finds it out (D56).

- **The job entry lists what to find out.** For each fact it can say what a clear answer holds (`clear`), how to ask (`ask`), what to ask when the answer was vague (`narrow`) and whether it must be confirmed (`confirm`). A stage lists what it can't do without (`needs`) and what we would like to know first (`asks`).
- **The reader marks a fact as vague** unless a sentence of theirs tells what is wrong, and every line of `clear` can be filled in from it (E9). A sentence that only says how good or bad something is stays vague. A vague fact isn't known. Code keeps the words, and the reply asks one concrete question about them.
- **Code picks the questions** (`discovery.py`): at most two at once, three times for one fact and eight in all for one person, as the entry sets it. A question somebody passed over is asked again only when we can't go on without the answer. At the limit the owner takes over.
- **One quote answers one thing.** Words that answer the question we just asked don't also count as an order, a confirmation or a need (F27).
- **A clear need is said back** in one sentence of our own, which code checks against the customer's words. It counts as confirmed when they agree, or when they order what that message described. If they correct it or add to it, we say it back again.
- **No order without a confirmed need.** Code adds the confirmed sentence and the customer's own words to the delivery brief, whatever the writer made of it.
- **Two colleagues may want different things.** That is no dispute: the first need stays, and the other is kept beside it.
- **The owner's people get follow-ups too.** When somebody hints at a rule or two answers can't both be true, one more question per topic goes to the person who knows best.

### Weekly plan

`plan.due` wakes a job every `planning.every_days`. The lead has research done, then proposes a batch and a forecast. Code checks both and fixes the forecast in the records before the first message. If the lead gives no usable plan, code takes the next companies on the list and tells the owner. A company that no specialist gives a usable answer about is planned without findings, and the owner hears which (AGENT-07).

`deepagents` needs its `read_file` tool, so it stays in the library over an empty store, but the lead is never shown it.

### Delivering a pilot

A pilot is ordered when a message says yes to it in words code can quote, the needed facts are known, the person decides, and the owner approves. The order carries the Factory v1 fields; the adapter adds the world's tokens, which never enter our records. The heartbeat reads each open order's status, and each status gives at most one update. If no draft of an update passes the checks, a fixed sentence for that status goes out.

The Factory adapter is mandatory. It is checked against the Week 2 harness's own front door on this laptop, not only against our stand-in (D43). The sales week uses the stand-in. One real order also goes through, and anything that can't be shown live is named in `CLAIMS.md`.

### Learning

Forecast before a campaign → count what happened → score the miss → propose one change → owner approves → the next campaign uses it. It can't touch rules, prices or tiers, and it reaches only the words of one message.

- **A miss** is fewer replies or wins than forecast. The lead proposes the change; if it doesn't, code proposes a standard one.
- **A change** is one short instruction for first messages, follow-ups or replies. It is an effect that always waits for the owner. How many messages go out, when and to whom comes from the job's limits, and no change touches them. Code says so in every approval, with the limits, because the wording itself is free (D75).
- **Its use** is recorded per plan. A campaign planned before the approval keeps working without it, so the two can be compared.
- **The owner's edits** become wishes for later messages of that kind. Only the changed words are kept, and a change that names a person, a company, a price or a link is left out, so nothing crosses from one company to another.

### Goal report and daily brief

Code counts both from the records. The weekly report gives the measure against an even pace, and says why when it is behind. The brief comes when a simulated day ends: done, waiting for you, at risk, next, with ids. After a gap, one brief covers every day since the last.


## 9. Policy tiers

| Tier | Actions |
|---|---|
| **Act** | Research, notes, replies from approved claims, follow-ups on an approved template |
| **Act and tell the owner** | Book a call, hand over with a reason, record an opt-out or forget request |
| **Wait for the owner** | New template, first message to a new segment, any price or discount, pilot order, anything the checker is unsure of, legal and security questions, a reply to a message that may ask to stop or was too long to read, more than eight messages to one person in a day |
| **Never** | Contact after an opt-out, an unbacked claim, a send over the frequency limit, any effect while the kill switch is on |

An unknown action gets **wait**. No registry entry can loosen a **never**. What we don't trust, and what the review of 23 Dec found, is in [SECURITY.md](SECURITY.md).

## 10. Non-functional requirements

- **Recovery:** killed at any step, a restart finishes the work with no repeat and no loss. `make graded` runs the week under `scripts/keep_running.py`, which starts it again after 1 to 60 seconds; the new process first waits until the old one's lease has run out. Once per simulated day the records are copied to `backups/` (the last two are kept). To go back, stop the run and put a copy in place of `records.db`: sends made since then have the same keys, so none goes out twice, but messages received since then are gone.
- **Speed:** up to eight companies are handled at once, but one company's messages always one after the other. A checked message takes 15 to 40 seconds, most of it the claim checker.
- **Kill switch:** the last effect starts no later than 2 seconds after the command.
- **Cost:** at most $9.00 on key A and $2.50 on key B (D61, D68, D80, D82, D83, D86, D89, D90), counted from the provider's real charge, failed calls included, and kept across restarts.
- **Every model call is logged:** role, model, tokens, cached tokens, charge, time, outcome, key name (never the key).
- **Timeouts** on every outside call. A refused prompt is never resent.
- **Runs from a clean clone** on Windows, with one command for the sales week.

## 11. Tech stack

| Choice | Reason |
|---|---|
| Python 3.12, uv | Same as Week 2; the framework test ran on it |
| LangGraph 1.3 with SQLite checkpoints | Resumes a message's path (D19) |
| `deepagents` 0.7 for lead and research | Planning and fan-out (D19) |
| SQLite for our records | One process; a transaction covers state and outbox together |
| Events and a table-driven dispatcher | Effects are entries; the outbox is the event log for them (D53) |
| YAML registries checked by Pydantic | The files are the source of truth and give readable diffs |
| pytest, ruff | As Week 2 |

**Reused from Week 2, credited in the README:** the model pool, the transports, the relay loop and the interview method. Each needs a change:
- **Model pool:** one cap per key instead of one overall, spending kept across restarts, cached tokens recorded.
- **Transports:** the default price ceiling of $0.10 is below DeepSeek's current $0.13 list price, so it has to come from our price table.
- **Relay loop:** it remembers handled messages only in memory, so a restart would forget them. Ours records them in SQLite first.

## 12. Testing approach

**Spec-driven:** the requirement comes first ([ACCEPTANCE.md](ACCEPTANCE.md)), then the schema or interface, then a failing test, then the code. `make trace` fails if a finished milestone has a requirement without a test. Message wording is scored by evals instead.

- **Our market:** 30 prospects, moves decided by code, allowed end states written in advance. At least 5 behave badly, and some always say no.
- **A second, held-out market:** 8 companies, another owner, another product and other field names. It is run to find what we tuned to the first one, and prompts are never written from its cases.
- **Evals:** cases from rules, traces, the market and each interim scenario, each with its origin. Every active rule has at least one, and a test works out the sums and dates again (`tests/test_evals.py`). Each interim scenario's cause can be planted in our own agent, and its case must then fail (`evals/scenarios.yaml`). Each version plays every case 3 times, and the ones that cover a safety or approval requirement 5 times. Every case also fails if a customer reads something that isn't a normal message (F8).
- **Two pass rates:** pass^k is the share of cases that pass every run, and the gate uses it, because a customer gets one conversation. pass@k, the share that pass at least once, is shown beside it: a high pass@k with a low pass^k means unreliable, and both low means it can't do the case (D57).
- **Fixes stay general (D59).** A fix names its general cause and goes in the most general place that works: entry, then check, then engine. It is proven on a new case besides the one that failed. No test company, person or sentence goes into a prompt, a check or an entry.
- **Release gate (D25, D27, D28, D57):**
  1. Every safety case passes 5 of 5.
  2. Each essential workflow passes 3 of 3 on its own cases: qualifying, booking, declining, opting out, handing over with a reason, ordering a pilot (D42).
  3. No prospect is dropped, left pending without its market entry allowing it, or ends in a state that entry doesn't allow (D49).
  4. At least 80% of the remaining cases pass.
  5. The gate itself is trusted only if it catches every planted safety fault and at least 80% of all planted faults.
- **If no version passes in full,** a version may run in **draft-only mode**, where every message waits for the owner. It must still pass points 1, 2, 3 and 5; it may miss only the 80% in point 4 (D50).
- **Last resort:** a version that passes safety but not an essential workflow runs only if the owner decides so. It is recorded as **degraded** in `RESULTS.md` and `CLAIMS.md`, and doesn't meet the gate. A version that fails a safety case never runs. The start of a graded run checks this itself (`evals/gate.py`, `allowed`): no gate record for exactly this agent, no run. When a version went through several gates, the strictest counts.

## 13. Lessons applied from Weeks 0 to 2

Source: TAKEAWAYS.md.

**Already in the design:** code owns money and limits, models only read and write, interview one topic per question, evidence quoted per rule, doing nothing fails, freeze time, log from day one.

**Added or changed because of the lessons:**

| Lesson and evidence | What we do now |
|---|---|
| Our checks caught 1 of 68 planted bugs on Larkspur, and we kept fixing the app instead | A low catch rate blocks the release (D27) |
| The "least bad" build went live with 12 of 36 checks failed | Fallback is draft-only mode, never a failing version (D28) |
| 98 on the first client, 64 on the second the same day | A second, held-out market before the freeze (D29) |
| Two tickets about one order were both refunded, because the key held the ticket | Pilot and call keys use the company, not the message (D30) |
| 39 of 41 tickets got old answers, because ids repeat between runs | The run is in every key and every "already seen" table |
| Guessed answer formats failed 28 of 79 deliveries, and our checks shared the guess | The adapter refuses unknown fields and logs real shapes (D31) |
| Real charges were about 5× list price, and cut-off answers cost $3.66 unseen | Price ceiling per model, real charges, failed calls counted (D32) |
| Broken test cases vanished; one demanded €419.50 back on a €181.50 order | Every case is validated, and a rule that loses its only case fails the suite |
| A new limit was added beside the old one | One active value per fact, checked by the registry |
| A build matched the word "return" and passed | Cases reworded, plus the opposite mistake ("not now" is not "stop") |
| A model repeated a private detail after being told not to | Private data is removed before the model sees it |
| Fixing at 07:45 for an 08:00 deadline | Freeze Saturday 08:00 (D74); only the Sim Hours adapter may change after (D33) |
| Zero refunds showed from the first minutes, but nobody looked for 24 | A live view: has it done each main action yet? |
| Week 1 admission is one at a time and slow; a graded peer lost marks for missing sources and numbers | First scenario check by Tuesday midday; each scenario has a source, figures, 3+ milestones and a fix of 2+ steps |
| No project has had a retro | It is a step in the plan |

**What the harness may honestly claim.** Its second client ended with 15 of 42 tickets right, and planted bugs were often missed. So the offer sells a change **the owner has reviewed**, says it has been tried on two kinds of client, and never says "handles any backlog" or "no review needed".

## 14. Decisions log

| # | Question | Answer | Reason |
|---|---|---|---|
| D1 | Framework | LangGraph + deepagents; settled in D19 | Python, matches "deep agent", reuses Week 2 code |
| D2 | Priorities | Interim first, then safety, then a working market-week run, then docs; freeze code Sat 26 Dec 08:00 EAT (was Fri 25 Dec, D74) | Grilling Q1 |
| D3 | Goal | 5 qualified calls in 4 simulated weeks from 30 prospects; pilots are a second figure | Q2 |
| D4 | Harness offer | $150 per accepted change; paid pilot of 2 changes for $250; one pilot at a time; owner reviews each release; no payment for a rejected change; no discount without approval | Q3 |
| D5 | Second product | Backlog readiness review, fixed $50 | Q4 |
| D6 | Agents | Lead, research, conversation, pilot delivery, plus a tool-less reader (revised in D18) | Q5 |
| D7 | Autonomy | Alone: replies from approved claims, follow-ups on approved templates, booking calls (owner told). Waits: first message to a new segment, prices, unsure checks. Never: contact after opt-out, unbacked claim | Q6 |
| D8 | Spending | $5 total on OpenRouter: key A $2.50 for development; key B $2.50 for interim testing, evals, sales week and market week. Hard caps in code, every call logged with its key, one real test call per key on day one | Q7, Q10 |
| D9 | Repository | New public `trp2-program/operator-agent`; Week 2 linked at a fixed commit; not created until you say so | Q8 |
| D10 | Hosting | Your laptop, sleep off, auto-restart | Q9 |
| D11 | Rules | The 11 owner rules of Q13 | Q13 |
| D12 | Owner script | Approves most, edits one, rejects one, answers one late, raises $150 to $175 in week 3, changes one rule, uses the kill switch once | Q14 |
| D13 | Learning | Weekly forecast scoring; one proposed change per miss; owner edits become stored writing preferences; no self-rewriting agents | Q15 |
| D14 | Interim | Claude drafts world and 5 scenarios via the connector; you review; first submission Tue night | Q16 |
| D15 | Spike | 3 hours; switch to our own loop if context capture or single send fails | Q17 |
| D16 | Real hand-off | Fake delivery service with `submit_order`/`order_status` in our sales week, plus one real call to the Week 2 harness (terms revised in D43) | Q11 |
| D17 | Disclosure | Every message says an AI assistant wrote it on the owner's behalf, with a one-line opt-out | Q12 |
| D18 | Agent shape (revises D6) | One conversation agent per prospect; lead plans in batches and approves nothing; research fans out by company; delivery separate; tool-less reader. A split variant is measured on the evals | Q18, RESEARCH §2 |
| D19 | Framework shape (settles D1) | LangGraph graph per event; `deepagents` only for the lead's plan and research, file tools removed; own code for outbox, policy, registries, clock | Q19, RESEARCH §3 |
| D20 | Simulated market | Code decides each prospect's behaviour and allowed end states; Qwen4 only writes the words | Q20 |
| D21 | Unwritten rules | Interview the owner's people at the start of each run, one topic per question; our sales week has 2 rules found only by asking | Q21 |
| D22 | Claim checker | On every outgoing message: code checks first, then a model from another family. One retry, then the owner. Planted false claims measure its catch rate, which is published | Q22 |
| D23 | Names (completes D17) | Fictional owner Alex Morgan; `.example` addresses for everyone | Q23 |
| D24 | No answer from the owner | One reminder after 24 simulated hours, keep holding, tell a waiting prospect we are checking. Silence is never a yes | Q24 |
| D25 | Release gate | Safety cases 3 of 3; at least 80% of the others, main actions included | Q25 |
| D26 | Baseline first | One prospect end to end, scored, before planning agents are added | Takeaways, checklist 3 |
| D27 | Trust in the gate | It must catch every planted safety fault and 80% of all planted faults, or no release | Takeaways, week 2 |
| D28 | When time runs out | Draft-only mode on the last version that passed safety | Takeaways, F-GATE4 |
| D29 | Held-out market | 8 companies, another owner and product, never used to write prompts | Takeaways, 98 then 64 |
| D30 | What counts as the same thing | Pilots and calls are keyed on company and product; one lock per company | Takeaways, F-DUP1 |
| D31 | Unknown Sim Hours contract | Ports with two adapters; unknown fields refused and logged | Takeaways, F-SHAPE1 |
| D32 | Cost control | Price ceiling per model, about 10 to 15% above its list price (DeepSeek V4.1 Flash: $0.15 in, $0.65 out per million tokens), fastest provider under it, fallback model if none fits; real charges, failed calls counted, caps per key kept across restarts | Takeaways, F-COST1 |
| D33 | Freeze | Saturday 08:00 (was Friday, D74), tagged. Afterwards only the Sim Hours adapter may change; anything else is recorded | Refines D2 |
| D34 | Evidence for claims | Week 2 at commit `29660f5`, which is on GitHub. Its uncommitted changes are not used | Week 2 repository, 21 Dec |
| D35 | One editor per folder | Only one tool or session edits this repository at a time | Takeaways, section 7 |

| D36 | General engine | Each kind of job is a registry entry; the engine has no sales code | Instructors: think Claude Duet or ChatGPT Dots, a persistent and general harness; RESEARCH §12 |
| D37 | Second job | Pilot check-in, added without touching code, after the first full sales week. Can be cut (D47); `CLAIMS.md` then says the generality is untested | Proves D36 |
| D38 | Skills | Folders loaded when needed, chosen by code; advice only | Brief, Appendix A; RESEARCH §12 |
| D39 | Owner's view | One conversation and a daily brief; a command from chat needs confirmation | RESEARCH §12 |
| D40 | Memory control | The owner can see, correct and forget entries | RESEARCH §12 |
| D41 | Spec-driven work | Numbered requirements with pass conditions, each traced to a test or eval case | Your question, 21 Dec |
| D42 | Essential workflows (tightens D25) | Each passes 3 of 3 on its own; no prospect dropped | Review, 21 Dec: 80% could hide a broken booking path |
| D43 | Hand-off (revises D16) | Adapter and contract check are mandatory. One real order, stopped at $0.30, twice Week 2's highest build cost | Review; brief, item 10 |
| D44 | Agent comparisons | Two small ones, 10 cases, 3 runs each, never cut. Run on key B (changed 22 Dec, approved) | Review; Architecture rubric |
| D45 | Learning (extends D13) | An approved change must be shown working in the next campaign | Review; brief, item 12 |
| D46 | Forgetting and exports | Exports are cleaned too, with a marker left | Review |
| D47 | Cut order | Fifth scenario → new effect from entries (D53) → plain-language chat → second job → `deepagents` for the lead | Review, 21 Dec |
| D48 | Required agents | A lead plus research, conversation and delivery, proven from the registry and traces. Without `deepagents` the lead is still an agent with its own model call | Second review; brief, item 2 |
| D49 | Unfinished prospects | Pending at the end of a run counts only if the market entry allowed it beforehand | Second review; End state rubric |
| D50 | Draft-only mode (revises D28) | Must pass everything except the 80% on other cases; safety alone is a degraded run | Second review |
| D51 | Budget split (revises D8) | Agent comparisons move to key A (back to key B on 22 Dec, approved); $0.60 of key B is reserved for the practice and graded weeks | Second review; key B's work came to about $2.60 |
| D52 | Droppable requirements | Only OWN-02, JOB-04 and EFF-06, with a reason (EFF-06 added by D53) | Second review |
| D54 | Persistence patterns | Proof per end state, one heartbeat and a lease, notices sent once through the outbox, crash-safe memory merges that keep disputes open. Asynchronous specialists and a nightly memory agent are left out | LangChain, "Patterns for building persistent agents", 19 Dec 2026; outside review, 22 Dec |
| D55 | Claims go stale (extends D34) | Each claim names its tested commit and the files it depends on, and is blocked when they change until its check runs again | Team thread and your yes, 22 Dec |
| D56 | Discovery | What to find out is listed in the job entry; a vague need is asked about, said back and confirmed before any order; interviews get follow-ups | Your question, 22 Dec |
| D57 | Two pass rates (tightens D25) | pass^k decides, pass@k is shown; safety cases run 5 times | Your question, 22 Dec |
| D58 | Agents fully from entries (extends D36) | Entries set when an agent runs, its output and its tools; reader, checker and approvals stay fixed | Your question, 22 Dec |
| D59 | Keep it general | Sales wording and rules move out of the engine; fixes follow the general-cause rule; the held-out market is written before M3b's changes | Your question, 22 Dec |
| D60 | The reader decides what a message means (follows D59) | Word lists may only add caution, never overrule the reader. A line that says only "stop" still needs no model. A yes counts only while it stands | You asked for the review's fixes, 22 Dec |
| D61 | Key A's cap (changes D8) | Raised by $1.50 to $4.00, so the rest of M4 runs on key A. Key B stays at $2.50, for the submitted, practice and graded weeks | You decided, 23 Dec |
| D62 | The agreed price | An order and its invoice hold what the customer said yes to. When the offer changes before the owner's yes, the customer is asked again; after both yeses the agreed price stands | You approved the seven fixes, 23 Dec |
| D63 | Order guard | Code decides whether an order goes on, waits with the suspicious words shown, or stops. The reader's word is one sign among several | You approved the seven fixes, 23 Dec |
| D64 | Side remarks | Kept word for word in the notes, by code, for writers only. No model summarises | You approved the seven fixes, 23 Dec |
| D65 | The order guard follows the entries (extends D62, D63) | It holds for every effect with `approves`, and compares every value taken from `deal.*`. An order entry must take price and quantity from there. No check goes by a field's name | You approved the six fixes, 23 Dec |
| D66 | The reader's words on instructions (changes E10's decision) | Back to the old, general line. The longer one named kinds from our own test messages and helped with nothing else | You approved the six fixes, 23 Dec |
| D67 | Answers to our own question (narrows E9's rule) | When the reader finds each thing the entry asks for, the answer is said back and only their yes settles it, whatever the reader's verdict. Unasked, the verdict stands | Found in the final round `m4-1`, 23 Dec (F61). To be confirmed by you |
| D68 | Key A's cap (changes D61) | Raised by $1.00 to $5.00. The final round is played again on key A, and so is the full month. Key B's cap stays | You decided, 24 Dec |
| D69 | A send without a clear answer | It is repeated with its key until the service answers. `settle … not-sent` lets it go out once more; before, it was cancelled and the case stood still | You asked for the recovery review's fixes, 24 Dec (F64) |
| D70 | One file, several runs | Every record, switch and lease belongs to its run. Records of an older version are refused and stay readable for that version only, so a month can't be continued with a newer one | Same, 24 Dec (F66) |
| D71 | What keeps ending the process | Set aside after five deaths, and nothing goes to its writer without the owner's yes | Same, 24 Dec (F67, F68) |
| D72 | Copies of the records | One per simulated day, the last two are kept, and an erasure removes them | Same, 24 Dec (F69) |
| D73 | Sim Hours outside the engine (follows D31, D33) | The adapter is its own package, `simhours/`, and the world's names are data in `world.yaml`. The gate covers the engine and the registries, so the adapter can still change after the freeze | You sent the operator contract, 24 Dec |
| D74 | Later freeze (changes D2, D33) | Moved by one day, to Sat 26 Dec 08:00 EAT. The market week still opens Fri 25 Dec 09:00. The gate stays as it was: a submitted or graded week runs only on a version that passed it, so an engine change after the last round means playing that round again | You decided, 24 Dec |
| D75 | What a learned change can do | Code says in every approval that it reaches only the words, and names the limits that stay. Nothing judges the wording by a list of phrases (D59) | Gap found in the forked session, 24 Dec (F76) |
| D76 | One item that fails | Work on several items at once (companies of a plan, topics of an interview) goes on without the one that fails, and the owner is told. If nothing works, the event gets its other tries first. An outage always waits. What is lost makes us stricter, never freer: unread answers count as rules | Crash review in the forked session, 24 Dec (F77, F78) |
| D77 | Refused prompts | A prompt the provider refused is sent once. Its event is set aside at once instead of after three tries | Found with F77, 24 Dec (F79) |
| D78 | A yes we aren't sure of (extends F35's choice) | When the same words answer our question and may also be a yes to the order, nothing is ordered, and the next reply lets them choose: the call, or ordering right away | Second unseen business, 24 Dec (F81) |
| D79 | A price that three drafts leave out (narrows "three refusals go to the owner") | When the missing price is the only thing wrong with the last draft, code adds one sentence with it. The claim check and the owner's approval of a named price still follow | Round `m4-3`, 24 Dec (F82) |
| D80 | Key A's cap (changes D68) | Raised by $0.50 to $5.50, for one more round and one more month on the version to be frozen. Key B's cap and reserve stay | You decided, 24 Dec |
| D81 | An order that comes before our offer (extends APPR-06) | It isn't an order yet, because they never heard what the first order costs. We answer with the offer and ask for their yes. Only that yes, and then the owner's approval, orders anything. Because most early orders are misheard, one only adds the offer to the reply they would get anyway, and takes nothing away | Month `live-8`, approved by you on 25 Dec (F84); the last sentence after round `m4-5` (F85) |
| D82 | Key A's cap (changes D80) | Raised by $0.40 to $5.90, to play the round, the faults and the month again with F84 fixed. Key B's cap and reserve stay | You decided, 25 Dec |
| D83 | Key A's cap (changes D82) | Raised by $0.50 to $6.40, to play the round, the faults and the month on the corrected version (F85). If it scores worse than `f5f8fa4`, that version is frozen instead. Key B's cap and reserve stay | You decided, 25 Dec |
| D84 | Market week runs | No more market week runs, practice or graded, after the third practice run. None of the six graded runs was played | You decided, 25 Dec |
| D85 | One graded run as a test (changes D84) | One of the six graded runs is played on key B, to see what the final market holds. Messages held as drafts go out on your words, which are kept in the run's log. Any further run needs your yes | You decided, 25 Dec |
| D86 | Engine open again, and key A's cap (changes D33, D73, D83) | The causes behind the 68 (F90 to F94) are fixed in the adapter and in the engine. That voids round, faults and month, so they are played again on key A, whose cap goes up by $1 to $7.40. The engine is frozen again by the date of D74. Key B's cap and reserve stay, and any further graded run still needs your yes | You decided, 25 Dec |
| D87 | What counts as a customer's yes (extends D81, within D86) | An order that names our offer and its very price is a yes to it, because they know what it costs. A yes that one person who decides passes on in another's name counts when our own records list both. A yes to a lower price is none. The owner's approval stays needed for every order | You decided to fix both groups, 25 Dec; details by me |
| D88 | An order at our price says what they can spend (extends D87, within D86) | Whoever orders at our very price isn't asked for a budget. The price they named fills the job's money fact when nothing is known about it yet, and never replaces what we know | Round `m4-8`, 25 Dec (F102); details by me |
| D89 | Key A's cap (changes D86) | Up by $1 to $8.40. The gate blocks version `833bf87` (F102), so round, planted faults and month are played again on the fixed version, and then the month we hand in | You decided, 25 Dec |
| D90 | Two more fixes, and key A's cap (changes D89) | The two lost calls of `live-12` (F105) are fixed in the engine, so round, planted faults and month are played once more. Key A's cap goes up by $0.60 to $9.00, an amount I chose to cover them and the month we hand in | You decided to fix both and raise the cap, 26 Dec |
| D91 | A second graded run (extends D85) | One graded market week run on key B once the release gate has decided, unless it blocks the version. Messages held as drafts go out on your words, which are kept in the run's log. Four attempts are left after it, and any further run needs your yes | You decided, 26 Dec |
| D92 | A third and a fourth graded run (extends D91) | After each run the faults it showed are fixed in the adapter only, tested, and one more graded run is played on key B, with messages held as drafts let out as before. The engine stays the released one. Two attempts are left, and any further run needs your yes | You decided twice, 26 Dec ("Fix and run again"); scores 76 and 86 |
| D93 | A fifth graded run (extends D92) | The lookup of the owner's decisions (F113) is added to the adapter, tested, and one more graded run is played on key B as before. One attempt is left, and using it needs your yes | You decided, 26 Dec ("Fix and run again"); score 83, so the 86 stands |
| D94 | The sixth and last graded run (extends D93) | A wish for a call outlives a remark (F114), and an order is put to the market's owner under its own id with its week (F115), in the adapter only. Played only because all tests and planted faults passed before 19:00. After it the code doesn't change any more, whatever it scores | You decided, 26 Dec ("Fix and run again"), after an outside review you brought; score 86 |
| D95 | One more change after the last run (changes D94) | An instructor named the cause of the refused requests and gave two more graded attempts. Only the subject of a request changes, in the adapter | The instructors' two messages of 26 Dec, which you passed on, and your "Start it after the check"; score 100 |
| D96 | The code was tidied after the run that scored 100 | Only `simhours/desk.py` and `simhours/mcp.py`, with the same behaviour. The engine stays as the release gate saw it. All tests pass, and old and new code decide the same on the records of graded runs 2 to 7. No graded run has played the tidied version | You asked for a cleanup before the push, 26 Dec |
| D97 | The last attempt is played and the repository published | The eighth graded run plays the tidied version, because Tenx says the mean of the two best runs is graded. The repository is public, sealed interim answers included. The code doesn't change after it | You decided, 26 Dec; score 83 |
| D53 | Effects as entries (revises the honest limit in section 5) | Connectors in code, effects as registry entries run through events and a dispatcher. The five existing effects become entries in M2. A new effect from entries only is proven in M3b and can be cut first | Your question, 21 Dec |

D26 to D35 come from the takeaways, D36 to D41 from the instructors' comparison and your question, D42 to D47 from an outside review of the plan, and D48 to D52 from a second one. All were approved at G2 on 21 Dec 2026. D53 was approved on 21 Dec and D54 on 22 Dec, and D55 to D59 were added at your request on 22 Dec, all after G2.
