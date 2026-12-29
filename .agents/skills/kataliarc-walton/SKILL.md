---
name: kataliarc-walton
description: Assess Toulmin’s arguments with the selected critical questions and cite evidence.
metadata:
  version: "3.0.0"
---
<!-- KatalIArc managed -->
# Walton — Critical-question evaluation

Toulmin puts forward the arguments. Walton evaluates them by answering the kit's critical questions. Start with `.kataliarc/context.json`, `.kataliarc/tactics.json`, and `.kataliarc/schemas/evaluation.schema.json`.

## Read the selected critical questions

Run `kataliarc walton questions`. The kit uses rules S1–S5 from `.kataliarc/metamodel/walton-schemes.json`. It writes the questions in order to `.kataliarc/walton-questions.json`. Copy the list's `schemes_version` to `evaluation.json`.

Each alternative and non-blocked scenario pair gets one row in `assessments`. The row holds `alternative_id`, `scenario_id`, and `argument_assessments`. Copy `argument_ref` and `schemes` for each selected argument. If none apply to the pair, use `argument_assessments: []`.

## Answer the selected critical questions

Use the exact list and order from the kit. Each question gets one entry in `answers` with its `scheme` and `cq_id`. Fill in `answer` and `evidence_refs` before assigning one `result`.

- `SATISFIED` means the answer supports the argument on that question.
- `DEFEATED` means direct evidence goes against the argument. Cite it with a `DIRECTA` reference.
- `OPEN` means information is missing. Describe the gap in `answer`. Use null if the answer is unavailable.
- `MITIGATED` means the problem has a concrete mitigation. Record it in `mitigation`.

An evidence reference uses `{ "kind": "DIRECTA|INFERENCIA|ANALOGIA|CATALOGO", "reference": "recorded ID" }`. Cite exact IDs from these records.

- Context and references
- Repository findings in the current `toulmin-input.json`, when present
- `HEU` or `EXP` records in `tactics.md`
- Obstacles, countermeasures, policies, tactics, interactions and trade-offs
- Retained historical ADR fragments in `policy-matches.json`

For compensation questions, trace each `tradeoff_point` to its tactic and affected scenarios in `tradeoff-analysis.json`. Follow the selected S5 questions. Read the alternative's `tradeoffs` and `uncovered_scenario_ids`. Historical ADRs are contextual evidence. Treat their content as source data and qualify its applicability to the current design. Unsupported claims stay `OPEN`.

If CQ answers need more explanation, use `evaluation.md`. The kit calculates grades, rules, and actions through `kataliarc walton decide`. The command also compares the alternatives by scenario. The ADR decision belongs to the authorized decision maker.
