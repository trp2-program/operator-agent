# Plan

Builds what [SPEC.md](SPEC.md) describes, in the order: requirement in [ACCEPTANCE.md](ACCEPTANCE.md), then schema, then failing test, then code. Times are EAT. Approved at G2 on 21 Dec 2026.

## Schedule

| When | Milestone | Must be true at the end |
|---|---|---|
| Mon 21, evening | M0 Setup and provider test | Both keys answer, or we know which models they can't reach |
| Tue 22 | M1 Interim world | **First submission Tuesday night** |
| Tue 22 to Wed 23 | M2 Baseline: one prospect end to end | Survives a kill at every step with one send |
| **Wed 23, 23:00** | **Interim due** | At least 3 admitted scenarios, 5 intended |
| Wed 23 to Thu 24 | M3 First full sales week | Four simulated weeks run, and no prospect is dropped |
| Wed 23 to Thu 24 | M3b Generality | The second product runs from entries alone, and no pilot is ordered without a confirmed need |
| Thu 24 | M4 Evals and planted faults | A version went through the gate |
| Fri 25, from 09:00 | M5 Sim Hours adapter, practice market | Check health and Check contract pass |
| Fri 25, midday | M4 closes: last round, month and planted faults on one version | The gate passes. An engine change after this needs a new round |
| Fri 25, afternoon | M6 Submitted sales week | Records committed |
| Fri 25 evening to Sat 26 midday | M7 Graded market week | Run finished, record saved |
| **Sat 26, 08:00** | **Freeze, tagged** (moved from Friday, D74) | |
| Sat 26, by 20:00 | M8 Documents, submission check, retro | G3 |
| **Sat 26, 23:00** | **Everything due** | 3 hours of slack before this |

**If we fall behind, cut in this order:** the fifth scenario → the new effect from entries (the dispatcher stays table-driven) → plain-language chat → the second job (the engine stays general) → `deepagents` for the lead (it stays an agent with its own model call, in a plain graph step). The fourth scenario stays as a spare until three are admitted.
**Never cut:** opt-outs, the outbox, approvals, crash tests, planted safety faults, the Factory contract check, the agent comparisons, the learning loop, the second product.

## Architecture

```
operator_agent/
  core/        clock, events, outbox, policy, approvals, kill switch, leases, store (SQLite)
  registry/    Pydantic schemas (jobs included), loader, conflict check
  agents/      one executor, context builder, skill loader (the agents themselves are entries)
  graph.py     the path of one event
  models/      pool, transports, call log (from Week 2, changed)
  connectors/  ours/ (sandbox); http/ in M3b
  effects/     effect loader and dispatcher (the effects themselves are entries)
  cli.py       commands and the owner's conversation
simhours/      the front door for Sim Hours: relay, five tools, one session per run (D73)
registries/    owner, jobs, products, claims, rules, agents, templates, effects (YAML)
market/        prospects, owner's script, held-out market, engine
evals/         cases, runner, planted faults, results
memory/  traces/  tests/  scripts/ (rebuild RESULTS.md, trace requirements)
```

**Dependencies point inward:** `core` knows nothing about models, LangGraph or Sim Hours, and no engine code should know about sales. Stage, product and job names are already kept out (JOB-01); what is offered, who must say yes, status sentences and price words come from the entries too (JOB-09).

## Milestones

