# Contract and vendor register

Who to call when something breaks, what they promised (SLA), and when each contract has to be
decided. The data is [contracts.yml](contracts.yml), and the weekly health check (W10) reads it.
In the lab, vendors are placeholders ("Example ...") and dates are illustrative.

## Fields

| Field | Meaning |
| --- | --- |
| `service` | What we buy, in the words of the people who use it |
| `vendor`, `contract` | The vendor and their contract or customer number (quote it on every call) |
| `start`, `renewal` | Contract start, and the date it ends or renews |
| `notice_days` | How long before `renewal` a cancellation or change must reach the vendor. After that date the contract renews as it is |
| `sla` | What the vendor promised: response time, availability, credits |
| `support` | How to open a case: phone, e-mail, portal |
| `owner` | Who in IT acts on it (a role, not a person, so it survives staff changes) |
| `renewal_decision` | Empty until decided; then the decision and the date: `renew`, `renegotiate (offer from ...)`, `cancel (letter sent ...)` |

## How the weekly check reads it

| Situation | Status |
| --- | --- |
| Notice deadline more than 60 days away | ✅ OK |
| Notice deadline within 60 days, no decision | ⚠️ WARN: get offers, decide, record the decision |
| Notice deadline passed, no decision | ❌ FAIL: the contract renews as it is, possibly at a worse price |
| Decision recorded | ✅ OK until the renewal date |
| Renewal date passed | ❌ FAIL: expired or renewed without a record |

## When something breaks

1. Find the service in [contracts.yml](contracts.yml) and open a case with the vendor, quoting the
   contract number. Write the vendor's case number in our ticket.
2. Hold the vendor to the SLA: note when the case was opened, when they answered, when it was fixed.
3. A missed SLA is a credit or an argument at renewal: record it in the ticket and add it to the
   contract's notes.

## Adding a contract

A pull request that adds an entry to `contracts.yml` with every field filled. CI checks the dates
and that `owner`, `support` and `sla` are not empty (`tests/operations`).
