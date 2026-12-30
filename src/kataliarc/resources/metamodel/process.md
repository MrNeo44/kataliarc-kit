# KatalIArc architecture decision process

The skills share this process. The activity diagram in [`process.mmd`](process.mmd) shows the stages and feedback loops. The vocabulary lives in `domain.json`. Its entity diagram is [`domain.mmd`](domain.mmd). The kit installs copies in `.kataliarc/metamodel/`. Use the entities the project needs as you work through the sequence.

## Process rules

- The stakeholder provides context, needs, and constraints. The agent records where that information came from.
- Before proposing a design, the agent identifies drivers and gaps. It also records assumptions and risks.
- Pohl checks the supplied project sources before passing an open requirement question to the stakeholder. Record the remaining gaps, assumptions, risks, and validation actions. Unconfirmed critical information blocks the scenarios that depend on it. Work based on a noncritical assumption stays provisional.
- The client representative confirms priorities. The architect estimates difficulty. Track whether a constraint is mandatory separately from scenario priority.
- Compare alternatives against the quality scenarios, constraints, and trade-offs. A review may send the work back for revision or validation.
- The outcome records the rationale, drivers, alternatives, and trade-offs. Include missing information, assumptions, risks, evidence, and limits. The outcome stays provisional if confirmation or evidence is missing.

## Stages and skill ownership

| Stage | Owner | Work and domain concepts | Output / next step |
|---|---|---|---|
| Elicit and frame | Pohl | Gather `Stakeholder`, `BusinessNeed`, and `BusinessGoal` records. Also gather `BusinessRequirement`, `ArchitecturalContext`, and `ArchitecturalConstraint`. Derive each `ArchitecturalDriver`. Identify each `QualityAttribute` and measurable `QualityScenario`. Mark unknowns and assumptions. | Update `.kataliarc/context.json` and `.kataliarc/context.md`. Group scenario IDs in `.kataliarc/utility-tree.json`. Check available sources and ask about gaps that still need stakeholder input. Toulmin receives the scenarios and constraints once there is enough information. |
| Confirm priorities | Pohl with client representative | Group scenarios by quality attribute using `UtilityTreeBranch`. Ask the client representative to confirm business priorities. | Keep scenario details and priority in `context.json`. Store only IDs and attribute names in `utility-tree.json`. Then hand the confirmed scenarios to Toulmin. |
| Design and argue | Toulmin | Select and adapt tactics. Report each tactic’s harms. Run `toulmin analyze` for the kit’s discard decisions. Run `toulmin assemble` to resolve pairwise clashes and build alternatives. Explain each alternative. | Give Walton the alternatives, trade-offs, arguments and supporting evidence. |
| Select critical questions | KatalIArc | Apply rules S1–S5 to each applicable Toulmin argument for each alternative and non-blocked scenario. | `kataliarc walton questions` writes `.kataliarc/walton-questions.json`. |
| Answer critical questions | Walton | Answer every listed question in order using recorded evidence. | Write the argument assessments to `.kataliarc/evaluation.json`. |
| Calculate outcomes | KatalIArc | Take the worst value at each level, from argument to scenario to alternative. Apply R1–R4. Compare the alternatives that remain. | `kataliarc walton decide` records the calculated values, actions, and trade-offs. |
| Persist the ADR proposal | KatalIArc | Store the original arguments, scheme answers, values, rules, mitigations, open questions, and trade-offs. | The versioned ADR is `PROPOSED` for the authorized decision maker. |
| Approve or request changes | User / authorized decision maker | Review a specific ADR version. Choose whether to accept, reject, or request changes. | The kit records who accepted which version and when. Revisions preserve the prior version. Only acceptance can trigger indexing. |
| Index accepted ADR | Detached KatalIArc worker | The kit queues indexing once approval is saved durably. The worker builds a retrieval projection and attaches it to the configured vector store with provenance metadata. That work runs independently of the approval command. | Record the indexing status separately from approval. Use `PENDING` or `INDEXING` for queued or running work. The result is `INDEXED` or `FAILED`. The ADR stays accepted if indexing fails. Failed indexing can be retried. Retrieval for current decisions excludes superseded records. |

