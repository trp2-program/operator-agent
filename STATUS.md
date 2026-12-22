# Week 3: The Operator Agent — status

- **Type:** build
- **Deadlines (EAT):** Interim Wed 23 Dec 2026, 23:00 · Market week opens Fri 25 Dec, 09:00 · Finals Sat 26 Dec, 23:00
- **Phase:** 4. Implementation. M0, M2 and M3 finished; M1 (interim world) waits for your review and submission; M3b (generality) is under way
- **Gates:** G1 ☑ (21 Dec) G2 ☑ (21 Dec) G3 ☐
- **Skills available:** callable: requirements-check, grill-session, model-selection, claude-api, code-review, simplify, security-review, humanizer, docx, pdf, dataviz, interview-prep, mattpocock-skills (tdd, diagnosing-bugs, prototype, domain-modeling); manual-only: none needed
- **Outputs by phase:** see [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)

## Next actions
1. **You:** review the world and scenarios on Sim Hours, then submit the interim before Wed 23 Dec, 23:00. Five scenarios are admitted, none submitted, five submissions left.
2. M3b in PLAN's order: agents from entries, discovery, then the second product. Sales logic is out of the engine and stale claims are blocked.
   **You:** accept the new wording of the five claims. Until then the agent makes none of them (F20).
3. The operator tools' input shapes aren't published. An endpoint is registered (relay, key in `.env` as `SIMHOURS_RELAY_KEY`). `uv run --env-file .env python -m scripts.record_contract` records the inputs while **Check contract** runs. You stopped this on 22 Dec, so it only runs when you ask.
4. Key A works for five of six models. Claude Haiku is refused with a terms-of-service error (E1), so gpt-oss-120b checks claims on key A. Only OpenRouter support can say why.
5. Keep checking Sim Hours for a practice scenario that uses the operator contract.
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
