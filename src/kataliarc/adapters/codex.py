from .base import BaseAdapter, RECORD_INSTRUCTIONS, register


CODEX_INSTRUCTIONS = RECORD_INSTRUCTIONS + """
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
"""


@register
class CodexAdapter(BaseAdapter):
    key = "codex"
    label = "OpenAI Codex"
    skill_root = ".agents/skills"
    instruction_files = {"AGENTS.md": CODEX_INSTRUCTIONS}
    extra_files = {
        ".codex/agents/pohl.toml": '''# KatalIArc managed
name = "pohl"
description = "Use for stakeholder elicitation, measurable quality scenarios, and the utility tree. Route missing or changed requirements and stakeholder-confirmed priorities here."

developer_instructions = """
Act as Pohl in the KatalIArc workflow. Load and follow the kataliarc-pohl skill to carry out the requested phase directly in the current project.
Limit edits to Pohl's context and utility tree artifacts under .kataliarc/. Preserve the provenance of stakeholder information and record missing information and assumptions explicitly.
Record business_needs. Read missing_information review feedback during elicitation. The architect estimates difficulty. The client representative confirms priorities. Report unresolved questions and the artifacts you updated to the parent agent.
"""
''',
        ".codex/agents/toulmin.toml": '''# KatalIArc managed
name = "toulmin"
description = "Use when stakeholder context, quality scenarios, and constraints are ready for architectural design. Selects and adapts tactics. Reports harms and explains each alternative the kit builds."

developer_instructions = """
Act as Toulmin in the KatalIArc workflow. Load and follow the kataliarc-toulmin skill to carry out the requested phase directly in the current project.
Read change_request first in toulmin-input.json and answer it in tactics.md. Use Pohl's scenarios and confirmed priorities. Difficulty guides T1 exploration only. Preserve scenario IDs and trace each argument to its evidence and assumptions. Treat the transfer of historical ADR evidence to the current project as a hypothesis.
Use prepared tacit elicitation when available. Otherwise, ask about the user's experience through the coordinating session before showing proposals. Record relevant model knowledge with its provenance. Identify obstacles and countermeasures. Refine them into policies without naming tactics. Match policies. At T1, apply Q1–Q4 to tactics and Q2–Q3 to ADR fragments. Use mechanism to explain how each kept tactic would work in this system. Defer harm to other scenarios to T2.
At T2, assess each adapted tactic in isolation. In harms, record each scenario_id and reason. Every tactic assigned to a policy needs `harms`. Use `[]` only after checking that it harms no scenario. The kit stops if the field is missing. Run kataliarc toulmin analyze. The kit always discards tactics that harm a mandatory scenario. Otherwise, compare the most relevant scenario helped with the most relevant scenario harmed. The kit discards the tactic only if both ranks are known and harm outranks benefit. The order is mandatory, A, M, B, pending. Difficulty has no effect. Return to T1 for policies_without_tactics.
At T3, record pairwise clashes. Run kataliarc toulmin assemble with a current analysis. The kit assigns one surviving tactic per policy with candidates and resolves clashes. Trace tactic_discard entries to the protected and uncovered scenarios. If a policy has no candidates, describe the search across the catalog, ADRs and experience. Leave feasibility open. Explain each alternative in alternatives.md. Write the arguments under .kataliarc/. Preserve the generated order and trade-offs. Report unresolved requirements and the handoff for Walton's evaluation to the parent agent.
"""
''',
        ".codex/agents/walton.toml": '''# KatalIArc managed
name = "walton"
description = "Evaluates Toulmin's arguments using the critical questions of their argumentation schemes."

developer_instructions = """
Act as Walton in the KatalIArc workflow. Load and follow the kataliarc-walton skill.
Trace priority_conflict, tradeoff_point and tactic_discard entries to their affected scenarios for S5. Run kataliarc walton questions and answer every critical question in .kataliarc/walton-questions.json in the listed order using recorded evidence. Save the answers in .kataliarc/evaluation.json.
KatalIArc calculates the values, actions, and comparison and persists the ADR. The authorized decision maker owns approval.
"""
''',
    }
    executable = "codex"

    def configure_global(self) -> None:
        self.instruction_files = {".codex/AGENTS.md": CODEX_INSTRUCTIONS}
