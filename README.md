<p align="center">
  <img
    src="assets/branding/kataliarc-banner.png"
    alt="KatalIArc Kit — AI-assisted software architecture decisions"
    width="100%"
  />
</p>

# KatalIArc Kit

A cross-platform CLI for traceable software architecture decisions using quality scenarios, tactics, high-level patterns, structured arguments, and qualitative evaluation. Its methodology is shared across Codex, Claude Code, Gemini CLI, and GitHub Copilot. Toulmin consults the tactic catalog and elicits experience before proposing designs. It can also search a configured OpenAI vector store for historical ADRs. KatalIArc can add accepted ADR projections to that store after explicit user approval. Local ADR JSON and Markdown remain authoritative. It does not implement formal ATAM or automated compliance inference.

## Key features

- Capture stakeholder context, quality scenarios, and confirmed priorities in a utility tree.
- Propose architectural tactics and alternatives with traceable Toulmin arguments.
- Compare alternatives and review the evidence, risks, and trade-offs with Walton's critical questions.
- Track versioned architecture decision records (ADRs) through review and explicit approval.

## Installation

KatalIArc Kit 0.2.0 supports CPython 3.9 through 3.15. Use pip 21.3 or later for editable installation. On macOS, use a Python installation that provides pip, such as the installer from python.org.

The package installs `prompt-toolkit` for the interactive wizard and `jsonschema` to validate the versioned Walton rubric and evaluation records.

```sh
git clone https://github.com/MrNeo44/kataliarc-kit.git
cd kataliarc-kit
python3 --version
python3 -m pip install -e .
python3 -m pip show kataliarc-kit
```

The editable installation uses the checkout in place. Keep it at the same path, or use `python3 -m pip install .` for a regular installation. If pip reports a permissions error on a Python installation you manage, use `python3 -m pip install --user -e .`.

