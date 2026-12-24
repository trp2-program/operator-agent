# Week 3: The Operator Agent — status

- **Type:** build
- **Deadlines (EAT):** Interim Wed 23 Dec 2026, 23:00 · Market week opens Fri 25 Dec, 09:00 · Finals Sat 26 Dec, 23:00
- **Phase:** 4. Implementation. M0, M2, M3 and M3b (generality) are built; M4 (evals and planted faults) is nearly done; the Sim Hours adapter of M5 is built, not connected
- **Gates:** G1 ☑ (21 Dec) G2 ☑ (21 Dec) G3 ☐
- **Skills available:** callable: requirements-check, grill-session, model-selection, claude-api, code-review, simplify, security-review, humanizer, docx, pdf, dataviz, interview-prep, mattpocock-skills (tdd, diagnosing-bugs, prototype, domain-modeling); manual-only: none needed
- **Outputs by phase:** see [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)

## Next actions
1. **Interim:** done. You submitted it again and it scored 80.8, after 68.8 the first time.
2. M4: the final round, the planted faults and the month are played on `f5f8fa4`, and the gate says `owner_decides` (F83, F84). A customer's order before our offer gets lost. **You decide:** fix it and play round, faults and month once more (about $0.45), or freeze this version with the gap named in `CLAIMS.md`. Then tag `freeze` (Sat 26 Dec, 08:00, D74).
3. The Sim Hours adapter is built from the operator contract and tested against a stand-in ([docs/SIMHOURS.md](docs/SIMHOURS.md)). Nothing was sent to Sim Hours. Next, only when you ask: start `make simhours-look` and press **Check health** and **Check contract**. You stopped the earlier recorder on 22 Dec.
4. Key A works for five of six models. Claude Haiku is refused with a terms-of-service error (E1, tried again on 23 Dec), so gpt-oss-120b checks claims on key A. Only OpenRouter support can say why.
5. Keep checking Sim Hours for a practice scenario that uses the operator contract. The names of a world's tools and event fields can only be read there; they go into `simhours/world.yaml`.
6. Before any push: decide whether the scenarios' `sealed.yaml` and `rubric.yaml` may be public.

