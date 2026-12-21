# Spec: the operator agent

Filled in during grilling (phase 2). Background: [RESEARCH.md](RESEARCH.md).

## Decisions log
| # | Question | Answer | Reason |
|---|---|---|---|
| D1 | Framework | LangGraph + deepagents to test (offline test done 21 Dec) | Python, matches "deep agent", reuses Week 2 code |
| D2 | Priorities | Interim first, then safety, then a working market-week run, then docs; freeze code Fri 25 Dec 08:00 EAT | Grilling Q1 |
| D3 | Goal | 5 qualified calls in 4 simulated weeks from 30 prospects; pilots are a second figure | Q2 |
| D4 | Harness offer | $150 per accepted change; paid pilot of 2 changes for $250; one pilot at a time; owner reviews each release; no payment for a rejected change; no discount without approval | Q3 |
| D5 | Second product | Backlog readiness review, fixed $50 | Q4 |
| D6 | Agents | Lead, research, conversation, pilot delivery, plus a tool-less reader (topology revised in Q18) | Q5 |
| D7 | Autonomy | Alone: replies from approved claims, follow-ups on approved templates, booking calls (owner told). Waits: first message to a new segment, prices, unsure checks. Never: contact after opt-out, unbacked claim | Q6 |
| D8 | Spending | $5 total on OpenRouter: key A $2.50 for development; key B $2.50 for interim testing, evals, sales week and market week. Hard caps in code, every call logged with its key, one real test call per key on day one | Q7, Q10 |
| D9 | Repository | New public `trp2-program/operator-agent`; Week 2 linked at a fixed commit; not created until you say so | Q8 |
| D10 | Hosting | Your laptop, sleep off, auto-restart | Q9 |
| D11 | Rules | The 11 owner rules of Q13 | Q13 |
| D12 | Owner script | Approves most, edits one, rejects one, answers one late, raises $150 to $175 in week 3, changes one rule, uses the kill switch once | Q14 |
| D13 | Learning | Weekly forecast scoring; one proposed change per miss; owner edits become stored writing preferences; no self-rewriting agents | Q15 |
| D14 | Interim | Claude drafts world and 5 scenarios via the connector; you review; first submission Tue night | Q16 |
| D15 | Spike | 3 hours; switch to our own loop if context capture or single send fails | Q17 |
| D16 | Real hand-off | Fake delivery service with `submit_order`/`order_status` in our sales week, plus one real call to the Week 2 harness if under $0.20 and stable; otherwise disclosed in `CLAIMS.md` | Q11 |
| D17 | Disclosure | Every message says an AI assistant wrote it on the owner's behalf, with a one-line opt-out (owner's name: pending Q23) | Q12 |
| D18 | Agent shape (revises D6) | One conversation agent per prospect; lead plans in batches and approves nothing; research fans out by company; delivery separate; tool-less reader. A split variant is measured on the evals | Q18, RESEARCH §2 |
| D19 | Framework shape (settles D1) | LangGraph graph per event; `deepagents` only for the lead's plan and research, file tools removed; own code for outbox, policy, registries, clock | Q19, RESEARCH §3 |
| D20 | Simulated market | Code decides each prospect's behaviour and allowed end states; Qwen4 only writes the words | Q20 |
| D21 | Unwritten rules | Interview the owner's people at the start of each run, one topic per question; our sales week has 2 rules found only by asking | Q21 |
