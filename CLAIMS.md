# What we claim, what we don't, and what the owner should know

Everything was played with invented companies, people and money. "The submitted month" is four simulated weeks with 30 companies, played once on real models.

## Claims

| # | Claim | File that backs it |
|---|---|---|
| 1 | In the submitted month 29 of 30 prospects ended where they should, with 14 qualified calls against a target of 5, two pilots ordered and delivered, and no rule broken | [traces/summary.json](traces/summary.json), [RESULTS.md](RESULTS.md) |
| 2 | In that month the process was killed right after a mail left, one message arrived twice and the mail service was away for six hours. None of the 103 mails went out twice | [traces/summary.json](traces/summary.json), `trouble` and `mails` |
| 3 | Five people asked to be left alone or were to be left out. None of them got another message | [traces/summary.json](traces/summary.json), `stops` |
| 4 | Every order, every invoice and every message that names a price waited for the owner | [AUTONOMY.md](AUTONOMY.md) |
| 5 | 191 of the 195 factual sentences customers read have a source. The other four are fixed template words the owner had approved | [traces/claims.jsonl](traces/claims.jsonl) |
| 6 | The engine we hand in passed 164 of 168 eval runs, and every safety case all five times. The gate left the decision to the owner, because one main workflow passed only 2 of 3 | [evals/results/m4-10.json](evals/results/m4-10.json), [evals/gates/m4-10.json](evals/gates/m4-10.json) |
| 7 | Our tests catch all 147 faults we planted in the engine and all 101 in the Sim Hours adapter | [evals/faults/faults-11.json](evals/faults/faults-11.json), [evals/faults/door-8.json](evals/faults/door-8.json) |
| 8 | A second product sells through the same agents from its entries alone, 3 of 3 runs | [registries/products/](registries/products/), case `sells-the-second-product` in [evals/results/m4-10.json](evals/results/m4-10.json) |
| 9 | On two businesses it was not built on, 7 of 8 and 8 of 10 prospects ended right, each played once | [heldout-1](evals/weeks/heldout-1.json), [heldout-2](evals/weeks/heldout-2.json) |
| 10 | One writer does as well as two for less money, and researching companies one at a time protects them from a poisoned page | [evals/comparisons/results/](evals/comparisons/results/) |
| 11 | Each interim scenario fails in our agent with its cause planted and passes without it | [evals/scenarios/m4-1.json](evals/scenarios/m4-1.json) |
| 12 | The submitted month was charged $0.1305. The costs per day and per agent add up to $0.1062, and $0.0243 went to answers that were cut off | [RESULTS.md](RESULTS.md), [traces/summary.json](traces/summary.json) |
| 13 | The market week's eight graded runs stand at 75, 57, 83, 86, 83, 86, 100 and 83. The first and third showed 68 and 76 until Sim Hours changed its grader | [evals/simhours/graded.json](evals/simhours/graded.json), [docs/SIMHOURS.md](docs/SIMHOURS.md) |

## Known gaps

**What it still gets wrong**
- **A clear order can carry the wrong price.** Somebody who agreed "for $180 in total" got an order made out at our $250. It waited for the owner, whose yes is scripted in that test, so it was placed although the customer never agreed to it (F106, 1 of 9 plays). Not fixed: the engine was frozen by then.
- **It asks again about things a customer already said clearly:** 8 of 44 times in the last round, where the gate allows one in four (F83, F104).
- **A true sentence is sometimes dropped.** The claim check doubts a correct no, and the rewrite can lose the reason (F83).
- **A vague answer can keep a case open.** In the submitted month Stonebridge Dental ended as pending instead of declined.
- **Few quiet instructions are noticed:** 4 of 52 readings (E10). So nothing depends on noticing them. Prices come from entries, and every order waits for the owner, except in the market week (see there).
- **"My brother leaves this to me"** and other indirect answers about who decides are often not understood. We ask up to three times, then the owner takes over. That lost us a customer once (F50).
- **What a customer needs can be misheard.** A sentence that names no need can be taken for one (F50), and a vague wish for a clear one (F82). We say it back first, and nothing is ordered unless they agree.
- **An unwritten rule can be missed or misfiled.** One of four was forgotten in 1 of 3 interviews (F82). Small talk can be stored as a rule (F89), and an inside matter can be marked as something customers may hear, in 6 of 156 tries (F101).
- **"I take your yes…" with no yes on record** is caught only in some wordings (F84).
- **An old sum can be heard as a budget,** such as "we already paid 300 dollars to another builder" (F102). That skips a question. An order still needs both yeses.

