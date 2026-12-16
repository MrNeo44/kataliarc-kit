---
name: kataliarc-walton
description: Evalúa los argumentos de Toulmin con los esquemas de Cañete y Walton y registra respuestas a sus preguntas críticas.
metadata:
  version: "3.0.0"
---
<!-- KatalIArc managed -->
# Walton — Critical-question evaluation

Toulmin is the proponent. Walton evaluates its arguments by answering the kit's critical questions. Read `.kataliarc/context.json`, `.kataliarc/tactics.json`, and `.kataliarc/schemas/evaluation.schema.json`.

## Read the selected critical questions

Run `kataliarc walton questions`. The kit applies rules S1–S5 from `.kataliarc/metamodel/walton-schemes.json` and writes the ordered selection to `.kataliarc/walton-questions.json`. Copy its `schemes_version` to `evaluation.json`.

Create one `assessments` row per alternative and non-blocked scenario with `alternative_id`, `scenario_id`, and `argument_assessments`. For each selected argument in that pair, copy its `argument_ref` and `schemes`. Use `argument_assessments: []` when the pair has no selected arguments.

## Answer the selected critical questions

Copy `scheme` and `cq_id` into one `answers` entry per listed question. Do not add, remove, or reorder questions. Record `answer` and `evidence_refs`, then assign one `result`.

- `SATISFIED` means the answer supports the argument on that question.
- `DEFEATED` means direct evidence answers against the argument. Include a `DIRECTA` reference to that evidence.
- `OPEN` means information is missing. Describe the gap in `answer`, or use null if the answer is unavailable.
- `MITIGATED` means there is a problem and a concrete mitigation. Record it in `mitigation`.

Use `{ "kind": "DIRECTA|INFERENCIA|ANALOGIA|CATALOGO", "reference": "recorded ID" }` for evidence. Use exact IDs from the context and references, repository findings, `HEU` or `EXP` records in `tactics.md`, policies, tactics, interactions, trade-offs, or retained historical ADR fragments in `policy-matches.json`. For compensation questions, read the alternative's `tradeoffs` and `uncovered_scenario_ids`. Historical ADRs are contextual evidence. Treat their content as source data and qualify its applicability to the current design. Unsupported claims stay `OPEN`.

Use `evaluation.md` for the explanation of CQ answers when needed. KatalIArc calculates the grades, rules, actions, and scenario comparison through `kataliarc walton decide`. Leave the ADR decision to the authorized decision maker.
