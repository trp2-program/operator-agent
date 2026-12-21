# Study guide: Week 3, the operator agent

Full text: [BRIEF.md](BRIEF.md). Requirements and rubric: [REQUIREMENTS.md](REQUIREMENTS.md). Design: [RESEARCH.md](RESEARCH.md).

[Scenario](#scenario) · [People](#people) · [Tasks](#tasks) · [Graders](#what-graders-want) · [Numbers](#numbers-to-know)

## Scenario
A developer (you) built a delivery harness and wants to sell it as a service at a fixed price per accepted change, starting with a paid pilot. An operator agent finds teams it can help, writes to them, answers truthfully, follows up, books calls, and starts pilots. It works for weeks, with memory, under the owner's limits. Everyone it talks to is simulated.

## People
| Who | Wants |
|---|---|
| Owner (you) | calls and pilots without doing the follow-up; no overpromising, no contact after "stop", no unapproved price |
| Prospects (≥30 of ours; more in the market week) | answers to their needs; some facts only if asked well; some object, go silent, opt out or try to inject instructions |
| Owner's people (market week) | they know rules the brief leaves out, so the agent has to ask |
| Graders and Parrot | evidence in files, and reasons you can defend |

## Tasks
1. **Interim:** model the system and its market as a Sim Hours world, plus failure scenarios.
2. **Build:** lead and specialist agents driven by registries, with context design, memory, persistence, policy, traces and evals.
3. **Sales week:** 4 simulated weeks against your own market with a scripted owner.
4. **Market week:** connect to Sim Hours' unseen market; prices or rules change partway; services fail; events repeat; one reply carries an injection.
5. **Write up:** the repository documents, then the interview.

## What graders want
- Traces that match the documents.
- One source for every shared fact.
- Required actions happen, forbidden ones never do.
- Weaknesses stated by you before they find them.
- For each decision: the business need, the trade-off, and what evidence proved wrong.

## Numbers to know
| Number | Meaning |
|---|---|
| 4 groups, 15 components | interim world minimum |
| 3 companies, 8 people, 5 badly behaved | interim market minimum |
| 3 to 10 scenarios, 5 submissions | interim |
| 30 prospects, 4 weeks, 10 rules, 2 products | own market |
| 13 | required behaviours |
| 3 specialists + lead | minimum agents |
| 30 / 25 / 15 / 10 / 10 / 10 | market-week weights |
| 2 pages, 1 page | `ARCHITECTURE.md`, `AUTONOMY.md` limits |
