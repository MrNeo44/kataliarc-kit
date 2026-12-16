# KatalIArc architecture decision process

This document describes the process flow shared by the methodological skills. See [`process.mmd`](process.mmd) for its activity diagram. The domain vocabulary is in `domain.json`; see [`domain.mmd`](domain.mmd) for its entity diagram. The installed copies are `.kataliarc/metamodel/`. Follow the process as a sequence with feedback loops, not as a requirement to produce every entity in every project.

## Process rules

- The stakeholder provides context, needs, and constraints; the agent records their provenance.
- The agent identifies drivers, missing information, assumptions, and risks before proposing designs.
- Pohl checks the supplied project sources before routing an unresolved requirement question to the stakeholder. Record remaining gaps, assumptions, risks, and validation actions. Unconfirmed critical information blocks dependent scenarios. Work based on a noncritical assumption remains provisional.
- Priorities are confirmed by the client representative. A priority is distinct from whether a constraint is mandatory.
- Alternatives are compared against quality scenarios, constraints, and trade-offs. Review can send the work back for revision or validation.
- The outcome includes its rationale, drivers, alternatives, trade-offs, missing information, assumptions, risks, evidence, and limits. Preserve provisional status when confirmation or evidence is missing.

## Stages and skill ownership

| Stage | Owner | Work and domain concepts | Output / next step |
|---|---|---|---|
| Elicit and frame | Pohl | Gather `Stakeholder`, `BusinessProblem`, `BusinessGoal`, `BusinessRequirement`, `ArchitecturalContext`, and `ArchitecturalConstraint`; identify `ArchitecturalProblem`, `ArchitecturalDriver`, `QualityAttribute`, and measurable `QualityScenario`; mark unknowns and assumptions. | Update `.kataliarc/context.json` and `.kataliarc/context.md` and group scenario IDs in `.kataliarc/utility-tree.json`. Review the available sources and ask about gaps that still need stakeholder input. Hand scenarios and constraints to Toulmin when enough information is available. |
| Confirm priorities | Pohl with client representative | Organize scenarios by quality attribute using `UtilityTreeBranch`; obtain confirmation for importance/difficulty priorities. | Store scenario details and priority in `context.json`; store only IDs and attribute names in `utility-tree.json`; then hand confirmed scenarios to Toulmin. |
| Design and argue | Toulmin | Elicit tacit knowledge from the user, then state relevant model knowledge. Identify each `Obstacle` and propose alternative `ArchitecturalPolicy` hypotheses to remove it. Match tactics and historical ADRs by policy, review tactics with Q1–Q5, and generalize the historical decisions that pass Q2–Q4. Retain every `ArchitecturalTactic` that passes for a policy. Record `PatternTacticInteraction` and `TacticInteraction`, run `toulmin assemble`, and document each generated `ArchitecturalAlternative` and its `ArchitecturalArgument`. | Produce tactics, alternatives, trade-offs, and arguments for Walton. Historical knowledge informs but does not establish current applicability. |
| Select critical questions | KatalIArc | Apply rules S1–S5 to each applicable Toulmin argument for each alternative and non-blocked scenario. | `kataliarc walton questions` writes `.kataliarc/walton-questions.json`. |
| Answer critical questions | Walton | Answer every listed question in order using recorded evidence. | Write the argument assessments to `.kataliarc/evaluation.json`. |
| Calculate outcomes | KatalIArc | Consolidate the worst values by argument, scenario, and alternative. Apply R1–R4 and compare the alternatives that remain. | `kataliarc walton decide` records the calculated values, actions, and trade-offs. |
| Persist the ADR proposal | KatalIArc | Store the original arguments, scheme answers, values, rules, mitigations, open questions, and trade-offs. | The versioned ADR is `PROPOSED` for the authorized decision maker. |
| Approve or request changes | User / authorized decision maker | Review a specific ADR version and choose accept, reject, or request changes. | Acceptance is recorded with actor, version, and time. Revisions preserve the prior version. Rejection never triggers indexing. |
| Index accepted ADR | Detached KatalIArc worker | Queue indexing after durable approval, build a retrieval projection, and attach it to the configured vector store with provenance metadata without blocking the approval command. | Record `PENDING`, `INDEXING`, `INDEXED`, or `FAILED` separately from approval. An indexing failure leaves the ADR accepted and can be retried. Superseded records are excluded from current-decision retrieval. |

## Pohl elicitation sequence

1. Read the existing project context and the relevant source material supplied for the project. Identify the provenance of important statements and record any uncertainty about their origin.
2. Establish the business problem, goals, system boundary, team capabilities, technology environment, requirements, and constraints. For each source entity (`BusinessProblem`, `BusinessGoal`, `BusinessRequirement`, `ArchitecturalContext`, and `ArchitecturalConstraint`), record `provenance` and `evidence_status` in `context.json`. Cite the supporting source or note what you checked. Use `documentada` for sourced information, `inferencia/hipótesis` for an inference or assumption, and `desconocida` for missing information.
3. Derive candidate architectural drivers and quality attributes from the stated goals, requirements, and constraints. Use [the ISO/IEC 25010 product quality model](iso-25010-2023.json) as a reference for standard names, and preserve project-specific attributes. Keep stakeholder statements distinct from agent interpretations.
4. Before eliciting scenarios, resolve gaps when the supplied sources establish an answer and cite the source of each resolution. Ask the user a targeted question only about information that remains undocumented after reviewing those sources. When delegated, pass the question to the coordinating session. Record the sources checked, the open question, and its impact on design. If the user confirms the information, set its `evidence_status` to `documentada` and cite the confirmation in `provenance`. If confirmation is unavailable for a noncritical gap, you may proceed with an explicit assumption. Write the assumption in `assumption`, its risk in `risk`, and its impact on the decision in `impact`. Set the source record's `evidence_status` to `inferencia/hipótesis` and keep dependent work provisional.
5. Set `critical: true` on source records for compliance, regulatory, and standards requirements, business and stakeholder priorities, and acceptable trade-offs between quality attributes. These records require explicit confirmation. For an unresolved critical gap, record it in `missing_information`, ask the user to confirm it, and set the source record's `evidence_status` to `desconocida`. Block each scenario that depends on it. Defer tactics, alternatives, and decisions that depend on those scenarios until the source is confirmed.

   In the KatalIArc practitioner survey (n = 12), respondents identified compliance or regulation (83%), business and stakeholder priorities (75%), and acceptable quality trade-offs (67%) as information that requires explicit validation.

