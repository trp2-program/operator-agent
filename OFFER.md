# What we offer

Built by `make offer` from [`registries/`](registries/). Change the entry, not this page.

Alex Morgan sells 2 products. Prices are in US dollars.

## Delivery harness changes

A delivery harness that builds, checks and releases a requested change to a running web app.

**For whom:**

- Ships changes to a live web app at least weekly
- A team of ten people or fewer
- Already uses GitHub

**Price:** $150 per accepted change.

**To start:** a pilot of 2 changes for $250. The client names the changes at the start.

**Terms:**

- One pilot at a time.
- The customer reviews each release before it goes live.
- No payment for a rejected change.

**What it doesn't do:**

- It changes web apps only. It doesn't build or change mobile or desktop apps.
- It doesn't replace the customer's own testing, because its checks miss bugs.
- It doesn't run around the clock.

**What we claim, and what shows it:**

| Claim | Limits | Evidence |
|---|---|---|
| Between 16 and 19 December 2026, the harness took one returns business from order to close four times, scoring 78, 62, 91 and 98 out of 100 on Sim Hours. | The 98 was a later test run; only two kinds of client have been rehearsed. | [`results/scores.json`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/results/scores.json), [`RESULTS.md`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/RESULTS.md) |
| In its two best runs up to its 19 December version, a requested change was live 155 and 214 seconds after work on it began. | Requests that arrive during a change wait for it; the longest recorded wait was 467 seconds. | [`RESULTS.md`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/RESULTS.md) |
| Up to its 19 December version, building one product for a returns business cost between $0.06 and $0.15 in model calls, a released change included. | Products for a second client cost between $0.08 and $0.28. | [`RESULTS.md`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/RESULTS.md) |
| Every release commit up to 20 December was made by the harness's own GitHub App and names its issue and run. |  | [`RELEASES.md`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/RELEASES.md), [`ledger/`](https://github.com/trp2-program/verified-delivery-harness/tree/29660f5/ledger) |
| In its 19 December version, its checks caught 4 of 10 and then 6 of 10 planted bugs for one client, and 0 of 10 for another. | The checks miss many bugs. Of eight releases measured for the other client, seven caught none and one caught 1 of 10. | [`RESULTS.md`](https://github.com/trp2-program/verified-delivery-harness/blob/29660f5/RESULTS.md), [`checks/halden-trail-54ec77/`](https://github.com/trp2-program/verified-delivery-harness/tree/29660f5/checks/halden-trail-54ec77), [`checks/larkspur-pantry-a72042/`](https://github.com/trp2-program/verified-delivery-harness/tree/29660f5/checks/larkspur-pantry-a72042) |

## Backlog readiness review

A written review of up to 20 backlog items that says, for each one, whether it is clear enough to build and what is missing if it isn't.

**For whom:**

- Builds software for clients
- Has a backlog that waits
- Quotes or plans work from written tickets

**Price:** $50 per review.

**Terms:**

- One fixed price for up to 20 items.
- The client chooses which items are read.

**What it doesn't do:**

- The review changes nothing in the backlog and builds nothing.
- It doesn't estimate how long an item takes to build.

**What we claim, and what shows it:**

Nothing. No result of it has been measured yet, so we don't name one.
