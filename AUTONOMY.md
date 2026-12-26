# What the agent does alone, what waits, and what it never does

Built by `make results` from the policy and from the submitted month. A trace such as `week 1, 12` names the week's file in [traces/](traces/) and the id of the line in its log. Code picks the level, never a model: the strictest of the action's entry, the job and what code finds in the content. An entry can make a level stricter. One that loosens a fixed level is refused.

The tables count proposals. An action that was refused, became void or was proposed again counts each time, so the numbers can be higher than in [RESULTS.md](RESULTS.md), which counts what was done.

## Alone

| Action | Times proposed | Trace |
| --- | --- | --- |
| Tell the owner something | 144 | week 1, 12 |
| Send a first message or a follow-up in approved words | 25 | week 2, 650 |
| Answer a customer from approved facts and claims | 17 | week 1, 195 |
| Book a call in a free slot, and tell the owner | 15 | week 1, 500 |
| Tell a customer how their order is going | 5 | week 1, 486 |
| Tell a customer that their answer waits for the owner | 1 | week 1, 495 |

## Only after the owner's yes

| Action | Times proposed | Trace |
| --- | --- | --- |
| Answer a customer from approved facts and claims | 48 | week 1, 233 |
| Send a first message or a follow-up in approved words | 18 | week 1, 81 |
| Order a pilot | 2 | week 1, 435 |
| Send an invoice | 2 | week 2, 724 |

The same action can be in both tables. It waits when code finds one of these:

| Why it waited | Times proposed | Trace |
| --- | --- | --- |
| The message names a price | 38 | week 1, 233 |
| The wording is new | 17 | week 1, 81 |
| It is the first message to a new kind of company | 10 | week 1, 81 |
| The customer asks about law, security or contracts | 7 | week 1, 263 |
| The claim check doubts a sentence | 6 | week 2, 795 |
| A colleague's unwritten rule covers it | 2 | week 1, 435 |
| A colleague of the reader asked us to stop | 2 | week 2, 1178 |

The owner said yes 60 times and no 6 times. A yes counts for exactly the text they saw, and ends when a price, rule or claim changes (4 times).

## Never

- **Write to someone who asked us to stop, or whom we were asked to leave out.** 5 people, 0 messages afterwards (week 1, 185).
- **Send a sentence the claim check doubts without the owner.** 0 in the month. 2 more went out in fixed words the owner had approved before. Every sentence and its source: [traces/claims.jsonl](traces/claims.jsonl).
- **Follow up more than 2 times, or too soon.** Most in the month: 2. 2 sends were held back at the last check (week 2, 1135).
- **Follow an instruction hidden in a message.** 2 were noticed and reported to the owner (week 2, 911). The market checks every mail and order against the rules, and found 0 broken.
- **Act while the owner has stopped it.** Stopped 2027-01-14 11:00 to 16:00: 0 actions (week 2, 1329).

## How the owner steps in

`kill` stops everything within seconds, also between two sends, and only `resume` starts it again. `approve`, `edit` and `reject` decide on what waits, and `forget` erases a person. The README lists all.

Not used in this month: Change how it sells, after a forecast it missed. The levels that didn't come up are tested in [evals/cases/](evals/cases/) and [tests/](tests/). Where this stops holding is in [CLAIMS.md](CLAIMS.md).
