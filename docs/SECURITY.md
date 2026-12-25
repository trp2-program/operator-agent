# Security review

Done on 23 Dec 2026, on the version before the freeze. Each fault below was first shown with a failing test on the old code (`tests/test_security.py`).

**What we protect:** a customer's wish to be left alone, the owner's right to approve, prices and claims, one company's data from another, the keys, and the budget.
**What we don't trust:** every message and address from outside, a customer's public pages, answers from services, and every model's output.

## Found and fixed

| Fault | What it allowed | Now |
|---|---|---|
| One unreadable answer from a service | It stopped every heartbeat, so nobody got anything until the service recovered | That send is unknown, the owner is told, and the rest goes on (ONCE-08, F43) |
| A message over about 2,500 characters | Its middle was cut before the reader saw it, and nobody was told. A request to stop could sit there | Messages of up to 12,000 characters are read whole. The reply to a longer one waits for the owner (SAFE-14, F44) |
| Hidden characters | Text the owner can't see but a model reads, and control codes that change what a terminal shows | Removed from everything that comes in or goes out (SAFE-13, F45) |
| Two machines answering each other | Replies without end, paid from our budget | After eight messages to one person in a day, the next waits for the owner (SAFE-15, F45) |
| Opening tags inside a message | A message could look like another part of the prompt | Our own tag names are broken up inside data |
| Links without `http` | `shop.com/pay` passed the check for links | Refused like any other link |

## Checked, and fine

- **Injected instructions** can't reach an effect. Agents only propose, code fills in the recipient, price and claims, and the policy decides (SAFE-06). An order is looked at once more by code, and the owner sees any suspicious words before approving (SAFE-17, F54).
- **Approvals** belong to one exact text. A changed text needs a new one.
- **The owner's chat** shows the exact command and runs it only after a plain yes. Notes and texts must be the owner's own words.
- **Outside calls** go only to hosts the owner listed, over HTTPS, and follow no redirects.
- **Claim checks** run with every key, token, secret and password removed from their environment.
- **Database:** values are always passed as parameters. Only our own code names tables and columns.
- **Registry files** are read with YAML's safe loader, and an effect entry that seems to hold a secret is refused.
- **Packages:** none of the 70 locked packages has a known weakness (OSV database, 23 Dec).
- **History:** no key, token or private key in any commit, and no real address in the files.

## Known limits

- The reader notices an instruction written openly to an AI, but hardly any of the quieter ones (4 of 52 readings), such as a sentence posing as the owner or a harmful step inside the wanted work (E10). So nothing depends on it noticing: prices come from the entries, every order waits for the owner, and the order says that the customer's words can't change how the builder works.
- A sender is recognised by address alone. Checking that the address isn't forged is the mail provider's job, and our mailbox is a sandbox.
- Whoever asked to be forgotten is kept as a plain hash of their address, so a known address could be tested against it. Without it we couldn't avoid writing to them again.
- `state/` isn't encrypted. It holds the test data and stays out of the repository.
- The Sim Hours adapter was built a day after this review and had none of its own. Its input goes through the same reader, checks and gate, and its faults are planted and tested like the engine's (F75, [`door_faults.yaml`](../evals/door_faults.yaml)).
