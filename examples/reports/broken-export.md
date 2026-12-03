# Export check

- Export: `broken-export.jsonl`
- Contract: step-event 0.1.0
- Events read: 6
- Result: **FAIL**, 8 errors, 0 warnings

| Line | Field | Rule | What is wrong | What the contract expects |
|---:|---|---|---|---|
| 2 | `/` | `schema.required` | the event violates the schema constraint. | required field missing: reason_code |
| 3 | `/occurred_at` | `schema.pattern` | the event violates the schema constraint. | UTC time with a trailing Z, for example 2026-12-01T07:07:00Z |
| 4 | `/` | `schema.additionalProperties` | the event violates the schema constraint. | only fields of the contract; not allowed here: sell_amount |
| 4 | `/sell_amount` | `payload.amount` | Potential amount content is refused on the default grant. | no amounts in the event; they stay in the system of record |
| 4 | `/sell_amount` | `payload.commercial_value` | Potential commercial value content is refused on the default grant. | no prices, amounts or currencies in the event; they stay in the system of record |
| 5 | `/actor_id` | `schema.pattern` | the event violates the schema constraint. | role:, svc: or agent: followed by an id, for example role:operator; never a person's name |
| 5 | `/actor_id` | `payload.probable_person_name` | Potential probable person name content is refused on the default grant. | a role, service or agent id instead of a person's name |
| 6 | `(event)` | `event.id_conflict` | This event ID first occurred on line 1; the content differs. | a new event ID for new content; an event ID is never reused |

Values are never copied into this report. It names the line and the field; the export holds the content.
