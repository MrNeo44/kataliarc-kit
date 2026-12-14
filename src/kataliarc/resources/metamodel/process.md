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
| Design and argue | Toulmin | Elicit tacit knowledge from the user, then state relevant model knowledge. Identify each `Obstacle` and propose alternative `ArchitecturalPolicy` hypotheses to remove it. Match tactics and historical ADRs by policy, review tactics with Q1–Q5, and apply Q2–Q4 to historical decisions before generalizing the kept ones. Choose one `ArchitecturalTactic` per retained policy. Use `ArchitecturalPattern` to bundle tactics. Explain `PatternTacticInteraction` and `TacticInteraction`, assemble `ArchitecturalAlternative`, and construct `ArchitecturalArgument`. | Produce tactics, alternatives, and arguments for Walton. Historical knowledge informs but does not establish current applicability. |
| Evaluate | Walton | Judge each complete alternative with C1–C6 against each in-scope scenario. Record evidence, assumptions, critical questions, and supported ATAM-inspired findings. | Write `.kataliarc/evaluation.json` and `.kataliarc/evaluation.md`. The CLI validates coverage and applies R1–R4 per alternative. Only `MODIFICAR` triggers a bounded Toulmin refinement. |
| Critically review | Walton | Apply the rubric's Walton schemes. Record evidence, objections, and their status. Revise affected judgments and dependencies with evidence and retain past judgments. | Refresh the evaluation and `.kataliarc/review.json` / `review.md`. The CLI recalculates R1–R4. Keep unresolved claims and human approval explicit. |
| Refine | Toulmin, requested by Walton | Revise only requested tactics, combinations, arguments, or evidence. Toulmin retains ownership of tactic selection and argument construction. | Bounded by `config.json` → `walton.max_iterations` (default 3, maximum 5); each cycle preserves prior assessment summaries and artifact-level observations. Exhausted requests remain unresolved. No automatic alternative acceptance. |
| Propose ADR | Walton | Integrate scenario assessments, critical questions, risks, sensitivities, trade-offs, and unresolved iteration requests into one proposal per independent decision. | KatalIArc persists versioned JSON and Markdown ADRs in `PROPOSED`; approval remains with the authorized decision maker. |
| Decide and recommend | Walton | Integrate the computed actions, reviewed evidence, concerns, trade-offs, and unresolved requests. | Present the differences among candidates kept for human decision. Retain the applied rule and evidence in the proposed ADR. |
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

1. Consult relevant architectural knowledge (T1). For each non-blocked scenario, ask the user about prior experience, their solution, and the observed outcome before showing a proposal. In a terminal, `kataliarc toulmin design` asks these three questions before launching the agent unless `--no-ask` is set. It stores the outcome in `tacit_elicitation` in `.kataliarc/toulmin-input.json`. Record a complete account as `ProjectExperience`. When the user leaves any of the three questions unanswered, or no user can answer, record that tacit knowledge was not elicited. Then record relevant model knowledge as `ExpertHeuristic`. Identify an `Obstacle` for each distinct cause that could prevent the scenario from meeting its response measure. Write alternative `ArchitecturalPolicy` hypotheses for each obstacle. Run `kataliarc toulmin match` to match catalog tactics and historical ADRs by policy. Resolve redundancy warnings. Review tactic candidates with Q1–Q5, then review each retained ADR fragment with Q2–Q4. Generalize applicable historical decisions into evidence for catalog tactics or into derived tactics for user validation. Record the ADR assessments before proposing tactics in T2.
2. Propose tactics (T2), from the catalog or derived from ADRs and elicited experience, and explain their mechanisms and interactions. Express every proposed design decision as a tactic.
3. Assemble coherent alternatives (T3) for the scenarios and constraints. Each alternative resolves every retained obstacle through a policy satisfied by a member tactic. Alternatives can choose different policies for the same obstacle.
4. Construct arguments (T4) with claims, grounds, warrants, backing, qualifiers, and rebuttals. Trace the scenario, obstacle, policy, match and score, and tactic and its mechanism in backing. Cite kept ADR evidence by ID in backing or rebuttal according to its assessment. Name partly resolved obstacles in rebuttal. Use the score to explain retrieval and the argument to justify applicability. Hand the alternatives and arguments to Walton.

## Walton evaluation and follow-up

Evaluate each complete alternative against the relevant scenarios. Retain the full tactic combination and assess its interactions. Record one judgment per criterion with its justification, evidence references, and assumptions. The CLI consolidates the judgments per alternative and records the first matching rule.

| Rule | Judgment | Action and follow-up |
|---|---|---|
| R1 | `NO_CUMPLE` requires a decisive blocker supported by direct evidence. Identify it in `impediment` and link it through `impediment_ref` to the assessed scenario or a mandatory constraint. | `DESCARTAR`. Preserve the confirmed blocker and its evidence. |
| R2 | `INCIERTO` applies when missing critical information or an unresolved objection prevents a justified judgment. | `POSPONER`. Record the open question and what would resolve it. |
| R3 | `REQUIERE_AJUSTE` covers a correctable deficiency, an incomplete combination, or a risk with a concrete mitigation. | `MODIFICAR`. Request a bounded refinement from Toulmin. |
| R4 | All six criteria are `CUMPLE`. Each is sufficiently justified to continue. | `MANTENER`. Keep the alternative available for human comparison. |

ATAM-inspired risks remain findings in the assessment. Experimental verification requires its own evidence. `kataliarc walton evaluate --finalize` validates recorded judgments and calculates the outcome locally. Critical review may revise the judgments with evidence. The ADR preserves the calculated rule, evidence, and open objections for the authorized decision maker.

## Feedback and stop conditions

- During design, evaluation, or review, newly discovered requirements or changed assumptions return to Pohl for source review, stakeholder clarification when needed, and scenario updates.
- A scenario derived from an unconfirmed critical record is blocked. Defer design, evaluation, and decisions that depend on it. Return to Pohl to record the confirmation and update the affected scenarios before resuming that work.
- A process stage may be skipped only when its inputs are already available and traceable; record that basis.
