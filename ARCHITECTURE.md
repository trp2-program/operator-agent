# Architecture

A general engine that works for one owner. What it sells, to whom and by which rules is in the [registries](registries/). The engine holds no product, stage or company name, and a test searches it for them (JOB-01, JOB-09).

```mermaid
flowchart LR
  world[Mail, orders, clock, owner] -->|events, kept once| store[(Records in SQLite)]
  store --> beat[Heartbeat, one lease]
  beat --> path[Message path: a graph per event]
  beat --> plan[Weekly plan: the lead]
  path -->|asks| agents[Specialists]
  plan -->|asks| agents
  path -->|proposes an effect| policy{Policy tier}
  policy -->|wait| owner[Owner approves]
  policy -->|act| gate[Gate: checks again right before]
  owner --> gate
  gate --> out[Dispatcher: one key per effect]
  out --> world
```

## The agents

| Agent | Role | What it can do |
|---|---|---|
| **Lead** | Plans the week and forecasts it | Send a specialist to a company, propose a plan, propose one change to how messages are written |
| **Research** | Judges whether one company fits | Propose a finding, which must quote the company's own facts |
| **Conversation** | Writes every message to a prospect | Propose a draft |
| **Delivery** | Describes an order, writes status updates | Propose an order or an update |
| **Reader** | Turns a message into fixed fields | Nothing. Code checks its fields against the message |
| **Claim checker** | Marks each sentence as backed or not | Nothing. A doubt sends the draft back or to the owner |
| **Interviewer** | Finds rules nobody wrote down | Propose rules, each with the person's own words |
| **Assistant** | Turns the owner's sentence into a command | Propose a command, which runs after the owner's yes |

No tool acts. Agents propose, code decides. What each one sees is in [CONTEXT.md](CONTEXT.md).

## How work moves

1. **Something happens:** a message, an order status, an owner's decision, a due date. It becomes an event with an id, stored once.
2. **The heartbeat** takes open events, and wakes a case whose next step is due. Only the process that holds the lease works, and one failing routine or send doesn't stop the others.
3. **The graph** for a message: read, decide what is allowed (code), draft, fill in prices and claims (code), check with code, check the claims, decide the tier.
4. **The effect** waits for the owner or goes on. Right before it leaves, the gate checks the kill switch, opt-out, price, claim and limits again.
5. **The result** is an event too, so a case hears what became of its message or order.

**An order gets one more look, in code** (`effects/guard.py`), when it is made and again right before it leaves:

| The order | What code does |
|---|---|
| Nothing looks wrong | It goes on to the owner's usual approval, which also shows anything else the customer wrote beside their yes |
| Somebody in this conversation tried to give us instructions, or the work holds a link or address | The approval warns and shows those exact words first. If a sign comes that the owner hadn't seen when they approved, the order waits for a new approval |
| The price or content isn't what the customer said yes to | It never leaves. The customer gets the new offer and has to say yes again |

The checks follow the entries. An effect that rests on a customer's yes (`approves`) is guarded, and every value an entry takes from `deal.*` is compared with what they agreed to. The loader refuses an order entry that takes its price or quantity from anywhere else. The engine itself adds the line that tells the builder whose words the quotes are.

An order goes to the delivery channel the product entry names. For the harness that is Factory contract v1. The entry of the order effect lists that service's states and which ones end an order.

## One agent or several

| Choice | Why | What we measured (E6) |
|---|---|---|
| One writer for first messages and replies | The conversation is one thread with one tone and one set of promises | A second writer: 28 of 30 runs right against 30, and 9% dearer. Not split |
| Research apart, one company at a time | A page from outside can't reach the answers about others | On clean pages it is no better: 287 of 300 against 294, at twice the cost. With one poisoned page it lost 5 of 270 answers, against 26 |
| Reader apart from the writer | Text from strangers is read by an agent that can propose nothing | Injected instructions refused in every recorded run of `injects-an-instruction` |
| Checker apart, from another model family | A writer is a poor judge of its own claims | It doubts drafts in every recorded month ([RESULTS.md](RESULTS.md)) |
| Lead apart | Planning needs all cases in one line each, and no message text | Not measured. It is our judgement |

## How runs persist and resume

- **Records come first.** Every event, draft, approval, effect and model call is in SQLite before the next step starts. The graph saves a checkpoint after each step.
- **An effect has one key,** made from the message or order itself, never from the attempt. It is recorded before the call. After a crash we look it up at the service, or send it again with the same key.
- **If nobody can tell** whether a send arrived, it is repeated with its key, first within minutes and then every hour, until the service answers. Where a repeat could make two, the owner is asked instead.
- **One process per run.** Taking the lease starts a new turn, and every transaction checks its turn first. A process that was replaced can write nothing more.
- **A crash** loses at most the work on one event. The restart script starts the run again. An event that has ended the process five times is set aside, and nothing goes to its writer without the owner's yes.
- **Several runs** can share a file and never each other's cases, sends, switches or lease. The records are copied once per simulated day.
- **An outage** of a model moves work to the next model on the list. If none answers, the event stays open for the next heartbeat.
- **One company or question that no agent can handle** doesn't stop the others. The plan goes on without its findings, or the interview keeps the answers word for word, and the owner is told.

## Sim Hours

[`simhours/`](simhours/) turns Sim Hours' five calls into our events and its world's tools into our connectors. The engine doesn't know it exists. It keeps every first answer, so a repeated call does nothing twice, and it answers before the deadline while the work goes on. The names of a world's tools are data ([docs/SIMHOURS.md](docs/SIMHOURS.md)).

## Policy tiers

| Tier | Examples |
|---|---|
| **Act** | Research, notes, a reply from approved claims, a follow-up on an approved template |
| **Act and tell** | Book a call, record an opt-out, hand over with a reason |
| **Wait for the owner** | A price, a new template, the first message to a new segment, an order, a legal question, a doubt of the checker |
| **Never** | Contact after an opt-out, an unbacked claim, more than the allowed follow-ups, anything while the kill switch is on |

An unknown action waits. An entry can make a tier stricter and never looser.

## What a new entry changes

| New | Files | Shown by |
|---|---|---|
| Product | One in `registries/products/`, and a job with its message templates to sell it | The backlog review, commit `1fce746`, five registry files and no code. It runs through the same agents (`sells-the-second-product`) |
| Owner rule | A line in `registries/rules.yaml` that replaces the old one for its topic | A price changed mid-run reaches messages that already wait (`price-changes-while-it-waits`) |
| Agent | One in `registries/agents/`, and its name in the job | A test adds a specialist and it runs (JOB-08) |
| Job | One in `registries/jobs/`, with its templates | The pilot check-in, commit `ccdd6b5` |
| Effect | One in `registries/effects/` | The invoice, commit `06a7e1e`. It stays in dry run until its cases pass on real models |

The loader checks every cross-reference and refuses an entry that loosens an engine rule. A new kind of service, such as another protocol, still needs a connector in code.

## Trade-offs we accept

- **One process and one SQLite file.** That is enough for one owner. More owners would need a database server and a queue.
- **Many waits for the owner.** Every message that names a price waits. It costs time and keeps prices right.
- **Cheap models with strict checks.** They misread more often, and code catches what it can. The known gaps are in [FAILURES.md](FAILURES.md).