## Pohl elicitation sequence

1. Start with the existing project context and the relevant sources supplied for the project. Record where important statements came from and any uncertainty about their origin.
2. Establish the business need and goals. Capture the system boundary, team capabilities, and technology environment. Record the requirements and constraints using these source entities.

   - `BusinessNeed`, `BusinessGoal`, and `BusinessRequirement`
   - `ArchitecturalContext` and `ArchitecturalConstraint`

   Record `provenance` and `evidence_status` for each source entity in `context.json`. Cite the supporting source or note what you checked.

   | Status | Use for |
   | --- | --- |
   | `documentada` | Sourced information |
   | `inferencia/hipótesis` | An inference or assumption |
   | `desconocida` | Missing information |

3. Use the stated goals, requirements, and constraints to derive candidate architectural drivers and quality attributes. A driver is a requirement, scenario or constraint that changes the architecture. A business rule that only needs a check in the code is not a driver. The [ISO/IEC 25010 product quality model](iso-25010-2023.json) provides standard names. Keep project-specific attributes and distinguish stakeholder statements from the agent's interpretations.
4. Review the sources for each entity and scenario. Check the fields below one at a time. Cite the source for each answer. Ask only about gaps the sources leave open. A delegated Pohl sends questions through the coordinating session. Record the sources checked, the question and its impact.

   ### Field guide

   | Field | What to look for |
   | --- | --- |
   | `business_needs.description` | What happens today and what is needed. |
   | `business_goals.description` and `success_measure` | The result the business wants and how it will know it got there. |
   | `business_requirements.description` | The rule the system must meet. |
   | `architectural_context` | The system boundary, the technology in place and what the team can do. |
   | `constraints.description` and `mandatory` | The limit and whether it is mandatory. |
   | `source` | Who or what starts the situation. |
   | `stimulus` | What happens. |
   | `artifact` | The part of the system affected. |
   | `environment` | The conditions when it happens, such as peak load or a failure. |
   | `response` | What the system must do. |
   | `response_measure` | The value that shows the response was good enough. |
   | `acceptance_criteria` | The test result the client will accept. |

   If the client answers, record the information and cite the source in `provenance`. Set `evidence_status` to `documentada` for confirmed information. Continue at P9.

   Assess whether the missing information is critical (P6) only if the client does not answer. For a noncritical gap, you may proceed with a recorded assumption. Put the assumption in `assumption`, its risk in `risk`, and its effect on the decision in `impact`. Set the source record's `evidence_status` to `inferencia/hipótesis`. Work that depends on it stays provisional.
5. Mark compliance, regulatory, and standards requirements with `critical: true`. The same flag applies to business and stakeholder priorities and acceptable trade-offs between quality attributes. These records require explicit confirmation. If a critical gap remains open, record it in `missing_information` and ask the user to confirm it. Set the source record's `evidence_status` to `desconocida`. Block each scenario that depends on that gap. Defer the tactics, alternatives, and decisions that depend on those scenarios until the source is confirmed.

   In the KatalIArc practitioner survey (n = 12), respondents identified compliance or regulation (83%), business and stakeholder priorities (75%), and acceptable quality trade-offs (67%) as information that requires explicit validation.

6. Elicit quality scenarios using their stimulus, environment, and known context. Capture the response, response measure, and acceptance criteria. Record missing information, assumptions, and provenance. Give each referenced source record a stable `id`. Put those IDs in each scenario's `source_refs`. Each scenario gets its own `evidence_status` based on the evidence for that scenario.
7. The architect estimates difficulty. Use it only to guide the depth of T1 exploration. The client representative confirms scenario priorities. Ask for that confirmation and leave each priority pending/unknown until it is confirmed. Track mandatory constraints separately.
8. Group scenario IDs by quality attribute in the utility tree. Keep the canonical definitions and priorities only in `context.json`.
9. Send Toulmin the problem, context, and constraints. Include independent scenarios and references to blocked ones. Toulmin proposes tactics and explains the alternatives the kit generates.