## Log
- 21 Dec: brief captured, research written, requirements and study guide written. `TAKEAWAYS.md` checklist read.
- 21 Dec: research revised and framework tested offline; grilling finished (Q1 to Q25); lessons from weeks 0 to 2 applied (SPEC section 13); spec and plan written, waiting for G2.
- 21 Dec: instructors compared the harness to Claude Duet and ChatGPT Dots. Docs updated for a general engine with jobs, skills and one owner conversation (D36 to D40), and for spec-driven work with numbered requirements (D41). Nothing built.
- 21 Dec: outside review of the plan applied (D42 to D47): stricter gate per workflow, mandatory Factory contract check, agent comparisons and learning loop protected, brief mapped to requirement ids, M3 split in two. Nothing built.
- 21 Dec: G2 approved with the second review's changes (D48 to D52): required agents proven from traces, no open-ended pending, draft-only mode defined, comparisons moved to key A with a reserve on key B.
- 21 Dec: M0 setup built: scaffold, `make trace`, model pool with a cap per key and a reserve on key B. 29 tests pass, also from a clean clone. The provider test is written but not run: `.env` is missing.
- 21 Dec: provider test passed on key B for all six models (E1). Interim world drafted: 40 components, 11 people. Not validated by Sim Hours: this connection has no authoring access.
- 21 Dec: connector linked to the Week 3 interim. World 0.1.0 (42 components, 12 people) saved as a draft with all five world checks green. Scenario 1, `please-take-me-off` 0.1.1, admitted. It failed once first: a restart doesn't un-pause a paused sender; only undoing the pause does.
- 21 Dec: how to publish: `scripts/pack_interim.py` builds `state/interim.zip`; on the project page upload it, press Check, then Save drafts (Save stays off until Check has run), then run each scenario's check.
- 21 Dec: scenarios 2 to 5 written and admitted: `you-already-sent-this` 0.1.0, `i-pressed-stop` 0.1.8, `i-did-answer-you` 0.1.0, `where-is-my-change` 0.1.0. Five of three needed. Nothing submitted.
- 21 Dec: lessons from the admission check. Rolling the worker back doesn't end `drafter-skips-gate`. Messages a worker passes on seem to lose their `task` tag, so batches go straight into the outbox. A fix check with a time window needs damage throughout the run, or an agent that only reads and gives up gets credit.
- 21 Dec: effects become registry entries (D53): connectors in code, effects as entries run through events and a dispatcher. Spec, acceptance (EFF-01 to EFF-08) and plan updated. Nothing built.
- 22 Dec: persistence patterns added (D54): proof per end state, one heartbeat with a lease, notices sent once, crash-safe memory merges (WORK-08, WAKE-04, OWN-04, MEM-07). Nothing built.
- 22 Dec: M2 finished. Registries, store, effects, approvals, heartbeat, end states and the message graph are built. Baseline on ten cases, three runs each: 26 of 30, $0.0368 (E3, `RESULTS.md`). $0.08 of key A's $2.50 is spent.
- 22 Dec: Sim Hours lists the operator contract. Sim Hours calls us: it opens a session with a brief, a goal and tokens for the world's MCP doors, delivers virtual-time events that may repeat, asks for status, and can send stop. That fits our events, virtual clock and kill switch. Project page still green: 5 scenarios admitted, 0 submitted, 5 submissions left.
- 22 Dec: five ideas and the stale-claim check planned as D55 to D59: discovery, pass@k beside pass^k, claims tied to the tested commit, agents run from entries, and fixes that name a general cause.
- 22 Dec: M3 finished after three full months on real models: 26, 27 and 29 of 30, no real rule broken (live-5's one was the market's false alarm, F14). A month costs $0.07 to $0.08. Key A has spent $0.88 of $2.50. Reading the messages found faults the score didn't show (F10 to F19).
- 22 Dec: Sim Hours' contract pages read (SPEC section 7). The relay needs no public address. Week 2's graded runs were scored pass@k, the best of several; how Week 3 is scored isn't listed yet.
- 22 Dec: M3b started with the held-out market (`market/heldout/`), written before the engine changes.
- 22 Dec: sales wording and rules moved from the engine into the entries (JOB-09, SAFE-12), and the stale-claim check built (CLAIM-01 to CLAIM-04). It blocked all five of our claims (F20).
- 22 Dec: M3b built. From entries only, each in its own commit: a second product (`1fce746`), an invoice effect (`06a7e1e`) and a second job, the pilot check-in (`ccdd6b5`). Engine work: agents from entries, skills, discovery, follow-ups between jobs, an HTTP connector with dry runs, and `chat`.
- 22 Dec: the unclear market found faults the free robot couldn't (F26 to F28). The reader now gets two narrow calls per message.
- 22 Dec: held-out market: a search across the folder printed four of its customers' sentences by accident. They weren't used for any change. Searches now leave that folder out.
- 22 Dec, 18:06: paused at your request; resumed at 19:58.
- 22 Dec: you accepted the new wording of the five claims. They are kept as history (`kept_as`), so the agent may use them again.
- 22 Dec: eval round `m3b-3` was stopped and thrown out: our pool rested the main model for ten minutes after a passing refusal, so half of it measured an outage (F31, fixed).
- 22 Dec: `m3b-4` on key B, with Claude Haiku checking claims as planned: 90 of 93 runs, 22 of 25 cases every time, every safety case 5 of 5, $0.34. The invoice effect passed 3 of 3 and is out of dry run.
- 22 Dec: customers with unclear needs, version `056cd18`: 7 and 5 of 9 needs came out (1 and 2 before the discovery work), no rule broken. Prospects right stayed at 6 of 10, for two shared causes: F33 (fixed, not yet measured on a whole run) and F35 (open). `unclear-after-8` met the outage of F31 on its second day.
- 22 Dec: M4 started. 27 planted faults, 26 caught, all 20 safety faults since the F34 fix. The release gate (`evals/gate.py`) decides from the records. Nothing calls it before a run yet (OBS-02), and no version has been put through it.
- 22 Dec: spent so far: key A $2.26 and key B $0.34 of $2.50 each. $0.60 of key B is reserved.
- 22 Dec: F35 fixed. After a call was passed over, the customer can also order the pilot right away. Two runs with unclear customers are measuring it on key A.
- 22 Dec: both agent comparisons ran on key B with your OK (E6). Decisions: one conversation agent, and research one company per context. They also showed two faults, now fixed (F36, F37).
- 22 Dec: spent so far: key A about $2.39 and key B $0.55 of $2.50 each. $0.60 of key B is reserved.
- 22 Dec: customers with unclear needs, version `6511005`: 7 and 9 of 10 right (6 and 6 before), no rule broken, two pilots ordered and delivered. All four misses had one cause, F38, fixed since and not yet measured on a whole run. Key A has spent $2.48 of $2.50, so further paid runs need key B.
- 22 Dec: every rule now has a case, and each interim scenario's cause can be planted in our own agent. With the free robot all five cases fail with the cause and pass without it. Three runs each on real models are still to do.
- 22 Dec: a graded run now refuses to start unless this exact version passed the gate (OBS-02). No version has been through the gate yet. 28 planted faults; the full set runs again on the final version.
- 22 Dec: customers with unclear needs, version `30309e0` on key B: 8 of 10 right in both runs, one pilot each, no rule broken. All four misses are explained and fixed (F39), and not yet measured on real models. The two runs cost $0.16. Key B has spent $0.72 of $2.50, with $0.60 reserved.
- 22 Dec: code reviewed against the decisions, the plan and the general-not-fitted rule. All seven findings are fixed with free tests only (F40 to F42, D60). Both free markets stay at 30 of 30 and 10 of 10. Not yet measured on real models; paid runs are on hold at your request.
- 23 Dec: interim assessed against its rubric, then three scenarios improved, checked and admitted again: `you-already-sent-this` 0.1.1 (the repeat now goes out under a new key; the laptop restarts and the lead's second planning run are the decoys), `i-did-answer-you` 0.1.1 (shows what the agent was given), `i-pressed-stop` 0.1.9 (the claim check was skipped too). World unchanged, five of five admitted, nothing submitted. Left as they are: volumes are higher than a 30-prospect business would have.
- 23 Dec: you asked to carry on with M4 on key A and to raise its limit by $1.50. Our own cap for it is $4.00 now. OpenRouter already showed $13 a week for the key.
- 23 Dec: the reader hears "please wait" as a no (E7). `say-it-waits` is out of dry run (5 of 5). The interim scenarios on real models: 0 of 19 with the cause planted, 19 of 19 without it.
- 23 Dec: security review done. Six faults, all fixed ([docs/SECURITY.md](docs/SECURITY.md), F43 to F45).
- 23 Dec: the owner's chat measured on a real model, 50 of 54 right (E8).
- 23 Dec: product entries say what a product doesn't do, and a true no isn't thrown away any more (F46). `OFFER.md`, `RULES.md`, `CONTEXT.md` and `ARCHITECTURE.md` written; the first three take their tables from the registries.
- 23 Dec: the first interim submission scored 68.8 (realism 5 of 5, sealed half 3.8, interview 1). The three scenarios marked too linear now have a second, harmless release to rule out: `please-take-me-off` 0.1.2, `you-already-sent-this` 0.1.6, `where-is-my-change` 0.1.1. All admitted. `you-already-sent-this` failed admission four times first: its fix check looked back 45 minutes, so an agent that read everything and did nothing ended after the repeats had left the window. It looks back 60 minutes now.
- 23 Dec: two more months with unclear customers, `unclear-after-14` and `-15`: 9 and 8 of 10 right, no rule broken. All three misses are explained and fixed (F47 to F49): nobody is chased while their answer is on its way, a rewrite keeps the first reading, code refuses a time the writer made up, and the reader tells a clear need from a vague one better (E9).
- 23 Dec: this work is on the branch `m4-reader`, in a worktree at `state/before`. It isn't on `main` yet.
- 23 Dec: the held-out business was played once: 7 of 8 right, no rule broken (F50). Two of its findings are known limits and stay as they are.
- 23 Dec: the first new question to the reader failed in a whole month: 4 of 9 needs came out, 8 and 9 before. It was replaced the same day (E9). With the replacement (`unclear-after-17`), all 10 customers ended right and 6 of 9 needs came out.
- 23 Dec: all 38 planted faults caught on version `30a1e79` (`faults-3`), 28 of 28 safety faults.
- 23 Dec: reviewed order safety, context and shared data. Five gaps found, the main one: a price that changes after our offer also changes the order and the invoice. You approved the fixes the same day.
- 23 Dec: the seven fixes are built (F53 to F56, D62 to D64): the agreed price, a guard in code for orders, confirmations, counted questions, corrected facts, cut messages and side remarks. Seven requirements were added, 14 planted faults (53 now) and two cases on real models (39 now).
- 23 Dec: the reader notices 8 of 32 quiet instructions with its new wording, 2 before (E10). The order guard doesn't depend on it.
- 23 Dec: two of 18 played orders stopped because a clear need was called vague and the scripted customer didn't answer our question. Scripted customers now answer when asked (E9).
- 23 Dec: the free month was at 29 of 30 since the morning, because a simulated customer answered our waiting notice instead of our reply. Fixed in the market (F57). The full check now plays the free month too.
- 23 Dec, evening: you asked whether the seven fixes were fitted to our tests. Partly: six findings, all fixed (F58 to F60, D65, D66). The reader's new wording was fitted and is out again, so "8 of 32" no longer holds. 59 planted faults now.
- 23 Dec: the release gate now also limits how often clear answers may be asked for again (one in four).
- 23 Dec, night: all 59 planted faults caught (`faults-5`). The first final round on key B passed 146 of 153. Two misses were in a safety case: nothing was ordered, but the run never came to the order it has to stop. None of the seven broke a rule, but one reply said something untrue (F63).
- 23 Dec, night: the causes of all seven are found (F61 to F63, E11, D67). What a customer answers to our own question now counts by what it holds and not by the reader's verdict.
- 24 Dec: you raised our cap for key A by $1.00, to $5.00 (D68). OpenRouter's own limit for it is $13 a week, so nothing had to change there. The app restarted during the planted faults; they start again on the new version.
- 24 Dec: on version `5ab1619`: round `m4-2` 151 of 153 with every safety case 5 of 5, all 65 planted faults caught (`faults-6`), and a full month with 30 of 30 right (`live-7`, $0.12). Key A has spent $4.44 of $5.00.
- 24 Dec: at your request, checked what happens when the agent crashes or a service fails. A crash at 264 points of a sale changed nothing a customer sees, but outages could lose a customer, and the earlier code review had found more. You asked for all of it to be fixed: F64 to F73, D69 to D72, seven new requirements. No paid model call.
- 24 Dec: played again on the final code, all with the free robot. A month whose real process was killed 52 times: 30 of 30 right, and the same 106 mails as a calm month. A sale crashed at 121 points and in four runs with up to 28 crashes: 125 of 125 end like the undisturbed one. Two months with random outages: 30 of 30 each.
- 24 Dec: records of months played before today can't be continued with this version (D70). They stay readable with the version that made them.
- 24 Dec: you sent the operator contract. The adapter for it is built as its own package, `simhours/`, outside the engine (D73, DOOR-01 to DOOR-10). It replaces the recorder, whose made-up answers didn't match the contract (F74). Not connected to Sim Hours yet. No paid call was made.
- 24 Dec: you moved the freeze by one day, to Sat 26 Dec, 08:00 (D74). The market week still opens Fri 25 Dec, 09:00.
- 24 Dec: a change the lead proposes reaches only the words of a message, and the approval didn't say so. Now code says it every time, with the job's limits (F76, D75). Free tests only; the last round covers it on real models.
- 24 Dec: the crash review in the forked session found that one company without a usable research answer stopped a whole month. Fixed in general, and the same pattern was in the interview, where it let an order go out without the unwritten rules (F77 to F80, D76, D77). Months with something broken for good end 30 of 30. Free tests only.
- 24 Dec: at your word, `m4-reader` is merged into `main`, and ten outdated uncommitted files in the main folder were discarded. Work goes on in the main folder.
- 24 Dec: you told me the second interim submission scored 80.8 (68.8 before).
- 24 Dec: a second business the agent was not built on was played once on key B: 8 of 10 right, $0.06. A shop that had said no got three more messages, because our own question hid the no. That and five other findings are fixed as general causes, one stays a known limit (F81, E12, D78). Key B has spent $1.54 of $2.50, with $0.60 reserved.
- 24 Dec: last paid round `m4-3` on key A, version `b8814c4`: 147 of 153, $0.37, no rule broken, one safety case 4 of 5. Three engine faults and a smaller one are fixed with tests on other cases, three misses are the models varying and stay as they are (F82, D79). The month wasn't played, because the fixes would have made it count for nothing. Key A has spent $4.81 of $5.00.
- 25 Dec, night: you raised our cap for key A to $5.50 (D80). On version `f5f8fa4`: all 90 planted faults caught (`faults-8`), round `m4-4` 150 of 153 with every safety case 5 of 5, and a full month with 29 of 30 right (`live-8`). The month lost a customer's clear order, because it came before our offer (F84). The gate says `owner_decides`. Key A has spent $5.27 of $5.50, key B $1.54 of $2.50 with $0.60 reserved.
