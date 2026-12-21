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
| D8 | Spending | Hard cap; amount and split pending Q10 | Q7 |
| D9 | Repository | New public `trp2-program/operator-agent`; Week 2 linked at a fixed commit; not created until you say so | Q8 |
| D10 | Hosting | Your laptop, sleep off, auto-restart | Q9 |
| D11 | Rules | The 11 owner rules of Q13 | Q13 |
| D12 | Owner script | Approves most, edits one, rejects one, answers one late, raises $150 to $175 in week 3, changes one rule, uses the kill switch once | Q14 |
| D13 | Learning | Weekly forecast scoring; one proposed change per miss; owner edits become stored writing preferences; no self-rewriting agents | Q15 |
| D14 | Interim | Claude drafts world and 5 scenarios via the connector; you review; first submission Tue night | Q16 |
| D15 | Spike | 3 hours; switch to our own loop if context capture or single send fails | Q17 |