Pohl does not propose tactics or alternatives.

## Toulmin design sequence

1. Select tactics (T1). Read `change_request` first when present. Address the note in `tactics.md`. Before proposing a design, ask about a similar case for each non-blocked scenario. In a terminal, `kataliarc toulmin design` asks before launching the agent unless `--no-ask` is set. If the first answer is blank or a standalone negative, the CLI records `not_elicited` with reason `not_seen` and moves to the next scenario. Otherwise, it asks about the solution and the observed outcome. It saves the outcome under `tacit_elicitation` in `.kataliarc/toulmin-input.json`.

   A complete account becomes a `ProjectExperience`. A blank or standalone negative answer to either follow-up makes the account `incomplete`. Continue with model knowledge, the tactic catalog and historical ADRs. Record relevant model knowledge as an `ExpertHeuristic`.

   Identify an `Obstacle` for each distinct cause that could keep the scenario from meeting its response measure. Write a `Countermeasure` for each response. Choose a strategy of `prevent`, `reduce` or `mitigate`. Refine each response into one or more `ArchitecturalPolicy` records. State what the solution must do without naming a tactic. Run `kataliarc toulmin match`. The kit compares each policy with the catalog tactic’s `mechanism` field and retrieves related ADRs. Resolve the redundancy warnings.

   Review tactics with Q1–Q4. Check the policy, scenario fit, constraints, and conditions and limitations in order. Apply only Q2–Q3 to ADR fragments. Record the first failure and reason. Generalize applicable decisions into evidence or derived tactics. Review derived tactics with Q1–Q4. Keep every tactic that passes for a policy. In `mechanism`, explain how each kept tactic would work in this system. Defer harm to other scenarios to T2.

2. Evaluate trade-offs (T2). Every tactic assigned to a policy needs `harms`. Use `[]` only after checking that it harms no scenario. The kit stops if the field is missing.

   Review each adapted tactic on its own. Give each harm a `scenario_id` and `reason`. The kit decides which tactics to discard.

   Run `kataliarc toulmin analyze`. The kit compares the highest relevance among scenarios covered through the tactic’s policies with the highest relevance among other scenarios the tactic harms. Mandatory ranks above A, M, B and pending. Difficulty has no effect. The kit always discards a tactic that harms a mandatory scenario. Otherwise it discards only when both ranks are known and the harmed rank is higher. It keeps the tactic when harm ranks lower, ranks tie or a rank is pending.

   Read `tradeoff-analysis.json`. It lists the discards and their reasons in `discarded_tactics`. The rules are `harms_mandatory_scenario` and `harms_more_relevant_scenario`. For IDs in `policies_without_tactics`, return to T1 to find or derive a replacement. The kit marks sensitivity and trade-off points only among surviving tactics. A sensitivity point identifies the sole tactic covering an obstacle. A trade-off point identifies a tactic that helps one scenario and harms another. Analysis leaves `tactics.json` unchanged.

3. Build alternatives (T3). Record clashes between tactics in `tactic_interactions`. Run `kataliarc toulmin assemble` with a current analysis. Repeat analysis after changing its inputs. A changed priority in `context.json` can make the analysis stale. The kit skips discarded tactics. It enumerates combinations in ID order with one tactic per policy that still has candidates. It resolves unmitigated pairwise clashes by mandatory status and recorded priority. A tie produces two variants. The kit discards a combination if both tactics in the clash serve mandatory scenarios.

   Assembly copies `discarded_tactics` into `tactics.json`. If a policy loses its last tactic, the kit continues with the rest and lists uncovered scenarios in `uncovered_scenario_ids`. The `tactic_discard` trade-off records `removed_tactic_id`. Its `positive_effects` identify protected scenarios. Its `negative_effects` identify uncovered scenarios. Mandatory scenarios must stay covered. If no tactic survives T2, assembly stops with code 2 and preserves the input file.

   Keep the generated order and membership. Preserve `priority_conflict`, `tradeoff_point` and `tactic_discard` trade-offs. Explain each alternative in `alternatives.md`. Answer questions 12–16 in order.
