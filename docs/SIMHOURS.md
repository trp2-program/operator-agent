# Working with Sim Hours

Our side of the operator contract is the package [`simhours/`](../simhours/). It answers Sim Hours over the relay, so no public address is needed. It sits outside the engine: it may change after the freeze without a new round of evals (D33, D73).

## What Sim Hours asks and what we do

| Tool | Our answer |
|---|---|
| `describe` | The contract's name and version, and our commit |
| `start_session` | Opens a folder for this run, with its own records, clock and copy of the registries. Says `accepted` and works in the background |
| `deliver` | Writes the event down, works on it, and answers `handled`. If time runs short it answers `accepted` and goes on. An event nobody here can name is `deferred`, never guessed |
| `status` | `working`, `idle`, `stopped` or `restarting`. Never waits for work |
| `stop` | Turns the kill switch on, waits up to 8 seconds for calls that are out, and says how many are still unclear. Nothing is written to the world after that, also not after a restart |

A repeated call gets its first answer again, and nothing is done twice (DOOR-02, DOOR-03).

## What is still unknown

Sim Hours publishes the five tools. It doesn't publish the names inside a world. These have to be read from a real session:

| Unknown | Where it goes |
|---|---|
| The world's tools for mail, calendar, orders and the owner, and the names of their fields | `calls` in [`world.yaml`](../simhours/world.yaml) |
| Which fields of `mail.received` hold the sender, the text and the message id | `mail` |
| Which fields of `approval.decided` hold the request and the answer, and which words mean yes and no | `decisions` |
| Where a world keeps its prospects | `FILL` in [`__main__.py`](../simhours/__main__.py), a function that loads them |
| What `owner.changed` holds | Until we know, it is reported and not applied |

`python -m simhours --key …` refuses to start as long as something that the live jobs need has no name, or `FILL` isn't written.

## Steps

1. **Look.** `make simhours-look`, then press **Check health** and **Check contract** on the endpoint page. This does no work and calls no model. What comes is saved in `state/simhours/<run>/seen/`, with tokens hidden and never committed.
2. **Look at a real run.** Start a practice run with the operator contract while `--look` runs. It saves the world's tool list and every event. We answer `ignored`, so this run earns no score.
3. **Fill in `world.yaml`** and write `FILL` from those files.
4. **Practise.** `make simhours` works on key B.
5. **Graded.** `make simhours-graded` starts only if this version of the engine passed the release gate.

Don't press **Check contract** during a run: items that name no run go to the session that started last.

## An entry in `world.yaml`

```yaml
calls:
  mail.send:                        # our name
    tool: post_letter               # theirs
    args: {recipient: "{to}", words: "{text}", answers: "{in_reply_to}"}
    key: once                       # their field for the idempotency key
    gives: {id: letter.no}          # where their answer holds the id
  mail.sent:                        # how we look up a send that got no clear answer
    tool: find_letter
    args: {once: "{ref}"}
    gives: {id: letter.no}
    absent: [no_such_letter]        # the only codes that mean "it never arrived"
```

The names above are invented for the tests. A tool without `key` and without a lookup is allowed. Then every send without a clear answer goes to the owner instead of being repeated (ONCE-07).