6. Elicit quality scenarios using stimulus, environment, response, response measure, acceptance criteria, and known context. Record missing information, assumptions, and provenance. Assign a stable `id` to each referenced source record and list those IDs in each scenario's `source_refs`. Set each scenario's `evidence_status` independently, using the evidence for that scenario.
7. Ask the client representative to confirm scenario priorities. Until confirmed, leave priority pending/unknown. Keep mandatory constraints separate from priority.
8. Group scenario IDs by quality attribute in the utility tree. The scenario definition and priority remain canonical in `context.json`; do not duplicate them in the tree.
9. Hand the problem, context, constraints, and confirmed or explicitly pending scenarios to Toulmin. Do not propose tactics or alternatives as part of Pohl's role.

## Toulmin design sequence

1. Consult relevant architectural knowledge (T1). For each non-blocked scenario, ask the user about prior experience, their solution, and the observed outcome before showing a proposal. In a terminal, `kataliarc toulmin design` asks these three questions before launching the agent unless `--no-ask` is set. It stores the outcome in `tacit_elicitation` in `.kataliarc/toulmin-input.json`. Record a complete account as `ProjectExperience`. When the user leaves any of the three questions unanswered, or no user can answer, record that tacit knowledge was not elicited. Then record relevant model knowledge as `ExpertHeuristic`. Identify an `Obstacle` for each distinct cause that could prevent the scenario from meeting its response measure. Write alternative `ArchitecturalPolicy` hypotheses for each obstacle. Run `kataliarc toulmin match` to match catalog tactics and historical ADRs by policy. Resolve redundancy warnings. Review tactic candidates with Q1–Q5, then review each retained ADR fragment with Q2–Q4. Generalize applicable historical decisions into evidence for catalog tactics or into derived tactics for user validation. Record the ADR assessments and keep every tactic that passes Q1–Q5 for a policy, with its support. Several tactics may satisfy the same policy.
2. Propose tactics (T2), from the catalog or derived from ADRs and elicited experience, and explain their mechanisms and interactions. Express every proposed design decision as a tactic.
3. Generate alternatives (T3) with `kataliarc toulmin assemble`. The kit builds every one-tactic-per-policy combination in ID order. For each unmitigated negative interaction it uses the best confirmed scenario priority per tactic, branches on a tie, and discards clashes between tactics that each serve a mandatory scenario. Keep the resulting order, memberships, and `priority_conflict` trade-offs. Account for each uncovered scenario in the trade-offs and keep mandatory scenarios covered. Answer questions 12–16 for each generated alternative in `alternatives.md`.
4. Construct arguments (T4) with claims, grounds, warrants, backing, qualifiers, and rebuttals. Trace the scenario, obstacle, policy, match and score, and tactic and its mechanism in backing. Cite kept ADR evidence by ID in backing or rebuttal according to its assessment. Name partly resolved obstacles in rebuttal. Use the score to explain retrieval and the argument to justify applicability. Hand the alternatives and arguments to Walton.

## Walton evaluation

1. **K1 (KatalIArc).** Run `kataliarc walton questions` to select critical questions per argument using rules S1–S5 from `.kataliarc/metamodel/walton-schemes.json`. The kit writes the ordered selection to `.kataliarc/walton-questions.json`.
2. **K2 (Walton).** Copy the selected schemes and answer every listed critical question in order in `evaluation.json`. Use `SATISFIED`, `DEFEATED` with direct evidence, `OPEN` for missing information, or `MITIGATED` with a concrete mitigation. Cite exact references to recorded evidence.
3. **K3 (KatalIArc).** Run `kataliarc walton decide` to compute the worst value for each argument, alternative/scenario pair, and alternative. Compare the alternatives that remain. Record a comparison trade-off when two alternatives each do better in a different scenario.

| Rule | Value from critical-question answers | Action |
| --- | --- | --- |
| R1 | Any `DEFEATED` answer yields `NO_CUMPLE`. | `DESCARTAR` |
| R2 | Otherwise, an `OPEN` answer yields `INCIERTO`. A scenario without an applicable argument also stays `INCIERTO`. | `POSPONER` |
| R3 | Otherwise, a `MITIGATED` answer yields `REQUIERE_AJUSTE`. | `MODIFICAR`, with the recorded mitigations |
| R4 | All questions are `SATISFIED`. | `CUMPLE` → `MANTENER` |

The kit writes the proposed ADR with the scheme answers, calculated outcomes, trade-offs, mitigations, and open questions. The authorized decision maker reviews the ADR and decides whether to accept, reject, or request changes.

## Feedback and stop conditions

- During design or evaluation, newly discovered requirements or changed assumptions return to Pohl for source review, stakeholder clarification when needed, and scenario updates.
- A scenario derived from an unconfirmed critical record is blocked. Defer design, evaluation, and decisions that depend on it. Return to Pohl to record the confirmation and update the affected scenarios before resuming that work.
- A process stage may be skipped only when its inputs are already available and traceable; record that basis.
