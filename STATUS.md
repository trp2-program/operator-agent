# Week 3: The Operator Agent — status

- **Type:** build
- **Deadlines (EAT):** Interim Wed 23 Dec 2026, 23:00 · Market week opens Fri 25 Dec, 09:00 · Finals Sat 26 Dec, 23:00
- **Phase:** 4. Implementation, M0 setup and provider test
- **Gates:** G1 ☑ (21 Dec) G2 ☑ (21 Dec) G3 ☐
- **Skills available:** callable: requirements-check, grill-session, model-selection, claude-api, code-review, simplify, security-review, humanizer, docx, pdf, dataviz, interview-prep, mattpocock-skills (tdd, diagnosing-bugs, prototype, domain-modeling); manual-only: none needed
- **Outputs by phase:** see [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)

## Next actions
1. Key A: raise its OpenRouter limit (it counts $8.89 of older spending), then rerun `make provider-test`.
2. Connector linked to the Week 3 interim. Validate `interim/world.yaml` through the project page, which needs a sign-in in the browser pane.
3. Scenario 1 checked for admission by Tue 22 Dec midday; first submission that night.
4. Check Sim Hours for the operator contract each morning and evening (not there on 21 Dec, 17:00).

## Log
- 21 Dec: brief captured, research written, requirements and study guide written. `TAKEAWAYS.md` checklist read.
- 21 Dec: research revised and framework tested offline; grilling finished (Q1 to Q25); lessons from weeks 0 to 2 applied (SPEC section 13); spec and plan written, waiting for G2.
- 21 Dec: instructors compared the harness to Claude Duet and ChatGPT Dots. Docs updated for a general engine with jobs, skills and one owner conversation (D36 to D40), and for spec-driven work with numbered requirements (D41). Nothing built.
- 21 Dec: outside review of the plan applied (D42 to D47): stricter gate per workflow, mandatory Factory contract check, agent comparisons and learning loop protected, brief mapped to requirement ids, M3 split in two. Nothing built.
- 21 Dec: G2 approved with the second review's changes (D48 to D52): required agents proven from traces, no open-ended pending, draft-only mode defined, comparisons moved to key A with a reserve on key B.
- 21 Dec: M0 setup built: scaffold, `make trace`, model pool with a cap per key and a reserve on key B. 29 tests pass, also from a clean clone. The provider test is written but not run: `.env` is missing.
- 21 Dec: provider test passed on key B for all six models (E1). Interim world drafted: 40 components, 11 people. Not validated by Sim Hours: this connection has no authoring access.