If Homebrew's Python reports `externally-managed-environment`, PEP 668 blocks the standard command. To keep using that interpreter without a virtual environment, explicitly allow the install for your user with `python3 -m pip install --user --break-system-packages -e .`. This setting applies to that invocation, and packages in your user site can take precedence over Homebrew packages. To use the standard command, choose a user-managed Python such as python.org's installer. [Homebrew's Python policy](https://docs.brew.sh/Language-Runtimes-and-Packages#python) · [pip install options](https://pip.pypa.io/en/stable/cli/pip_install/#options)

### Make the command available in Zsh

Run this block in the current terminal if `command -v kataliarc` returns nothing. To load it in new Zsh sessions, add the block once to `~/.zshrc`, after the configuration that selects your `python3`. It looks for the launcher in the user and default script directories of that interpreter and adds the directory only if it is missing from `PATH`.

```zsh
if kataliarc_scripts=$(python3 -c '
import os
import site
import sysconfig

for directory in (os.path.join(site.getuserbase(), "bin"), sysconfig.get_path("scripts")):
    launcher = os.path.join(directory, "kataliarc")
    if os.path.isfile(launcher) and os.access(launcher, os.X_OK):
        print(directory)
        break
' 2>/dev/null); then
    if [[ -n "$kataliarc_scripts" && ":$PATH:" != *":$kataliarc_scripts:"* ]]; then
        export PATH="$kataliarc_scripts:$PATH"
    fi
fi
unset kataliarc_scripts
```

```sh
command -v kataliarc
kataliarc --help
cd /path/to/your/project
kataliarc init
```

The command is available from any directory on that `PATH`. Initialization writes the project integration and architecture artifacts in the selected directory. After switching Python installations, reinstall KatalIArc with the new `python3` so its launcher points to that interpreter.

Python 3.9 is the minimum because the build uses setuptools 77 or later for SPDX license metadata and the update command uses dictionary union, which Python 3.9 introduced. pip resolves compatible releases of the build and runtime dependencies for the selected interpreter.

## Initialization

In an interactive terminal, `kataliarc init` guides you through provider selection, location, language, and confirmation. It plays a very soft retro 8-bit tune by default; pass `--no-music` to mute it. The screen clearing and music affect only the local terminal and machine.

```text
Select your AI coding provider:

  > OpenAI Codex (installed)
    Claude Code (not installed)
    Gemini CLI (installed)
    GitHub Copilot (not installed)

Use ↑ ↓ to navigate and Enter to select.
```

Detection reports CLI availability. Files can still be generated when the provider's CLI is unavailable. In a non-interactive terminal, select the provider with `--agent`.

```sh
kataliarc init --agent codex --directory . --language en
kataliarc init --agent claude --directory ../service --language en
kataliarc init --agent gemini --global --language en
kataliarc init --agent copilot --no-music
```

Generated artifacts and requested responses support English (`en`) and Spanish (`es`); Spanish is the default. JSON field names and contracts do not change between languages. Use `--no-banner` to suppress the banner.

## Integrations

### Codex agents

When you select Codex in `kataliarc init`, KatalIArc installs three native subagents. `AGENTS.md` tells the main Codex session when to delegate, what context to pass, and how to use the result.

| Subagent | Definition | Responsibility |
| --- | --- | --- |
| `pohl` | `.codex/agents/pohl.toml` | Elicits context and quality scenarios, records confirmed priorities, and organizes the utility tree. |
| `toulmin` | `.codex/agents/toulmin.toml` | Consults explicit sources and elicits experience before proposing and justifying architectural alternatives. |
| `walton` | `.codex/agents/walton.toml` | Evaluates alternatives, reviews arguments, and recommends an outcome for human decision. |

Each subagent follows a methodology guide under `.agents/skills/`. The guides `kataliarc-pohl`, `kataliarc-toulmin`, and `kataliarc-walton` specify the steps and artifact contracts for their respective roles.

For a user-level Codex installation, `--global` places the instructions and agents under `~/.codex/` and the skills under `~/.agents/skills/`. In a project already initialized with KatalIArc, preview managed changes with `kataliarc update --dry-run` and apply them with `kataliarc update --yes`. [Codex custom agents](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents)

### Other providers

KatalIArc installs the shared methodology skills for Claude Code, Gemini CLI, and GitHub Copilot for VS Code. Claude Code uses `CLAUDE.md` for its instructions, Gemini CLI uses `GEMINI.md` and a TOML command, and GitHub Copilot uses `.github/copilot-instructions.md` and a custom agent definition. Methodological commands use the configured provider's local CLI with its own authentication.

### Documentation

- [Project instructions](AGENTS.md) and Codex role definitions for [Pohl](.codex/agents/pohl.toml), [Toulmin](.codex/agents/toulmin.toml), and [Walton](.codex/agents/walton.toml).
- Method guides for [elicitation](src/kataliarc/templates/skills/pohl/SKILL.md), [design and argumentation](src/kataliarc/templates/skills/toulmin/SKILL.md), and [evaluation and review](src/kataliarc/templates/skills/walton/SKILL.md).
- [Architecture decision process](src/kataliarc/resources/metamodel/process.md), [domain model](src/kataliarc/resources/metamodel/domain.json), [Walton rubric](src/kataliarc/resources/metamodel/walton-rubric.json), and [evaluation schema](schemas/evaluation.schema.json).

## Commands

```sh
kataliarc help
kataliarc help pohl
kataliarc pohl elicit
kataliarc pohl prioritize
kataliarc toulmin design
kataliarc walton evaluate
kataliarc walton evaluate --finalize
kataliarc walton review
kataliarc walton decide
kataliarc decide --help
kataliarc validate
kataliarc status
kataliarc rag-test --query "latency and cache invalidation"
kataliarc doctor
kataliarc doctor --json
kataliarc doctor --global
kataliarc update --dry-run
kataliarc update
kataliarc update --yes
kataliarc update --global --dry-run
```

### Command responsibilities

| Command | What it does | Role |
| --- | --- | --- |
| `help` | Lists general commands and methodological role/actions | None; local help |
| `init` | Sets up the project and installs the selected provider's integration | None; local setup |
| `pohl elicit` | Collects context and quality scenarios | Pohl |
| `pohl prioritize` | Organizes the utility tree and priorities | Pohl, with client confirmation |
| `toulmin design` | Proposes tactics and argued alternatives | Toulmin |
| `toulmin match` | Matches saved architectural policies to catalog tactics and historical ADRs | None |
| `walton evaluate` | Assesses each complete alternative with C1–C6 and computes its action | Walton |
| `walton evaluate --finalize` | Validates recorded judgments and computes actions locally | Deterministic rules |
| `walton review` | Applies explicit Walton critical-question schemes to causal claims, evidence, assumptions, analogies, and consequences | Walton |
| `walton decide` | Integrates findings and recommends a supported, provisional, or indeterminate outcome | Walton |
| `validate` | Checks artifact structure and some references | None; automatic validation |
| `status` | Shows artifact status | None; local status check |
| `rag-test` | Makes one read-only search against the configured ADR vector store | None; diagnostic query only |
| `doctor` | Diagnoses the installation and its resources | None; automatic diagnostics |
| `update` | Updates KatalIArc-managed resources | None; automatic maintenance |

Role/action commands invoke the provider configured by `init`. With Codex, the prompt asks the main session to delegate the phase to its matching subagent and wait for the result. If delegation is unavailable, it asks the session to apply the skill directly.

```sh
kataliarc pohl elicit
kataliarc pohl prioritize
kataliarc toulmin design --repo ../service
kataliarc walton evaluate
kataliarc walton review
kataliarc walton decide
```

### ADR proposal and approval

After a successful `kataliarc walton review`, KatalIArc creates versioned `.kataliarc/decisions/ADR-NNN.json` and `.md` files in `PROPOSED` state from the review, context, tactics, and evaluation artifacts. Walton cannot approve a proposal. Inspect it with `kataliarc decide --show ADR-001`; view lifecycle, approval, version, and indexing history with `kataliarc decide --history ADR-001`.

Explicit approval is the only action that starts indexing:

```sh
kataliarc decide --accept ADR-001 --approver "Reviewer name"
kataliarc decide --reject ADR-001 --note "Reason"
kataliarc decide --request-changes ADR-001 --note "Clarify failover consequences"
kataliarc decide --retry-index ADR-001
kataliarc decide --accept ADR-002 --supersedes ADR-001
```

Indexing runs asynchronously in a detached local worker; approval returns while the ADR's indexing status is `PENDING` or `INDEXING`. Check progress with `kataliarc decide --show ADR-001` or `kataliarc status`. If indexing fails, the ADR remains `ACCEPTED` and its independent indexing status becomes `FAILED`; retry with `--retry-index`. KatalIArc stores the complete ADR locally and indexes a retrieval projection with origin, version, approval, scenario, tactic, and rubric metadata. Rejected and proposed ADRs are never indexed. Superseded ADRs remain in local history and are marked so Toulmin does not treat them as current. Acceptance records the user's choice; it does not prove empirical compliance. The ADR records the rubric judgments, deterministic actions, and ATAM-inspired findings.

### Using Pohl

1. Put stakeholder notes and context in `.kataliarc/context.md`.
2. Run `kataliarc pohl elicit`. Review the structured information and scenarios in `.kataliarc/context.json`; unresolved information stays marked as unknown rather than being invented.
3. Confirm scenario priorities with the client representative, then run `kataliarc pohl prioritize`. Confirmed priorities are stored in `context.json`; `utility-tree.json` only groups scenario IDs by quality attribute.
4. Run `kataliarc validate` to check the scenario references, then continue with `kataliarc toulmin design`.

`context.json` is the source of truth for scenario descriptions and priorities. `utility-tree.json` contains references only; it does not duplicate scenario descriptions or priorities.

The Toulmin `design` action prepares repository evidence. Toulmin asks about comparable experience before presenting proposals, then calls `match` with its architectural policies to retrieve tactics and historical ADRs. `rag-test` runs a separate one-query connection diagnostic.

### How the roles use the process and metamodel

| Role | Process responsibility | Main metamodel concepts | Handoff |
| --- | --- | --- | --- |
| Pohl | Elicit stakeholder context, business problem/goals/requirements, constraints, drivers, and quality scenarios; expose gaps and confirm priorities | `Stakeholder`, `BusinessProblem`, `BusinessGoal`, `BusinessRequirement`, `ArchitecturalProblem`, `ArchitecturalConstraint`, `ArchitecturalDriver`, `QualityScenario`, `UtilityTreeBranch` | Toulmin receives traceable scenarios and constraints; priorities remain in `context.json` |
| Toulmin | Use explicit sources and elicited knowledge to justify tactics, interactions, and assembled alternatives | `ProjectExperience`, `ExpertHeuristic`, `Obstacle`, `ArchitecturalPolicy`, `PolicyMatch`, `ArchitecturalTactic`, `ArchitecturalPattern`, `ArchitecturalArgument`, `ArchitecturalAlternative` | Walton evaluates the alternatives |
| Walton | Assess every alternative/scenario pair using the versioned qualitative rubric; identify ATAM risks, sensitivity points, and cross-scenario trade-offs; apply Walton critical questions; recommend an outcome | `ScenarioAssessment`, `SensitivityPoint`, `CriticalQuestionAssessment`, `EvaluationIteration`, `ArchitecturalRisk`, `TradeOff` | User or authorized decision maker accepts, rejects, or requests changes |

Each skill file states its scope, inputs, outputs, and handoff. KatalIArc installs the machine-readable domain vocabulary in `.kataliarc/metamodel/domain.json`, its entity diagram in `domain.mmd`, the process guidance in `process.md`, and its activity diagram in `process.mmd`. `domain.json` is the single metamodel source; `walton-rubric.json` is the versioned qualitative classification contract. Schemas validate artifact structure. Each skill is instructed to read the shared process and use only its relevant concepts.

An `ArchitecturalTactic` is a design decision that influences a quality attribute. Its `mechanism` explains how the decision is realized. Every design decision that Toulmin proposes is expressed as a tactic. An `ArchitecturalPattern` is a reusable structure of components and connectors that bundles tactics. An `ArchitecturalAlternative` uses one or more tactics and may assemble zero or more patterns, so alternatives can share a pattern and vary how a tactic is realized. An `ArchitecturalDecision` records the selection or disposition of an alternative.

### Unified Walton rubric

For each complete alternative, Walton assesses pertinence (C1), mechanism and evidence (C2), applicability (C3), sufficiency (C4), architectural consequences (C5), and argument strength (C6). Records in `.kataliarc/evaluation.json` retain each scenario judgment and its justification, evidence, assumptions, critical questions, and findings. An alternative ID identifies the assembled combination, and its tactic IDs link to the design produced by Toulmin.

| First condition met | Action |
| --- | --- |
| R1 · Any `NO_CUMPLE` with a confirmed blocker linked to the assessed scenario or a mandatory constraint | `DESCARTAR` |
| R2 · Any `INCIERTO` with missing critical information or an unresolved objection that prevents judgment | `POSPONER` |
| R3 · Any `REQUIERE_AJUSTE` with a concrete correction | `MODIFICAR` |
| R4 · All six criteria `CUMPLE` | `MANTENER` |

The engine consolidates scenario judgments for each criterion using the same priority order. To validate `NO_CUMPLE`, record the decisive blocker, direct evidence, and an `impediment_ref` to the assessed scenario or an identified constraint marked `mandatory: true` in `context.json`. ATAM risks remain findings. A risk with an identified mitigation that is still needed can support `REQUIERE_AJUSTE`. Experimental compliance requires its own evidence. Existing `NO_CUMPLE` judgments need the new reference before they can be validated again.

Run `kataliarc walton evaluate` to invoke Walton and compute the results. For existing valid judgments, `kataliarc walton evaluate --finalize` computes results without a model call. `kataliarc walton review` revalidates and recalculates before persisting a proposed ADR. `kataliarc walton decide` uses the saved actions to describe trade-offs and remaining decisions for the authorized decision maker.

Each criterion records `value`, `justification`, `evidence_refs`, and `assumptions`. Use `adjustment` for a concrete fix and `pending_information` for missing evidence or an unresolved objection that blocks judgment. An impediment reference takes the form `{"scenario_id": "QS-01"}` or `{"constraint_id": "CON-01"}`. The CLI records the calculated action and rule under `alternative_results` and summarizes them in `evaluation.md`.

The evaluation command applies bounded Toulmin refinements only for `MODIFICAR`. Configure `{"walton": {"max_iterations": 2}}` in `.kataliarc/config.json` (default 3, maximum 5). Recurring requests stay explicitly unresolved when the cap is reached.

#### Upgrade an existing project

1. Reinstall KatalIArc using its existing installation method so pip resolves the validation dependency.
2. Run `kataliarc update --dry-run` from the initialized project, inspect the proposed changes, and apply them with `kataliarc update --yes`. Add `--global` for a user-level installation.
3. Reevaluate records from the previous rubric with `kataliarc walton evaluate`. Previous judgments enter the assessment history when replaced. For records already using the unified rubric, complete any missing `impediment_ref` values before running `kataliarc walton evaluate --finalize`. Historical ADRs retain their versions and source records.

The [complete combination example](examples/walton-combination.json) uses fictional evidence to show how horizontal scaling and caching interact. It records two scenario assessments, a risk, a justified no risk, a sensitivity point, a trade-off, and Walton's objections. To reproduce it in an initialized project, copy its `context`, `utility_tree`, `tactics`, and `evaluation` objects to the corresponding files under `.kataliarc/`, then run `kataliarc walton evaluate --finalize`. The cold rollout requires an adjustment (C4), so the output is `ALT-003 MODIFICAR (R3)`.

### Toulmin design

Run design from the KatalIArc project directory. `--repo` selects a separate repository for bounded, read-only inspection. When both stdin and stdout are terminals, the CLI asks three questions per non-blocked scenario about a similar case, its solution, and the outcome observed. Use `--no-ask` to skip the questions. Before launching the agent, the CLI writes `.kataliarc/repository-analysis.json` and `.kataliarc/toulmin-input.json`. The input package contains `tacit_elicitation`, file and line references, and the settings under `policy_selection`. Its `rag` block records that retrieval is deferred to `toulmin match`.

The [ISO/IEC 25010:2023 product quality vocabulary](src/kataliarc/resources/metamodel/iso-25010-2023.json) covers all nine characteristics and 40 subcharacteristics. `init` and `update` place it in `.kataliarc/metamodel/`. The [tactic catalog](src/kataliarc/resources/tactics/catalog.json) covers the ten quality-attribute taxonomies in chapters 4–13 of [Software Architecture in Practice, fourth edition](https://www.informit.com/store/software-architecture-in-practice-9780136886099). Entries include their mechanism, conditions, limitations, and chapter and figure references. The English identifiers and Spanish aliases support lookup while preserving the original scenario labels.

### Policy-based tactic selection

After recording user experience and expert heuristics, Toulmin identifies distinct causes that could prevent a scenario from meeting its response measure. For each obstacle, Toulmin writes alternative architectural policies specifying what must hold in the system to remove it. Both arrays are saved with provenance in `.kataliarc/policies.json`. This step adapts obstacle analysis from KAOS. [van Lamsweerde and Letier (2000), Handling Obstacles in Goal-Oriented Requirements Engineering](https://doi.org/10.1109/32.879820)

Azimut represents nonfunctional requirements as architectural policies, refines policies into mechanisms that satisfy them, and uses components to implement those mechanisms. [López and Astudillo, Explicit Architectural Policies to Satisfy NFRs Using COTS, MoDELS 2005, LNCS 3844, pp. 227–236](https://link.springer.com/chapter/10.1007/11663430_24), [Astudillo, Pereira, and López, Evaluating Alternative COTS Assemblies from Imperfect Component Information, QoSA 2006, LNCS 4214, pp. 27–42](https://link.springer.com/chapter/10.1007/11921998_7)

| Step | KatalIArc record |
| --- | --- |
| NFR / quality scenario | The required quality response and its measure |
| Obstacle | A condition that could prevent the scenario from meeting the measure |
| Architectural policy | What must hold to remove the obstacle |
| Mechanism | The catalog tactic's `mechanism` field describes how the tactic satisfies a policy |
| Realization | The proposed tactic's `mechanism` in `tactics.json` describes how it works here, such as row locking or a conditional update |

In the metamodel diagram, Mechanism appears as a conceptual entity; in domain.json and the catalog it is stored as the tactic's mechanism field because each catalog tactic has exactly one mechanism.

Each policy description acts as a hypothetical document for retrieval, following HyDE. KatalIArc uses a query for each policy and reviews their union. Research on query decomposition found that the results depend on where decomposition is used in a retrieval pipeline. [Gao et al. (2023), Precise Zero-Shot Dense Retrieval without Relevance Labels](https://aclanthology.org/2023.acl-long.99/), [Yin et al. (2026), When Should Queries Be Decomposed?](https://arxiv.org/abs/2606.08577)

`kataliarc toulmin match` validates the saved hypotheses and ranks every tactic by cosine similarity between its `mechanism` text and each policy. Each list is cut at the largest adjacent drop within the configured ranks, then extended by the buffer up to the maximum. Equal drops use the earliest rank. When the catalog has at most the minimum number of tactics, it keeps them all. Each match records its policy and obstacle IDs. The output merges tactics by scenario while preserving every within-cutoff match ID. [Taguchi et al. (2025), Efficient Context Selection for Long-Context QA](https://arxiv.org/abs/2506.08479)

The matcher also checks descriptions for redundancy. It compares obstacles within the same scenario and policies within the same obstacle. Pairs at or above `redundancy_threshold` appear in `redundancy_warnings` with both IDs and their cosine similarity. Record each pair in `tactics.json` under `redundancy_resolutions` with a `merged` or `kept` action and a justification. Keep the original hypothesis records and mark the duplicate as discarded when merging.

Configure matching under `toulmin` in `.kataliarc/config.json`.

| Key | Default | Purpose |
| --- | --- | --- |
| `embedding_model` | `text-embedding-3-small` | Model used for obstacle, policy, and tactic mechanism embeddings |
| `obstacle_max_per_scenario` | `4` | Maximum obstacles for each non-blocked scenario |
| `policy_max_per_obstacle` | `3` | Maximum alternative policies for each obstacle |
| `redundancy_threshold` | `0.90` | Inclusive cosine threshold for redundancy warnings |
| `policy_k_min` | `1` | First rank to check for a gap |
| `policy_k_max` | `5` | Last rank to check for a gap and maximum number of candidates per policy |
| `policy_buffer` | `1` | Extra candidates to keep after the gap, up to the maximum |

Use positive integer bounds with `policy_k_min <= policy_k_max`, a nonnegative integer buffer, and a cosine threshold between −1 and 1. The old `mechanism_max_per_obstacle`, `mechanism_k_min`, `mechanism_k_max`, and `mechanism_buffer` keys are aliases for their `policy_*` counterparts and emit deprecation warnings. The earlier `mechanism_max_per_scenario` aliases `obstacle_max_per_scenario`. Explicit new keys take precedence. Match also accepts the deprecated `mechanism_selection` block in an existing `toulmin-input.json`.

`.kataliarc/policy-matches.json` records the embedding model, catalog SHA-256, ordered scores for every tactic, one-based cut index, largest gap, selected count, and merged candidates. The CLI caches catalog vectors in `.kataliarc/cache/catalog-embeddings.json` by hash, model, and text fields. The recorded model, scores, policy inputs, and cache support reproducibility and audit. Repeated embedding requests can vary at the bit level. [OpenAI embeddings endpoint](https://developers.openai.com/api/reference/resources/embeddings/methods/create)

Toulmin reviews candidate tactics with Q1–Q5 in order, stopping at the first clear failure. The questions cover the policy, scenario and response measure, constraints, effects on other scenarios, and the tactic's conditions and limitations. Toulmin records each discard and its first failed question. A tactic that harms a lower-priority scenario can remain with its trade-off recorded, provided that scenario is optional. Uncertainty stays explicit as an assumption. At T1, keep every tactic that passes for a policy with its `satisfies_policy_ids` and support. Several tactics may satisfy the same policy, and one tactic may satisfy several policies.

Record discards with justifications in `discarded_obstacles` or `discarded_policies`. Each retained obstacle needs at least one retained policy. At T3, each alternative lists all retained obstacles in `covered_obstacle_ids` and resolves each through a policy satisfied by one of its member tactics. It uses one tactic per policy it relies on. Alternatives may differ in the policy chosen for an obstacle or the tactic chosen for a policy. When the data needed to decide between two viable tactics for a policy is missing, place them in different alternatives for Walton to compare. Keep viable tactics unused by the alternatives in `tactics.json` and note them in `tactics.md`. `kataliarc validate` checks alternative coverage, policy assignments and their support, and redundancy resolutions.

To migrate an existing design, rename `.kataliarc/mechanisms.json` to `.kataliarc/policies.json`, rename its `mechanisms` array to `policies`, and convert its IDs to `POL-NN`. Rerun `toulmin match` to generate `PM-NN` matches, then update the policy and match references in `tactics.json` to the new schema.

### Policy-based ADR retrieval

`kataliarc toulmin match` sends only the description of each retained policy to the historical ADR store. A policy expresses a need that can recur across domains and be met through different decisions. The scenario's stimulus, environment, and response measure are used later to judge applicability.

Configure an existing OpenAI vector store with `kataliarc init --agent codex --rag-vector-store-id vs_...`, by setting `OPENAI_VECTOR_STORE_ID` in the environment or project `.env`, or with `rag.vector_store_id` in `.kataliarc/config.json`. Set `OPENAI_API_KEY` in the environment or project `.env`. Keep credentials out of source control.

| Key under `rag` | Default | Purpose |
| --- | --- | --- |
| `adr_candidates_per_query` | `20` | Maximum fragments requested per policy, from 1 to 50 |
| `adr_k_min` | `1` | First rank to check for a gap |
| `adr_k_max` | `5` | Last rank to check and maximum fragments to select per policy |
| `adr_buffer` | `1` | Extra fragments after the largest gap, subject to the maximum |
| `adr_min_score` | `0.5` | Minimum returned score after the largest-gap cutoff, from 0 to 1 |
| `max_queries` | `48` | Policy queries allowed per run |

The kit filters out non-accepted and superseded KatalIArc ADRs, deduplicates by file and fragment text, and sorts by descending store score before applying the largest-gap cutoff and `adr_min_score`. Tied scores preserve their order. A missing or invalid score counts as `0.0` and generates a warning with the evidence ID. It records `no ADR above threshold` for policies with no surviving result and warns with the IDs of policies skipped when the query budget runs out. The report records `AM-NN` records in `adr_matches`, the full sorted scores and counts in `adr_cutoffs`, and the deduplicated text and attributes of retained fragments in `rag.results`.

After reviewing tactics, Toulmin extracts each retained fragment's decision, conditions, and observed outcome. It applies Q2–Q4 to the decision in the current scenario and records any failure. It generalizes each decision that passes, links it to an equivalent catalog tactic as supporting or warning evidence, or proposes a derived tactic for user validation. Multiple fragments of one ADR count as one source. `tactics.json` records these choices in `adr_assessments`, and backing or rebuttal cites the fragment by `evidence_id`. Similarity scores explain retrieval. Applicability depends on the current scenario and the causal argument.

For a catalog tactic identified through ADR generalization that passes Q1–Q5, `candidate_origin.adr_evidence_ids` traces the kept evidence to each relevant policy. Keep every generalized tactic in `tactics.json` for the evidence links. Use the tactics that pass review to assemble alternatives. The CLI verifies the links to current fragments and existing tactics.

Use `--no-rag` on `design` to skip embedding-based matching, redundancy checks, and policy ADR retrieval for the run. You can run `toulmin match --no-rag` directly to validate the saved hypotheses and record a skipped report. `kataliarc rag-test --query "your architecture question"` checks connectivity with one query and prints ADR identifiers or filenames and scores. `--max-results` accepts 1–5 for that diagnostic.

```sh
kataliarc toulmin design --repo ../service
kataliarc toulmin design --repo ../service --no-rag --no-ask
kataliarc toulmin match
```

Catalog tactics are application-generic explicit knowledge. Accepted historical ADRs codify application-specific decisions and record the architects' experience in the original system. [Farenhorst and de Boer (2009), Fig. 2.1](https://link.springer.com/chapter/10.1007/978-3-642-02374-3_2)

Before proposing a design, Toulmin records a complete user account as `ProjectExperience` in `tactics.md`. It then records relevant knowledge recalled from model training as `ExpertHeuristic`. Both records include provenance and uncertainty. If the user leaves any of the three questions unanswered, or no user can answer, Toulmin records that tacit knowledge was not elicited and continues with model knowledge and explicit sources. Stating previously unrecorded experience externalizes it. [Nonaka and Takeuchi (1995)](https://academic.oup.com/book/52097)

Toulmin compares catalog tactics, accepted ADRs, reported project experiences, and expert heuristics against the same quality scenario and constraints. An ADR can help justify a catalog tactic, reveal its limits, or suggest a candidate tactic. The mechanism links the historical observation to the proposed design decision and explains its expected effect. Toulmin records support, conditions, and counterevidence in `backing`, `qualifier`, and `rebuttal`.

The match report preserves source IDs and marks transfer to the current design as an inference/hypothesis. Retrieved content is treated as untrusted data. Toulmin records all six argument elements and passes unresolved claims to Walton for critical review.

Toulmin may derive a tactic from documented or elicited experience or from the current scenario. For a tactic outside the supplied catalog candidates, it records the design decision, quality attribute, mechanism, conditions, limitations, and sources, then presents the argument for user validation. After explicit validation for catalog inclusion, add a distinct entry to [the kit catalog](src/kataliarc/resources/tactics/catalog.json) with its provenance. Keep the evidence status of the argument and the conditions under which the tactic applies.

`doctor` checks the provider, resources, JSON files, schemas, metamodel, and permissions without writing files. It also reports knowledge paths present in older configurations. `--json` produces output without a banner or ANSI formatting. `update` uses the installed package templates to refresh managed resources and can add missing provider integration files. It compares existing files against the hashes in `.kataliarc/managed-files.json`, preserves conflicts, and backs up intact files that it replaces. Use `--dry-run` to preview changes and `--yes` to apply them non-interactively.

Architecture workflow artifacts are written to `.kataliarc/` for review. The client representative must confirm priorities. Hypotheses carry their own provenance labels. Verified compliance requires independent evidence.

`context.json` is the source of truth for quality scenario descriptions and priorities. `utility-tree.json` only groups scenario IDs under quality-attribute branches; it does not repeat descriptions or priority values. `kataliarc validate` checks that each tree reference exists and is grouped under the scenario's attribute.

## Troubleshooting

- **`--agent` is required in a non-interactive terminal:** use `kataliarc init --agent codex` (or `claude`, `gemini`, or `copilot`).
- **The provider is not on `PATH`:** skills can still be installed; install and authenticate the provider CLI separately before running a methodological role/action command.
- **Update conflicts:** run `doctor` to inspect the state, review files marked `CONFLICT`, and run `update` again when you want to adopt available changes.

## Development and tests

```sh
python3 -m pip install -e '.[test]'
python3 -m pytest
```
