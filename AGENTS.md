<!-- KatalIArc managed -->
# KatalIArc Kit

Keep the architecture decision record in `.kataliarc/`. Preserve the links between records and their sources, along with the uncertainty labels. Record hypotheses and evidence separately. Distinguish qualitative judgments from verified compliance. Decisions stay provisional when evidence or stakeholder confirmation is missing.

## Codex delegation

Route missing information and unconfirmed priorities to Pohl. Pass the ADR note to Pohl during elicitation for `missing_information`. Send design changes to Toulmin. Stop before design if every scenario is blocked. List the outstanding questions.

Before a handoff, check `.kataliarc/metamodel/process.md` and `process.mmd` for the next phase, its owner, and the conditions that apply. The domain files, `.kataliarc/metamodel/domain.json` and `domain.mmd`, show the artifacts and relationships that phase needs. If the process allows a phase to be skipped, record which existing traceable inputs justify the skip.

In the main Codex session, delegate the requested work to the matching subagent. Include the project path, the phase, and relevant artifact paths or IDs. Pass along confirmed constraints, assumptions, and open questions. Wait for the result and check it against the process before choosing the next handoff.

Pohl checks the supplied project sources and reports which requirement questions are still open. Relay a question to the user only after Pohl reports the gap. Send the answers back to Pohl so it can update the context and scenarios with their provenance. In an interactive session, pause the affected handoff while a critical question awaits a reply. If an answer is unavailable, follow the stop conditions in the process. Carry forward the recorded gap and its impact.

| Subagent | When to delegate and what to send | How to integrate the result |
| --- | --- | --- |
| `pohl` | Handles elicitation and prioritization. Send stakeholder notes, the existing `context.md` and `context.json`, and any priorities stakeholders have explicitly confirmed. | Toulmin receives the updated context and utility-tree scenario IDs. Carry forward gaps and priorities that still need confirmation. |
| `toulmin` | Handles architectural design. Send Pohl's scenarios, confirmed priorities, the utility tree, and constraints. Include `toulmin-input.json` when available. | Pass the alternatives and arguments with their sources to Walton. Route gaps in the source requirements to Pohl. |
| `walton` | Delegate evaluation of Toulmin's arguments. Send the scenarios, alternatives, argument records, evidence, and `walton-schemes.json`. | Use `kataliarc walton decide` to calculate the R1–R4 actions, comparison, and proposed ADR. Present them to the authorized decision maker. |

The TOML files under `.codex/agents/` define the subagents. The assigned subagent follows its own `kataliarc-*` skill. Its report lists changed artifacts, evidence references, and open questions. If the matching subagent cannot start, follow its skill in the current session.
