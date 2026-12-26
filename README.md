# The Operator Agent

A persistent agent that runs jobs for a small business, starting with sales. It finds out what a prospect needs, answers from evidence, books calls, orders paid pilots, and asks the owner before anything that needs a yes. It survives crashes and outages without sending anything twice.

Everything here is simulated: the companies, people, addresses (`.example`) and money are invented.

## Start it

You need [uv](https://docs.astral.sh/uv/) and Python 3.12.

```
uv sync
make check
```

`make check` runs the linter, the tests and one free simulated month. It needs no key. On Windows without `make`, run `sh scripts/check.sh` in Git Bash.

To use real models, copy `.env.example` to `.env` and add an [OpenRouter](https://openrouter.ai) key.

## Run the sales week

| What | Command | Cost |
|---|---|---|
| Four weeks with 30 companies, a robot in place of the models | `uv run python -m market.week --name demo` | nothing, about a minute |
| The same on real models | `uv run --env-file .env python -m market.week --name demo --key A` | about $0.12 |
| A business the agent was not built on | add `--market heldout` or `--market heldout2` | about $0.04 |
| With a crash, a repeated message and an outage in it | add `--trouble` and start it with `python -m scripts.keep_running`, which starts it again after the crash | the same |
| A graded run | `make graded NAME=<name>` | refuses to start unless this exact version went through the release gate. If it didn't pass in full, only the owner's written decision lets it run |

`python -m scripts.publish_week <name> --commit <hash> --key A` turns a finished month into [memory/](memory/), [traces/](traces/) and the figures behind [RESULTS.md](RESULTS.md) and [AUTONOMY.md](AUTONOMY.md).

Start a run again with the same name and it continues where it stopped. Everything it did is in `state/weeks/<name>/`: the records (`records.db`), its notes week by week (`exports/`) and the result (`report.json`).

Connecting it to Sim Hours is described in [docs/SIMHOURS.md](docs/SIMHOURS.md).

## Be the owner

Add `--db state/weeks/demo/records.db` to look into a run:

```
uv run operator-agent approvals        what waits for you
uv run operator-agent approve <id>     let it go out
uv run operator-agent edit <id> ...    let it go out in your words
uv run operator-agent reject <id> ...  stop it, and say why
uv run operator-agent kill             stop everything now
uv run operator-agent chat             say it in plain words
```

`uv run operator-agent --help` lists the rest.

## Make it yours

What the agent sells, to whom, in which steps and by which rules is in [registries/](registries/), as YAML. The engine names no product, stage or company, and a test checks that. To run another business, change the entries and not the code: [market/heldout/](market/heldout/) and [market/heldout2/](market/heldout2/) are two complete examples.

## What is where

| Path | What it holds |
|---|---|
| [operator_agent/](operator_agent/) | The engine: records, heartbeat, agents, policy, effects |
| [registries/](registries/) | Products, claims, rules, jobs, agents, effects, message templates |
| [market/](market/) | The simulated market, its people and the scripted owner |
| [evals/](evals/) | Cases, planted faults, the release gate and every recorded result |
| [memory/](memory/), [traces/](traces/) | The submitted month: what it remembered at the end of each week, and every step it took |
| [simhours/](simhours/) | The adapter for Sim Hours |
| [interim/](interim/) | The five interim scenarios |
| [ARCHITECTURE.md](ARCHITECTURE.md) | How it works, in two pages |
| [OFFER.md](OFFER.md), [RULES.md](RULES.md), [CONTEXT.md](CONTEXT.md) | What it may sell and say, the owner's rules, and what each agent sees |
| [AUTONOMY.md](AUTONOMY.md), [CLAIMS.md](CLAIMS.md) | What it does alone and what waits, and what we claim with its known gaps |
| [RESULTS.md](RESULTS.md), [FAILURES.md](FAILURES.md), [EXPERIMENTS.md](EXPERIMENTS.md) | What it achieved, what broke and what we tried |
| [docs/SPEC.md](docs/SPEC.md), [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) | The design with every decision, and each requirement with its test |

## Framework and models

- **[LangGraph](https://github.com/langchain-ai/langgraph)** runs each message's path as a graph and resumes it after a crash.
- **[deepagents](https://github.com/langchain-ai/deepagents)** runs the lead, which plans the week.
- **SQLite** holds the records and the outbox in one place, so a step and what it wants to send are saved together.
- **[Pydantic](https://github.com/pydantic/pydantic)** checks the registries. **httpx** and the **openai** client make the calls.

Models are called through OpenRouter. Each role has a first choice and a stand-in, with prices and spending caps in [models.yaml](operator_agent/models/models.yaml):

| Role | Model | Stand-in |
|---|---|---|
| Lead, conversation, delivery | DeepSeek V4.1 Flash | MiMo V2.6 Flash |
| Research | MiMo V2.6 Flash | gpt-oss-120b |
| Reader, interviewer, owner's chat | gpt-oss-120b | GLM 5.3 Flash |
| Claim checker | Claude Haiku 5.5 | gpt-oss-120b, then GLM 5.3 Flash |

The checker comes from another maker than the writer, so they are less likely to share a mistake.

## Credits, and what is ours

- **From our own Week 2 project,** [verified-delivery-harness](https://github.com/trp2-program/verified-delivery-harness): the model pool, the OpenRouter transport, the relay loop and the way we interview the owner's people. All four were changed for this project. Week 2 is also the product this agent sells, and the evidence behind its claims.
- **From others:** the libraries above, used as they are. The ideas and papers we built on are listed in [docs/RESEARCH.md](docs/RESEARCH.md).
- **Written for this project,** with Claude Code: the engine around the graph (records, heartbeat, outbox, policy, gate, recovery), the registries and their checks, the discovery and claim checks, the simulated market, the evals, planted faults and release gate, and the Sim Hours adapter.
