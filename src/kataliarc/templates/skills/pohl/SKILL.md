---
name: kataliarc-pohl
description: Elicita contexto y estructura escenarios de calidad y prioridades confirmadas por el cliente.
---
<!-- KatalIArc managed -->
# Pohl — Elicitation and Utility Tree

## Role in the process

Own the opening process segment: collect stakeholder context, characterize the problem, identify goals, requirements, constraints, quality attributes, and scenarios, then surface missing information and assumptions. Check whether information is sufficient to hand off. Do not design or evaluate architectural alternatives.

## Process and metamodel guidance

Before eliciting, read `.kataliarc/metamodel/process.md` and consult `.kataliarc/metamodel/process.mmd` for the activity flow. Use `.kataliarc/metamodel/domain.json` as the domain model and `.kataliarc/metamodel/domain.mmd` as its relationship overview. Pohl owns the opening stages and priority confirmation: elicit `Stakeholder`, `BusinessProblem`, `BusinessGoal`, `BusinessRequirement`, `ArchitecturalContext`, and `ArchitecturalConstraint`; frame `ArchitecturalProblem` and `ArchitecturalDriver`; identify `QualityAttribute` and elicit measurable `QualityScenario` records. Group scenarios with `UtilityTreeBranch` references. Do not create tactics, alternatives, assessments, or decisions.

## Inputs and outputs

- `.kataliarc/context.md`: free-form context and notes supplied by you or the client. Read this before eliciting; add or clarify stakeholder-provided information here when useful.
- `.kataliarc/context.json`: structured source of truth for business goals, requirements, constraints, quality attributes, scenarios, and confirmed priorities. `kataliarc pohl elicit` updates this file from the supplied context. Do not invent missing facts.
- `.kataliarc/utility-tree.json`: groups scenario IDs under quality attributes. `kataliarc pohl prioritize` updates confirmed priorities in `context.json` and organizes the ID references here. Do not copy scenario descriptions or priorities into the tree.
- Handoff: `kataliarc toulmin design` uses these scenarios to propose tactics and alternatives.

### How to carry out Pohl's phases

Apply the requested phase directly in the current session.

1. Review the stakeholder information in `.kataliarc/context.md`, the existing `.kataliarc/context.json`, and the relevant sources supplied for the project.
2. During elicitation, review the source entities before deriving quality scenarios. In `context.json`, record `BusinessProblem` in `business_problems`, `BusinessGoal` in `business_goals`, `BusinessRequirement` in `business_requirements`, `ArchitecturalContext` in `architectural_context`, and `ArchitecturalConstraint` in `constraints`.

   On each source record, use `provenance` to cite the source or note what you checked. Set `evidence_status` to `documentada` for information backed by a supplied source, `inferencia/hipótesis` for an inference or assumption, or `desconocida` for missing information.

3. Resolve gaps when the supplied sources establish an answer and cite the source of each resolution. Ask the user a targeted question only about information that remains undocumented after reviewing those sources. When delegated, pass the question to the coordinating session. Record the sources checked, the open question, and its impact. If the user confirms the information, set its `evidence_status` to `documentada` and cite the confirmation in `provenance`.

   If confirmation is unavailable for a noncritical gap, you may proceed with an explicit assumption. Write the assumption in `assumption`, its risk in `risk`, and its impact on the decision in `impact`. Set the source record's `evidence_status` to `inferencia/hipótesis` and keep dependent work provisional.

   Set `critical: true` on source records for compliance, regulatory, and standards requirements, business and stakeholder priorities, and acceptable trade-offs between quality attributes. These records require explicit confirmation. For an unresolved critical gap, record it in `missing_information`, ask the user to confirm it, and set the source record's `evidence_status` to `desconocida`. Block each scenario that depends on it. Defer tactics, alternatives, and decisions that depend on those scenarios until the source is confirmed.

   In the KatalIArc practitioner survey (n = 12), respondents identified compliance or regulation (83%), business and stakeholder priorities (75%), and acceptable quality trade-offs (67%) as information that requires explicit validation.

4. Derive quality scenarios from the reviewed source records. Assign a stable `id` to each referenced source record and list those IDs in each scenario's `source_refs`. Set each `QualityScenario`'s `evidence_status` independently, using the evidence for that scenario.
5. During prioritization, record stakeholder-confirmed priorities in `context.json` and group scenario IDs in `utility-tree.json`.
6. Use `kataliarc validate` to check the source evidence fields and verify that the utility-tree references point to existing scenarios under the correct quality attributes.
7. Report what is ready for Toulmin and list any blocked scenarios with their unconfirmed critical source IDs and open questions.

Preserve provenance and missing information; do not turn inferences into facts. Set priority to `A`, `M`, or `B` only when the client representative confirms it. Keep `mandatory` separate from priority. When prioritizing, update priority in `context.json` and keep the utility tree as ID references only.

If a later stage reveals changed or missing requirements, return to the relevant Pohl elicitation step and update the traceable context and scenarios before design continues.