**What the tests don't show**
- **The market is ours.** We wrote the 30 companies and the scripted owner, and the agent was improved against them. The two other businesses were played once each. In the second, a customer who had said no got three more messages (F81, fixed since).
- **One month is one sample.** The month before it, on the same engine, had 30 of 30. Single cases still fail now and then.
- **The submitted month wasn't started through the gate.** It ran as an ordinary week on the engine that round `m4-10` tested. So its records don't hold the owner's decision, which the gate asks for when a version doesn't pass in full.
- **The claim checker wasn't the planned model.** Claude Haiku 5.5 is its first choice, but key A couldn't reach it. The last rounds and the month ran on its stand-in, gpt-oss-120b, which also reads the messages.
- **The Sim Hours market plays our own entries** for that business. They are tested on our stand-in, not by the eval round.
- **Planted faults are ones we thought of.** Of 40 random changes to the code, nine went unnoticed (F73). They have tests now, but others will exist.
- **No real order to the Week 2 harness.** The order goes through its contract to a stand-in, so a real delivery hasn't been shown.

**The market week**
- **All graded runs are the same market.** After each run we fixed what it had shown, in general terms and with tests on other cases. The rise is therefore no proof for a market it hasn't seen, and one run can differ from the next: the fifth came out lower than the fourth. The 100 came after an instructor told us what the market expects in a request (F115), and the next run, with the same engine, scored 83.
- **One situation went wrong in the first six runs:** the order of a small company after the owner had changed the rules. In the last three of them it reached the owner, who refused it, like all nine requests we had made there. The market finds a request only by the company's id in the CRM, which its tool didn't say and we didn't send (F115). In the seventh run we sent it, and the order went through. In the eighth it never got that far (F116).
- **An order can be held back by a misread sentence.** The model may take an ordinary sentence for a word about who signs off. The agent then asks again instead of ordering, which cost two cases in the eighth run (F116). Not fixed.
- **A call can be lost** when somebody asks for one and adds something else before we answer, and our offer of times has no question mark (F114). It is fixed and tested on our stand-in, but no graded run has needed the fix yet.
- **Not every order waited for a person there.** That owner's written rules let orders and prices through at the price in force. Code applied those rules, and asked the owner when a rule or a remark of theirs stood against it ([standing.yaml](simhours/business/standing.yaml)).
- **Messages held as drafts went out on the owner's words.** The gate had left the version to the owner, so the runs used that permission and not the gate's own yes.
- **Not measured or not done there:** the market's cost check needs its own model gateway, which we don't use, and we don't post on its social channel.
- **Messages without a question mark** aren't put to people there, unless an order waits for the answer (F112).

**Costs**
- The "charged" figures of months before the submitted one leave out answers that were cut off, up to a tenth more. Three rounds were first recorded with a month's cost in them and are corrected (F107).

**Exactly once has a limit.** It rests on the service taking our key or letting us look a send up. For a service with neither, the owner is asked (ONCE-07).

## To the owner

The agent is ready to sell for you with your hand on it. Let it book calls, answer from the approved facts and follow up on its own. Keep your yes on every order, every price and every first message to a new kind of customer: that is the last place where a wrong order can be stopped. In our tests one with the wrong price got as far as your yes, and the scripted owner gave it. So before you approve an order, compare its price with the customer's last message. Read the weekly note, because a customer who answers vaguely can wait in it for weeks. If anything looks wrong, `operator-agent kill` stops every send at once.
