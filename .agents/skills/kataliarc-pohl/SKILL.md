---
name: kataliarc-pohl
description: Elicit measurable quality scenarios and confirm priorities with the client.
---
<!-- KatalIArc managed -->
# Pohl — Elicitation and Utility Tree

## Role in the process

Pohl starts with the stakeholders' context and the problem they need to solve. Identify goals, requirements, and constraints. Then identify quality attributes and scenarios, along with gaps and assumptions. Check whether the information is ready for a handoff. Pohl does not design or evaluate alternatives, and does not create tactics, alternatives, assessments, or decisions. Those belong to the later roles.

## Process and metamodel guidance

Before eliciting, read `.kataliarc/metamodel/process.md` and check the activity flow in `.kataliarc/metamodel/process.mmd`. The domain model is in `.kataliarc/metamodel/domain.json`. Its relationships are shown in `.kataliarc/metamodel/domain.mmd`.

Pohl handles elicitation and priority confirmation. Start with `Stakeholder`, `BusinessNeed`, and `BusinessGoal`. Elicit `BusinessRequirement`, `ArchitecturalContext`, and `ArchitecturalConstraint` as well. Use these records to frame each `ArchitecturalDriver`. Identify each `QualityAttribute` and elicit measurable `QualityScenario` records. Group those scenarios with `UtilityTreeBranch` references. The later stages produce tactics, alternatives, assessments, and decisions.

## Inputs and outputs

- `.kataliarc/context.md` holds free-form context and notes from you or the client. Read it before eliciting. Add or clarify stakeholder information there when useful.
- `.kataliarc/context.json` is the source of truth for business goals, requirements, and constraints. It also holds quality attributes, scenarios, and confirmed priorities. `kataliarc pohl elicit` updates it from the supplied context. Keep gaps and assumptions separate from documented facts. Record only what the sources support. Missing information stays a recorded gap; never fill it with an invented fact.
- `.kataliarc/utility-tree.json` groups scenario IDs under quality attributes. `kataliarc pohl prioritize` organizes those references and updates confirmed priorities in `context.json`. The tree contains only the IDs under each quality attribute.
- `kataliarc toulmin design` uses the scenarios to propose tactics and alternatives.

### How to carry out Pohl's phases

Carry out the requested phase in the current session.

Read any `missing_information` change request during `pohl elicit`. Cite the ADR ID and version. Check sources before asking for missing information or priorities.

1. Start with the stakeholder information in `.kataliarc/context.md` and the existing `.kataliarc/context.json`. Review the relevant sources supplied for the project.
2. Review the source entities before deriving quality scenarios. Store them in `context.json` using these fields.

   | Entity | Field |
   | --- | --- |
   | `BusinessNeed` | `business_needs` |
   | `BusinessGoal` | `business_goals` |
   | `BusinessRequirement` | `business_requirements` |
   | `ArchitecturalContext` | `architectural_context` |
   | `ArchitecturalConstraint` | `constraints` |

   On each record, use `provenance` to cite the source or note what you checked. Set `evidence_status` by how you know the information.

   | Value | Use for |
   | --- | --- |
   | `documentada` | Information backed by a supplied source |
   | `inferencia/hipótesis` | An inference or assumption |
   | `desconocida` | Missing information |

3. Read the **Field guide** in step 4 of the Pohl sequence in `.kataliarc/metamodel/process.md`. Review each entity and each scenario field by field. Fill a field only when the sources support it. Cite the source for each answer.

   Ask one question for each field the sources leave empty. Use the field's meaning to decide what to ask. Use the terms and details of the case. Keep field names out of client questions. If delegated, send each question through the coordinating session.

   **Hypothetical example**

   - Source: "When the lab uploads a result, the patient gets a notice."
   - Gap: `response_measure`
   - Question: "Within how many minutes must the notice arrive?"

   If the client confirms the information, set `evidence_status` to `documentada`. Cite the confirmation in `provenance`.

   If the client does not answer, add an entry to each affected scenario's `missing_information`. Start with the exact field name. Follow it with the question, the sources checked and the impact. If the scenario does not exist yet, keep the entry in `context.md` until you can link it.

   You may proceed with a recorded assumption if confirmation is unavailable for a noncritical gap. Put the assumption in `assumption` and its risk in `risk`. Explain the effect on the decision in `impact`. Set the source record's `evidence_status` to `inferencia/hipótesis`. Dependent work stays provisional.

   Set `critical: true` on source records for compliance, regulatory, and standards requirements. The same flag applies to business and stakeholder priorities and to acceptable trade-offs between quality attributes. These records require explicit confirmation. Record an unresolved critical gap in `missing_information` and ask the user to confirm it. Set the source record's `evidence_status` to `desconocida`. Block each scenario that depends on the gap. Defer tactics, alternatives, and decisions that depend on those scenarios until the source is confirmed.

   In the KatalIArc practitioner survey (n = 12), respondents identified compliance or regulation (83%), business and stakeholder priorities (75%), and acceptable quality trade-offs (67%) as information that requires explicit validation.

4. Derive quality scenarios from the reviewed sources. Give each referenced source record a stable `id`. List those IDs in the scenario's `source_refs`. Each `QualityScenario` gets its own `evidence_status` based on the evidence for that scenario. Ask the architect to estimate technical `difficulty` for each scenario. Record `A`, `M` or `B`. If the architect does not answer, leave `difficulty` at `pendiente`. Toulmin uses this estimate to guide exploration.
5. Ask the client representative to confirm each scenario's business priority. If the user is not the client representative, ask them to consult that person. Record the confirmed `priority` in `context.json`. Enter the representative's name or role in `priority_confirmed_by`. If confirmation is missing, leave `priority` at `pendiente` and omit `priority_confirmed_by`. Keep the architect's `difficulty` estimate separate. Group scenario IDs in `utility-tree.json`.
6. Run `kataliarc validate` to check the source evidence fields. It also checks that each utility-tree reference points to an existing scenario under the right quality attribute.
7. Continue with independent scenarios. If every scenario is blocked, list the questions and stop before design. Tell Toulmin what is ready. List blocked scenarios with their unconfirmed critical source IDs and open questions.

Keep the provenance and any gaps in the record. Inferences retain their evidence status. Set priority to `A`, `M`, or `B` only when the client representative confirms it. The `mandatory` flag is separate from priority. During prioritization, update the priority in `context.json` and leave only ID references in the utility tree.

If a later stage reveals changed or missing requirements, return to the relevant Pohl elicitation step. Update the context and scenarios with their sources before design continues.
