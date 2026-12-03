# Golden dataset for the touchless measure (R6, R7, R8)

All data is synthetic (MODEL). Company codes MODEL-A and MODEL-B, jobs J-MODEL-0001 to J-MODEL-0016, reason codes MODEL-01 to MODEL-09. Nothing here comes from Kinward Freight's operations.

| File | Content |
|---|---|
| `jobs.csv` | 16 jobs: company code, product class, cohort date, case note |
| `events.jsonl` | 138 events, one JSON object per line, each valid under `contract/step-event.schema.json` |
| `reason-set.MODEL.csv` | the synthetic reason set and its mapping onto the canonical families |
| `expected-step-classification.csv` | the expected class of each of the 128 job steps |
| `expected-rates.csv` | the expected numbers for 2026-W49 by company code and reporting scope, plus ALL_BRANCHES |

An implementation of `measurement/touchless-measure.md` conforms when it reproduces both expected files exactly from `jobs.csv` and `events.jsonl`. `cw1kit measure` reproduces them; `tests/test_measure.py` checks it.

## Cases

| Case | Job and step | What it tests | Expected |
|---|---|---|---|
| C01 | J-MODEL-0001 order intake | agent completes from a valid source | touchless, agent |
| C02 | J-MODEL-0001 rate | system completes | touchless, system |
| C03 | J-MODEL-0002 rate | a person approves this particular step | manual |
| C04 | J-MODEL-0003 documents | a person touches one step three times | manual, 3 human events, counted once |
| C05 | J-MODEL-0004 status | no completion record | unknown |
| C06 | J-MODEL-0005 invoice | a person overrides an agent completion | manual; agent completion stays in history |
| C07 | J-MODEL-0006 customs data | not applicable by rule | leaves the denominator |
| C09 | J-MODEL-0007 carrier booking | exception, then agent completion | touchless, agent |
| C10 | J-MODEL-0008 cost match | exception, then completion by a person | manual |
| C11 | J-MODEL-0009 customs data | open blocking compliance exception | unknown, open exception flagged |
| C12 | J-MODEL-0010 and J-MODEL-0016 | project jobs | reported only in scope project |
| C13 | J-MODEL-0011 order intake | correction voids a system completion; a person completes | manual |
| C14 | J-MODEL-0012 rate | correction voids a misattributed human completion; system completes | manual: a correction never raises the touchless count (P-03); reported as a correction upgrade |
| C15 | J-MODEL-0013 | cohort date in 2026-W48, events in 2026-W49 | excluded from 2026-W49 |
| C16 | J-MODEL-0014 to J-MODEL-0016 | second company code | separate scope; included in ALL_BRANCHES |
| C17 | J-MODEL-0014 documents | a person attaches a document after a system completion | manual |
| C18 | J-MODEL-0015 order intake | agent completes, then system re-completes | touchless, system |

C08 (a person declaring a step not applicable) cannot occur in valid data: the schema rejects it. See `contract/examples/invalid/06-human-scope-decision.json`.

Unscripted steps of each job carry one ordinary completion: order intake by an agent, all other steps by a system.
