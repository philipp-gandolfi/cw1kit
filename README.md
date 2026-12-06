# cw1kit

[![tests](https://github.com/philipp-gandolfi/cw1kit/actions/workflows/tests.yml/badge.svg)](https://github.com/philipp-gandolfi/cw1kit/actions/workflows/tests.yml)

**Checks a freight system's event export against an open contract and says, line by line, which rule was broken and what the contract expects.**

Status: `alpha` · Apache 2.0 · Python 3.12 or later · Part of [Control Before Scale](https://github.com/philipp-gandolfi/control-before-scale)

## Try it in five minutes

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/philipp-gandolfi/cw1kit?quickstart=1)

**No install:** open a codespace, wait until the terminal is ready (about two minutes), then run `cw1kit check-export examples/exports/broken-export.jsonl --report export-check.md`. A codespace runs on the free monthly hours of your own GitHub account.

With [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/philipp-gandolfi/cw1kit
cd cw1kit
uv run cw1kit check-export examples/exports/broken-export.jsonl --report export-check.md
```

With pip:

```sh
git clone https://github.com/philipp-gandolfi/cw1kit
cd cw1kit
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install .
cw1kit check-export examples/exports/broken-export.jsonl --report export-check.md
```

Or install the release with one command and check your own export:

```sh
pip install "git+https://github.com/philipp-gandolfi/cw1kit@v0.3.0"
cw1kit check-export my-export.jsonl --report export-check.md
```

The broken example export holds six fictional events with five deliberate faults. The report names each one:

| Line | Field | Rule | What the contract expects |
|---:|---|---|---|
| 2 | `/` | `schema.required` | required field missing: reason_code |
| 3 | `/occurred_at` | `schema.pattern` | UTC time with a trailing Z, for example 2026-12-01T07:07:00Z |
| 4 | `/sell_amount` | `payload.commercial_value` | no prices, amounts or currencies in the event; they stay in the system of record |
| 5 | `/actor_id` | `payload.probable_person_name` | a role, service or agent id instead of a person's name |
| 6 | `(event)` | `event.id_conflict` | a new event ID for new content; an event ID is never reused |

Full reports: [broken export](examples/reports/broken-export.md) · [valid export](examples/reports/valid-export.md). The report never copies a rejected value; it names the line and the field.

## The problem

A freight forwarder's core system records every step of a job: order intake, rate, carrier booking, documents, status, customs data, invoice and cost match. Teams that measure automation or connect AI agents read those steps from an export. When the export carries local times, human work without a reason, amounts or people's names, the automation rate drifts and data leaks to places it should not reach. cw1kit checks the export from the outside, before anyone builds on it.

## What the kit does

| Command | What it does |
|---|---|
| `cw1kit check-export` | Checks one JSONL export and writes a readable report with line, field, rule and expectation |
| `cw1kit validate` | The same checks as plain findings, for scripts |
| `cw1kit measure` | Reference oracle for the touchless measure: classifies every step and computes the numbers per scope |
| `cw1kit diff` | Parallel run: a system's own step results against the oracle, case by case |
| `cw1kit compat` | Classifies the changes between two schema versions and checks the version bump |
| `cw1kit props` | Runs 14 metamorphic invariants on seeded synthetic histories |
| `cw1kit handover` | Finds later steps (booking, documents, customs data, invoice) still built on a superseded order or rate, so someone decides which version governs, and orders that sales has taken while no later step has started after 24 hours (`--max-hours`) |

The contract is the step-event schema 0.1.0 in [`contract/`](contract/): JSON Schema 2020-12, eight canonical steps, six event types and a default payload policy without amounts, currencies, e-mail addresses, phone numbers or names. The package ships the same schema, so `check-export` needs no path. A test keeps both copies identical.

## Run the tests

```sh
uv run --extra test pytest                # 325 tests pass, 1 skipped without the optional HTTP extra
uv run --extra test --extra http pytest   # 326 tests
```

With pip: `pip install -e ".[test]"` and then `pytest`. GitHub Actions runs Ruff, mypy in strict mode, the full suite on Python 3.12 and 3.13, and both example exports on every push.

## Status: alpha

The kit is tested end to end on synthetic data: 326 automated tests, including mutation tests that show the invariants catch seven deliberately broken measures. It has not been run against a live export from a production system. The contract is a proposal at version 0.1.0, so fields can still change.

## Where it comes from

cw1kit started as module M09 of [Control Before Scale](https://github.com/philipp-gandolfi/control-before-scale), a board paper with nine reference modules on how to scale AI in freight operations without losing control. Edition 1.0 of that kit contains cw1kit 0.2.0. This repository continues the conformance kit as a standalone package; version 0.3.0 adds the export check, the example exports and the bundled contract.

## How this was built

Philipp Gandolfi wrote the requirements, the event contract, the acceptance criteria and the expected results from more than ten years in international freight forwarding. AI coding assistants (Claude and ChatGPT) implemented the code, cross-model reviews challenged it, and every change was accepted against its tests. The export check in 0.3.0 was implemented with Claude and accepted against ten new tests.

## License and names

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). All data in this repository is synthetic and marked MODEL. Kinward Freight is a fictional company.

Not affiliated with or endorsed by WiseTech Global. CargoWise is a trademark of WiseTech Global.

## Contact

Philipp Gandolfi · [philipp.gandolfi@gmail.com](mailto:philipp.gandolfi@gmail.com) · [LinkedIn](https://www.linkedin.com/in/grinderxxi)
