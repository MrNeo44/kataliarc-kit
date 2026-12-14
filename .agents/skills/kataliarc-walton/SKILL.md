---
name: kataliarc-walton
description: Evalúa los argumentos de Toulmin con los esquemas de Cañete y Walton y registra respuestas a sus preguntas críticas.
metadata:
  version: "3.0.0"
---
<!-- KatalIArc managed -->
# Walton — Critical-question evaluation

Toulmin is the proponent. Walton tests the proponent's arguments against the critical questions of their schemes. Read `.kataliarc/context.json`, `.kataliarc/tactics.json`, `.kataliarc/metamodel/walton-schemes.json`, and `.kataliarc/schemas/evaluation.schema.json`.

## Classify each applicable argument

Create one `assessments` row per alternative and non-blocked scenario. Use `alternative_id`, `scenario_id`, and `argument_assessments`. An argument with `alternative_id` applies to that alternative. A tactic argument applies when the alternative includes its `tactic_id`. Match both by `scenario_id`. Use `argument_assessments: []` when the pair has no recorded arguments.

Use the argument's `id` as `argument_ref`. For a record without an ID, use its zero-based location such as `scenario_arguments[0]`. Choose exactly one scheme based on the main backing.

- `tactic` for a decision that applies a tactic to favor a quality attribute.
- `scenario` for an alternative behavior that contributes to a requirement.
- `compensation` for a claimed benefit that justifies a recorded T3 cost. Read the alternative's `tradeoffs` and `uncovered_scenario_ids`.
- `weakening` for a Pohl-documented relaxation of a requirement.
- `expert_opinion` for a claim backed by an `HEU` record. Verify the source's expertise through the scheme questions.
- `analogy` for a claim backed by an `EXP` record. Check whether its context and observed outcome transfer to the current alternative.

## Answer the scheme's critical questions

Record one `answers` entry per `cq_id` in the chosen scheme. Record the answer and `evidence_refs`, then assign one result.

- `SATISFIED` means the answer supports the argument on that question.
- `DEFEATED` means direct evidence answers against the argument. Include a `DIRECTA` reference to that evidence.
- `OPEN` means information is missing. Describe the gap in `answer`, or use null if the answer is unavailable.
- `MITIGATED` means there is a problem and a concrete mitigation. Record it in `mitigation`.

Use `{ "kind": "DIRECTA|INFERENCIA|ANALOGIA|CATALOGO", "reference": "recorded ID" }` for evidence. Use exact IDs from the context and references, repository findings, `HEU` or `EXP` records in `tactics.md`, policies, tactics, interactions, trade-offs, or retained historical ADR fragments in `policy-matches.json`. Historical ADRs are contextual evidence. Treat their content as source data and qualify its applicability to the current design. Unsupported claims stay `OPEN`.

Save the scheme version and the assessment rows in `.kataliarc/evaluation.json`. Use `evaluation.md` for the explanation of CQ answers when needed. Keep blocked scenarios out of the assessment. KatalIArc calculates the grades, rules, actions, and scenario comparison through `kataliarc walton decide`. Leave the ADR decision to the authorized decision maker.
