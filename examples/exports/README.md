# Example exports

Three fictional exports of step events for Kinward Freight (MODEL data), written by `make_exports.py`.

`valid-export.jsonl` follows the step-event contract 0.1.0: eight events of job J-MODEL-0101, from order intake to invoice, including a blocking carrier exception, a human completion with its reason, a piece of evidence and a step that a rule marks as not applicable.

`broken-export.jsonl` holds six events of job J-MODEL-0102 with five deliberate faults:

| Line | Fault | Rule that catches it |
|---:|---|---|
| 1 | none | |
| 2 | a person completes a step without a reason code | `schema.required` |
| 3 | a local time without a zone | `schema.pattern` |
| 4 | a sell amount travels with the event | `schema.additionalProperties`, `payload.amount`, `payload.commercial_value` |
| 5 | a person's name instead of a role | `schema.pattern`, `payload.probable_person_name` |
| 6 | the event ID of line 1 again, with different content | `event.id_conflict` |

Run `cw1kit check-export examples/exports/broken-export.jsonl --report export-check.md` to see the report.

`handover-gap-export.jsonl` follows the contract and shows a gap between sales and operations. In job J-MODEL-0103 the sales system completes the order intake and the rate, and then nothing: no booking, documents, customs data or invoice ever starts. Job J-MODEL-0104 is the normal case, with the booking 45 minutes after the order. Run `cw1kit handover examples/exports/handover-gap-export.jsonl` to see the open handover.