4. Construct arguments (T4). Each argument has a claim, grounds, warrant, backing, qualifier, and rebuttal. In backing, trace the scenario, obstacle, countermeasure, and policy. Include the match and its score, the tactic, and the tactic's mechanism. Cite kept ADR evidence by ID in backing or rebuttal according to its assessment. Name partly resolved obstacles in rebuttal. The score explains retrieval. The argument justifies applicability. Hand the alternatives and arguments to Walton.

## Walton evaluation

1. **W1 (KatalIArc).** Run `kataliarc walton questions`. The kit selects questions for each argument using rules S1–S5 from `.kataliarc/metamodel/walton-schemes.json`. It writes the ordered list to `.kataliarc/walton-questions.json`.
2. **W2 (Walton).** Copy the schemes to `evaluation.json` and answer every listed question in order. Cite the recorded evidence by its exact reference.

   | Answer | What to record |
   | --- | --- |
   | `SATISFIED` | An answer that supports the argument |
   | `DEFEATED` | Direct evidence |
   | `OPEN` | Missing information |
   | `MITIGATED` | A concrete mitigation |

3. **W3 (KatalIArc).** Run `kataliarc walton decide`. It takes the worst value for each argument, alternative/scenario pair, and alternative. The kit compares the alternatives that remain. It records a comparison trade-off when two alternatives each do better in a different scenario.

| Rule | Value from critical-question answers | Action |
| --- | --- | --- |
| R1 | Any `DEFEATED` answer yields `NO_CUMPLE`. | `DESCARTAR` |
| R2 | Otherwise, an `OPEN` answer yields `INCIERTO`. A scenario without an applicable argument also stays `INCIERTO`. | `POSPONER` |
| R3 | Otherwise, a `MITIGATED` answer yields `REQUIERE_AJUSTE`. | `MODIFICAR`, with the recorded mitigations |
| R4 | All questions are `SATISFIED`. | `CUMPLE` → `MANTENER` |

4. **W4 (KatalIArc).** Save the proposal as `PROPOSED`. The ADR contains the scheme answers and calculated outcomes. It also records trade-offs, mitigations, and open questions. The authorized decision maker reviews it and chooses whether to accept, reject, or request changes.

## Index the decision

Record approval before queuing the accepted ADR. The worker builds a retrieval projection with provenance metadata. It checks the stable index key for an existing upload. It reuses the remote resource or attaches the new projection to the configured vector store.

The worker checks processing status and records the remote IDs on success. Indexing moves from `PENDING` through `INDEXING` to `INDEXED` or `FAILED`. A retry uses the same stable key. Indexing failure preserves the accepted decision. Retrieval for current design excludes superseded versions.

## Feedback and stop conditions

- Read pending `change_request` feedback first. Toulmin responds in `tactics.md`. Pohl receives `missing_information` notes during elicitation. A request needs `--note`. Use `--cause` to record missing information, missing knowledge, a search gap or a failed feasibility search. The kit warns after two requests for the same stated cause on a single ADR.
- If no tactic satisfies a policy, report the search outcome for the catalog, historical ADRs and experience. Leave the feasibility question open.
- If all scenarios are blocked, stop before Toulmin. List the outstanding questions and their source IDs. Otherwise continue with the independent scenarios.
- Route design feedback to T1. Return to P3 for missing information or an unconfirmed priority.
- Send newly discovered requirements or changed assumptions back to Pohl during design or evaluation. Pohl reviews the sources, asks stakeholders when clarification is needed, and updates the scenarios.
- An unconfirmed critical record blocks scenarios that depend on it. Defer their design, evaluation, and decisions. Before resuming, return to Pohl to record the confirmation and update the affected scenarios.
- Skip a stage only if its inputs are already available and traceable. Record the basis for the skip.