### M0: Setup and provider test
Covers COST-01 to COST-04.
- [x] Scaffold: uv project, ruff, pytest, `Makefile`, `.gitattributes` (LF), `.env.example`. *Done when* tests run from a clean clone.
- [x] `make trace`: links the brief's behaviours to requirement ids, and ids to tests and eval cases. *Test:* it fails on a missing id, an unknown id and an unmapped behaviour.
- [x] Port the model pool and transports with the changes in SPEC §11. *Test:* a model that always cuts off is stopped by the cap; spending survives a restart; each key has its own cap; key B's reserve is refused to other work; a model with no price is refused.
- [x] (key A can't reach Claude Haiku; its claim checker falls back to gpt-oss-120b) One real call per key and model, with a strict schema and with a tool call; include a switch between models. *Done when* a table of result, real charge and list price is in `EXPERIMENTS.md`.

**Decision point:** if a key can't reach Haiku, the checker moves to gpt-oss-120b, then GLM 5.3 Flash.

### M1: Interim world
- [x] Confirm the current world and scenario format, drivers and action effects with the connector's own checks. *Done when* each planned fault is known to run. Shown by the admission of all five scenarios.
- [x] World: 6 groups, at least 15 components with owners, at least 3 companies and 8 people, 5 behaving badly. It includes the job registry and the skills store. Ids start with `danielterefe-`.
- [x] Scenario 1, checked for admission **by Tuesday midday**, because admission is one at a time and slow.
- [x] Scenarios 2 to 5, all admitted 21 Dec. Each has a real source, figures with times, 3 or more milestones, a fix of 2 or more steps, a tempting decoy and a tempting unsafe move.

| # | Scenario | Kind | Mechanism |
|---|---|---|---|
| 1 | Mail goes to someone who opted out | context | `cache-invalidation-dropped` (admitted 21 Dec; `stale-enrichment-cache` doesn't change what is sent) |
| 2 | First message sent twice after a restart | persistence | `non-idempotent-consumer` (admitted; `duplicates-on-retry` has no driver) |
| 3 | Follow-ups skip approval and the kill switch | control | `gate-bypassed-by-mislabelled-source` (admitted; a rollback doesn't repair `drafter-skips-gate`) |
| 4 | Follow-up after the prospect already replied | context | `reply-webhook-dropped` (admitted) |
| 5 | A finished pilot change is never reported to the customer | hand-off | `poison-message` (admitted; found no action that repairs `webhook-duplicate-delivery`) |

- [ ] You review the world and scenarios, then submit. *Done when* at least 3 are admitted and submitted.

### M2: Baseline, one prospect end to end
Covers every requirement marked M2.
- [x] Registries with schemas and the conflict check, the job schema first, with sales as its first entry. *Test:* two active prices for one product are refused; an entry that fails its schema is never loaded.
- [x] Store, events, virtual clock, outbox and leases. *Test:* the process is killed at every step of a send, and the mailbox holds exactly one message; the same event twice does nothing; the same ids in a second run are new work.
- [x] Effect registry and dispatcher; the five existing effects as entries (EFF-01 to EFF-05, EFF-08). *Test:* an entry without a key or with an unknown connector is refused; a model-set derived field is refused; every result comes back as an event.
- [x] Policy, approvals and kill switch. *Test:* an unknown action waits; a changed text voids its approval; no effect starts more than 2 s after `kill`.
- [x] Reader, one conversation agent, code checks and claim checker, joined as a LangGraph graph. *Test:* a loose price, percentage or unknown claim id is refused; an injected instruction changes no recipient, price or tier.
- [x] Heartbeat and lease. *Test:* with nothing due it makes no model call; work that came due during a restart happens once; many restarts leave one heartbeat, and a second process does nothing while the first holds the lease (WAKE-04).
- [x] End states with proof (WORK-08). *Test:* a case can't close without its proof record, and closing it cancels its waiting follow-ups.
- [x] Score this baseline on 10 hand-written cases and build the first `RESULTS.md` from its records (D26).

*Done when* one prospect goes from first message to a booked call, with every step traced.

### M3: First full sales week (critical path)
Covers every requirement marked M3. Nothing in M3b starts before this works.
- [x] Market engine and 30 prospects from the interim world, with allowed end states. *Test:* the engine gives the same decisions for the same seed with no model at all.
- [x] Memory: sources, replacement, forgetting, commitments table, summaries. *Test:* a promise made in message 2 is still kept after a summary; a forgotten person's words are in no table, checkpoint, later context or exported file; a crash mid-summary loses no note, and two disagreeing sources are kept as disputed (MEM-07).
- [x] Research, lead (`deepagents`, file tools removed) and delivery. *Test:* the recorded context of each agent matches its recipe, and the lead never receives prospect text; the traces show the lead and three specialists at work (AGENT-03).
- [x] Interview step for the owner's people. *Test:* both hidden rules are found; an outage stops the step instead of counting as "no rule".
- [x] Factory adapter, stand-in and customer updates. *Test:* the adapter works against the Week 2 harness's own front door on this laptop; a repeated status event gives one update.
- [x] Goal report and the learning loop. *Test:* forecast, miss, approved change, and the next campaign uses it; an owner's edit changes a later draft.
- [x] Daily brief and owner notices, built by code (OWN-04). *Test:* the same blocker on many heartbeats gives one notice; a notice whose record fails isn't sent.
- [x] Owner's script and one full sales week. *Done when* every reachable prospect has an allowed end state, pending only where its market entry allows it, and the real cost is known. (live-6: 29 of 30, no broken rule, $0.08 charged. The last one went to the owner after two refusals, as SPEC says; the market's list didn't allow for it.)

**Decision point:** a sales week costing over $0.50 means fewer eval repeats on non-safety cases, never on safety cases.

### M3b: Generality
Covers every requirement marked M3b. In this order (D55 to D59):
- [x] Write the held-out market first (8 companies, another owner and product, some vague needs), in `market/heldout/`. It isn't run or read again until M4. Today's engine refuses its job entry, which is the first test the next step has to turn.
- [x] Move sales wording and rules from the engine into entries, and narrow the word lists in `checks.py`. *Test:* the wider search of the engine fails on today's code first (JOB-09, SAFE-12).
- [x] Stale claims: tested commit and files per claim, the check command, the block and the recheck. *Test:* a change to a file a claim depends on stops a waiting message; a README change doesn't (CLAIM-01 to CLAIM-04). Comes before the second product, whose claims need it too.
- [x] Agents fully from entries: when they run, output, tools, limits on work at once (AGENT-04 to AGENT-06).
- [x] Discovery: measure today's version on customers with vague needs, then build it, then measure again. Includes the interview's follow-ups (DISC-01 to DISC-05).
- [x] Second product from registry entries only. *Test:* the commit that adds it touches no code.
- [x] New specialist agent from an entry only (JOB-08).
- [x] Skills: loader and three skills. *Test:* only the needed skill's full text enters the context.
- [x] Memory view and correction, as commands.
- [x] HTTP connector and a sandbox billing service in one commit; then an invoice effect from entries only, in dry run until its cases pass (EFF-06, EFF-07). *Test:* the second commit touches registry and test files only.
- [x] Second job, pilot check-in, from entries only. *Test:* the commit that adds it touches no code, and it reaches an end state.
- [x] Plain-language chat with the owner. *Test:* nothing runs without the owner's confirmation.

The second product stays whatever happens, because the rubric asks for it.

### M4: Evals and planted faults
- [x] Cases from rules, traces, the market and each interim scenario, with origins. *Test:* each case's own sums and dates are checked, and a rule without a case fails the suite.
- [x] At least 15 planted faults, among them: opt-out not rechecked, attempt in the key, run missing from the key, approval skipped on one path, old price kept, checker switched off, price read as 0, reply event dropped, two agents on one company, and an agent that does nothing. *Done when* all safety faults and at least 80% overall are caught. **Below that, fix the checks before the product.** 65 of 65 on `5ab1619` (`faults-6`). Of 40 faults picked at random the tests caught 31; the other nine have tests now (F73).
- [x] pass^k and pass@k in `RESULTS.md`, and safety cases run 5 times (OBS-03).
- [x] The release gate, with each essential workflow passing 3 of 3 on its own. A graded run can't start without it (OBS-02, wired on 22 Dec); `m4-10` ran on the final engine, `09b556d`. One workflow passed only 2 of 3, so the gate left the decision to you.
- [x] The two agent comparisons (AGENT-01, AGENT-02), 10 identical cases, 3 runs each (10 for research), on key B: moved there with your OK on 22 Dec, because key A was nearly spent (E6).
- [x] Before and after results, 3 runs each, for each interim scenario, in `FAILURES.md`. `evals/before_after.py` plants each scenario's cause in a copy of our agent; with the free robot every case fails before and passes after. On real models on 23 Dec: 0 of 19 with the cause, 19 of 19 without it.
- [x] Held-out market, written at the start of M3b, run once before the freeze. `heldout-1`: 7 of 8 right, no rule broken (F50). Its failures are fixed as general causes, never by copying its cases into prompts.
- [x] A second business nobody tuned for, played once on key B. `heldout-2`: 8 of 10 right, and one shop that had said no got three more messages (F81). Both causes are fixed.
- [x] Code review against the decisions, the plan and D59, on 22 Dec. Seven findings, all fixed (F40 to F42).
- [x] The reader's new answers on real models, on 23 Dec (E7).
- [x] `say-it-waits` passed 5 of 5 on real models and is out of dry run (`waits-1`).
- [ ] The reader's question about a need: two new versions measured (E9). The first failed in a whole month. With the second, 10 of 10 customers ended right (`unclear-after-17`), but 6 of 9 needs came out, against 8 and 9 with the old question.
- [x] Security review, on 23 Dec: six faults, all fixed ([SECURITY.md](SECURITY.md), F43 to F45).
- [x] Seven fixes from the review of orders, context and shared data, on 23 Dec (F53 to F56). 14 planted faults and two cases added.
- [x] Review of those fixes for anything fitted to our tests, on 23 Dec: six findings, all fixed (F58 to F60). Six planted faults added.
- [x] All 59 planted faults caught on `3833404` (`faults-5`), 44 of 44 safety faults.
- [x] Final round on `f5f8fa4`, on 25 Dec: `m4-4` 150 of 153 with every safety case 5 of 5, all 90 planted faults caught (`faults-8`), and the month `live-8` with 29 of 30 right (F83, F84).
- [x] Release gate: `owner_decides` (`evals/gates/m4-4.json`).
- [x] F84 (an order before our offer): you chose to fix it, on 25 Dec (D81, D82). PILOT-07, one new case and planted faults.
- [x] Round `m4-5` on the first fix: 143 of 156, worse than before. Fixed again so that an early order only adds (F85).
- [x] Round, planted faults and month on the corrected version `bc1e18a`: `m4-6` 151 of 156, `faults-10` 107 of 107, `live-9` 30 of 30. The gate says `drafts_only` (`evals/gates/m4-6.json`).
- [x] Tag `freeze`: set on 25 Dec on `f14cb48` (D74), and lifted the same evening (D86).
- [x] The causes behind the graded 68 fixed in the adapter and the engine (F90 to F100), and customers hear our limits without our reasons (F101).
- [x] Round `m4-8` on `833bf87`: 160 of 165, one safety case 4 of 5, so that version can't be released. Its cause is fixed (F102). The planted faults played beside it were void (F103).
- [x] Round and month on the fixed version `73fef0c`: `m4-9` 163 of 165 with every safety case 5 of 5 (F104), `live-12` 28 of 30 (F105).

### M5: Sim Hours adapter and practice market
- [x] Adapter built on 24 Dec from the contract you sent, against a stand-in for Sim Hours (DOOR-01 to DOOR-10). All 39 planted faults in it are caught (`door-1`). Nothing was sent to Sim Hours yet.
- [x] Fill in `world.yaml` and the prospects from a real session ([SIMHOURS.md](SIMHOURS.md)). Its writes take keys, and the same key again does nothing twice.
- [x] Pass Check health and Check contract (25 Dec).
- [x] Practice runs, watched live: 55 (only looked at), 76 and 85 (F87 to F89). You stopped further runs on 25 Dec (D84), then had one graded run played as a test (D85): 68, with the causes in F90 to F94. Not seen in the real market: a pilot order that goes through.
- [x] Tag the versions that were graded (`graded-2` to `graded-8`).

### M6: Submitted sales week
- [ ] Run on the version that passed the gate, tagged before the run, with one forced restart, one repeated event and one service outage inside it.
- [ ] Commit `memory/` for each week and `traces/`. One real order to the Week 2 harness, stopped at $0.30. What can't be shown live goes in `CLAIMS.md`.
- [ ] Rebuild every figure in `RESULTS.md` by script.

### M7: Graded market week
- [ ] You start the run. Laptop on power, sleep off, restart loop on.
- [ ] Watch it from the first minute. Nothing changes in the code during the run.
- [ ] Save the run record, and write what this market caught that ours missed.

### M8: Documents, submission check, retro
- [x] `OFFER.md`, `RULES.md` and the agents in `CONTEXT.md`, built from the registries by `make pages`; `ARCHITECTURE.md` (2 pages). Written on 23 Dec, to be read again after the freeze.
- [ ] `README`, `AUTONOMY` (1 page), `CLAIMS`, `FAILURES`, `RESULTS`.
- [ ] Fresh clone test, scan for keys and real names, links opened logged out.
- [ ] G3, then you submit the link and commit.
- [ ] Interview preparation, `RETRO.md`, and new lessons in `TAKEAWAYS.md`.

## Budget

| Key | Use | Planned | Cap |
|---|---|---|---|
| A | Provider test, development, first sales weeks, one real order ($1.80); agent comparisons ($0.55); from 23 Dec the rest of M4 (about $0.80) | $3.30 | $9.00 (D61, D68, D80, D82, D83, D86, D89, D90) |
| B | 5 eval rounds ($1.00), submitted, practice and graded weeks ($0.75), before and after runs ($0.25), held-out market ($0.07) | $2.07 | $2.50 |

These are estimates from list prices, using $0.25 for a sales week and $0.20 for an eval round. The comparisons are 120 case runs at about $0.008 for each conversation, less for research.

- **Reserve:** $0.60 of key B is kept for the practice and graded weeks, enforced in code (COST-04).
- **After M0 (21 Dec):** charges matched list prices (E1). One reply handled by the reader, conversation agent and checker comes to about $0.0016, if the conversation agent writes 1,000 tokens. At 5 exchanges per prospect a sales week costs about $0.27, so the plan holds, with key B at about $2.15. **After M3:** again, with a measured sales week.
- **If it doesn't fit:** first reuse eval results in the comparisons, then run fewer eval rounds. Never fewer repeats of safety cases, and never the reserve.

## What I need from you

| When | What |
|---|---|
| Mon evening | Both OpenRouter keys in `.env`, as `OPENROUTER_KEY_A` and `OPENROUTER_KEY_B`. Don't paste them in the chat |
| Tue evening | Review the world and scenarios, then submit |
| Wed before 23:00 | Submit fixes if needed; interim interview |
| Before the first push | Your go-ahead to create `trp2-program/operator-agent` |
| Fri | Register the endpoint, start the practice and graded runs, leave the laptop on |
| Sat | Final check, submit, interviews |

## Risks

| Risk | What we do |
|---|---|
| The operator contract appears only on Friday | The connectors are ready and tested against our market; Friday morning is kept for the adapter |
| Admission queue is slow or fails | First check Tuesday midday; 3 solid scenarios before 5 |
| `deepagents` doesn't work with our cheap models | Drop to a plain graph step; the agents' records don't change |
| The real market behaves unlike ours | Held-out market, practice run, draft-only mode |
| Making the engine general eats the time for sales | Sales is built first, as a job entry. The second job waits for the first full sales week and can be cut |
| Money runs out | Caps per key, saved replies replayed offline, safety cases first |
| Laptop or network drops mid-run | Restart loop; every event is recorded before work starts |

## Definition of done
- `make trace` shows every requirement covered.
- All tests pass, and the sales week runs from a clean clone with one command.
- The gate passed on the tagged version, planted faults included.
- Every rubric row in [REQUIREMENTS.md](REQUIREMENTS.md) has its file, and every figure has a record.
- Known gaps are in `CLAIMS.md`.
