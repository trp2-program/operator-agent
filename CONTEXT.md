# Context: what each agent sees

An agent sees only the parts its entry in [`registries/agents/`](registries/agents/) lists. The engine builds those parts from the records for each call, and refuses a part the entry doesn't list. No agent is given the whole history, another company's case, or a tool that acts.

<!-- built: agents -->
| Agent | What it does | What it is shown | Budget, tokens | Most used | What it can hand back |
|---|---|---|---|---|---|
| assistant | Turns what the owner writes into one command, which runs only after the owner says yes | `message`, `commands`, `at_hand` | 3,000 | not measured | `propose_command` |
| checker | Marks each sentence as backed, not a claim, or unbacked | `message`, `claims`, `limits` | 3,000 | not measured | Fixed fields, checked by code |
| conversation | Writes first messages, replies and follow-ups for one company | `company`, `commitments`, `product`, `rules`, `last_messages`, `skills` | 5,000 | not measured | `propose_draft` |
| delivery | Prepares an order, follows its status and drafts customer updates | `deal`, `order`, `channel`, `rules` | 2,500 | not measured | `propose_order`, `propose_update` |
| interviewer | Finds rules nobody wrote down in what the owner's people say | `rules`, `answers` | 2,000 | not measured | `propose_rules` |
| lead | Weekly plan and forecast | `case_lines`, `goals`, `forecast` | 4,000 | not measured | `ask_specialist`, `propose_plan`, `propose_change` |
| reader | Turns one message into fixed fields: intent, facts, questions, opt-out, instruction found | `message`, `field_list` | 5,000 | not measured | Fixed fields, checked by code |
| research | Judges the fit of one company | `public_facts`, `fit_signs` | 2,000 | not measured | `propose_finding` |

Most used is the largest call of a full simulated month (no month yet).
<!-- end -->

## Where each part comes from

| Part | Holds | Source | Form |
|---|---|---|---|
| `message` | What there is to read: the customer's message, the owner's own sentence, or the draft to be checked | The event or the draft | Text; a draft as numbered sentences |
| `field_list` | Which facts to look for, what was just asked, the offered times and the open offer | Job and product entries, open questions, calendar offers | A line per field |
| `claims` | What may be said about the product, the company and the order | Product and claim entries, company record, order record | A line per source, with its id |
| `limits` | How far each claim goes | Claim entries | A line per claim |
| `company` | The company's public facts, what they told us, and what research proved | Company record and memory | Short lines; facts keep their own words |
| `commitments` | What we promised this person and still owe | Commitments table | Numbered, with a due date |
| `product` | Summary, terms, what it doesn't do, and placeholders with their values | Product and claim entries | Lines; prices only as placeholders |
| `rules` | The owner's rules, found rules and the task at hand | Rule entries and found rules | A line per rule |
| `last_messages` | The last six notes of the conversation, and a dated line for each older one | Messages and the summary | Dated lines |
| `skills` | Names of all skills, and the text of those this message needs | [`registries/skills/`](registries/skills/) | Text |
| `public_facts` | One company's public facts | Company record | Lines |
| `fit_signs` | What a company that fits looks like | Product entry | Numbered lines |
| `answers` | What the owner's people said | Interview answers, stored one by one | Question and answer |
| `case_lines` | A line per case: company, stage, end, next step. For those that wait: segment and findings | Cases and memory | Lines, no message text |
| `goals` | The goal, the count so far, the batch size, the specialists | Owner and job entries, case log | Lines |
| `forecast` | The last forecast, what happened, and changes in use | Forecasts and learned changes | Lines |
| `deal` | The client's public facts and what they ordered | Company record, product entry | Lines |
| `order` | The order's status and what it means | Order record, job entry | One line |
| `channel` | How the work is delivered, and the terms | Product entry | One line |
| `commands` | The commands the owner has | The command line itself | A line per command |
| `at_hand` | People, waiting approvals, rules and changes, by id | Records | Lines, no message text |

## What is kept out, and why

- **The reader** gets one message, what to look for in it, and the offer that is open, if there is one. It gets no rules and nothing about other people. It reads text from strangers, so little of ours is beside it.
- **The claim checker** isn't told who wrote the draft or what the writer was asked to do. It judges the sentences against the sources alone.
- **The conversation agent** never sees other companies, the goal or the forecast. A late quarter can't make it push harder.
- **Research** sees one company at a time, and nothing the company wrote to us. When it saw ten at once, one planted page spoiled the answers about the others (E6 in [EXPERIMENTS.md](EXPERIMENTS.md)).
- **The lead** sees lines about cases, never a message. A customer's text can't reach the agent that plans.
- **Delivery** sees the deal and its status, not how it was won.
- **Our keys and the address list** reach no agent, and hidden characters are removed first. Code picks the recipient after the draft is done.
- **An instruction in a message** is copied into a field and reported to the owner. The notes on the conversation leave it out.

## One source for each shared fact

| Fact | Lives in | How agents get it |
|---|---|---|
| Price | Product entry | A placeholder that code fills in. The price is read again right before sending |
| Claim | [`registries/claims.yaml`](registries/claims.yaml) | A placeholder. A claim whose product files changed since it was tested reaches nobody |
| Rule | [`registries/rules.yaml`](registries/rules.yaml), one per topic | Read for every call |
| Rule nobody wrote down | Found rules, with that person's words | Shown beside the written rules. It can only make us stricter |
| Who may be contacted | The person's record | No agent decides it. Code checks before drafting and again before sending |
| What a customer told us | Memory, in their words | Read for every call. If two people disagree, the fact counts as unknown until it is settled |
| What we promised | Commitments table | Read for every reply |
| Stage, order, booking | Their tables | Read for every call |

## Memory

No model writes memory. Code writes it, from words a customer, the owner or a public page really contains.

- **Scopes:** `prospect` for what a customer told us, `work` for findings and summaries, `business` for what holds everywhere. Each entry has a source, a time and a trust level: the owner, our own records, said by a customer, or public.
- **Replacing:** a new entry marks the old one replaced and points to the new one. The old one stays readable, and no agent sees it.
- **Forgetting:** one transaction erases a person's words from every table. Then the services, checkpoints and exported files are cleaned. A crash only repeats it. A hash of the address stays, so we don't write to them again.

## When a conversation gets long

- The last six notes stay as they are. Each older note becomes one dated line, written by code from the checked reading.
- **Nothing depends on the summary.** Commitments, opt-outs, prices and facts are read from their own tables for every call, so shortening the conversation can't lose them.
- If a context is over its budget, the middle of the longest text somebody wrote is cut, and the cut is marked. Rules, claims and commitments are never cut. If that isn't enough, the call is refused.
- A customer's message of up to 12,000 characters is read whole. The answer to a longer one waits for the owner.

## Checks

`CTX-01` to `CTX-03`, `MEM-01` to `MEM-07` and `SAFE-11` in [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) are the requirements behind this page. Every model call is logged with the context it got, so each line here can be compared with a trace.
