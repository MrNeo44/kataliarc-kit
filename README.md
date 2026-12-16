<p align="center">
  <img
    src="assets/branding/kataliarc-banner.png"
    alt="KatalIArc Kit for AI-assisted software architecture decisions"
    width="100%"
  />
</p>

# KatalIArc Kit

A cross-platform CLI for architects and engineers making software architecture decisions. The same method works with Codex, Claude Code, Gemini CLI, and GitHub Copilot.

## Key features

The kit records stakeholder context and confirmed priorities and groups quality scenarios in a utility tree. Toulmin's arguments document proposed tactics and alternatives for comparison with Walton's critical questions about evidence, risks, and trade-offs. Versioned architecture decision records (ADRs) track the decision through review and explicit approval.

## Installation

KatalIArc Kit 0.2.0 supports CPython 3.9 through 3.15. Editable installation requires pip 21.3 or later. On macOS, use a Python installation that includes pip, such as the installer from python.org.

The package installs `prompt-toolkit` for the interactive wizard. It uses `jsonschema` to validate versioned argumentation schemes and evaluation records. pip resolves compatible releases of the build and runtime dependencies for your Python version.

```sh
git clone https://github.com/MrNeo44/kataliarc-kit.git
cd kataliarc-kit
python3 --version
python3 -m pip install -e .
python3 -m pip show kataliarc-kit
```

An editable installation uses the checkout at its current path. Keep it there or run `python3 -m pip install .` for a regular installation. If pip reports a permissions error for a Python installation you manage, run `python3 -m pip install --user -e .`.

If Homebrew's Python reports `externally-managed-environment`, the standard install is blocked under [Homebrew's PEP 668 policy](https://docs.brew.sh/Language-Runtimes-and-Packages#python). To use that interpreter without a virtual environment, opt in for this install with `python3 -m pip install --user --break-system-packages -e .`. The [pip install override](https://pip.pypa.io/en/stable/cli/pip_install/#options) applies only to that invocation. Packages in your user site can take precedence over Homebrew packages. For the standard command, choose a Python installation you manage, such as python.org's installer.

### Make the command available in Zsh

If `command -v kataliarc` returns nothing, run this block in your current terminal. For new Zsh sessions, add it once to `~/.zshrc` after the configuration that selects your `python3`. The block checks that interpreter's user and default script directories for the launcher. It adds the launcher directory only if it is missing from `PATH`.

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

With the launcher directory on `PATH`, the command works from any directory. Initialization writes the integration files and architecture artifacts in the selected project directory. If you switch Python installations, reinstall KatalIArc with the new `python3` so the launcher points to that interpreter.

## Initialization

In an interactive terminal, `kataliarc init` asks you to choose a provider, location, and language and then confirm. The wizard plays a quiet retro 8-bit tune by default. Pass `--no-music` to mute it.

```text
Select your AI coding provider:

  > OpenAI Codex (installed)
    Claude Code (not installed)
    Gemini CLI (installed)
    GitHub Copilot (not installed)

Use ↑ ↓ to navigate and Enter to select.
```

The wizard shows which provider CLIs are available. Initialization can still generate files if a provider's CLI is missing. In a non-interactive terminal, choose the provider with `--agent`.

```sh
kataliarc init --agent codex --directory . --language en
kataliarc init --agent claude --directory ../service --language en
kataliarc init --agent gemini --global --language en
kataliarc init --agent copilot --no-music
```

You can generate artifacts and request responses in English (`en`) or Spanish (`es`). Spanish is the default. Both languages use the same JSON field names and contracts. Use `--no-banner` to hide the banner.

## Integrations

### Codex agents

When you select Codex in `kataliarc init`, KatalIArc installs three [native Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents). `AGENTS.md` tells the main session when to delegate. It also explains what context to pass and how to use the result.

| Subagent | Definition | Responsibility |
| --- | --- | --- |
| `pohl` | `.codex/agents/pohl.toml` | Elicits context and quality scenarios. Records confirmed priorities and organizes the utility tree. |
| `toulmin` | `.codex/agents/toulmin.toml` | Consults documented sources and elicits experience. Then proposes and justifies architectural alternatives. |
| `walton` | `.codex/agents/walton.toml` | Answers the critical questions the kit selects for Toulmin's arguments. |

The guides under `.agents/skills/` describe each role's steps and artifact contracts. Each subagent follows its own guide, either `kataliarc-pohl`, `kataliarc-toulmin`, or `kataliarc-walton`.

For a user-level Codex setup, `--global` puts instructions and agents under `~/.codex/` and skills under `~/.agents/skills/`. In an existing KatalIArc project, preview managed changes with `kataliarc update --dry-run`. Apply them with `kataliarc update --yes`.

### Other providers

The same skills are available for Claude Code, Gemini CLI, and GitHub Copilot for VS Code.

- Claude Code reads its instructions from `CLAUDE.md`.
- Gemini CLI uses `GEMINI.md` and a TOML command.
- GitHub Copilot uses `.github/copilot-instructions.md` and a custom agent definition.

The workflow commands run the CLI you configured for that provider. Authentication is handled by the provider's CLI.

### Documentation

- [Project instructions](AGENTS.md) and Codex role definitions for [Pohl](.codex/agents/pohl.toml), [Toulmin](.codex/agents/toulmin.toml), and [Walton](.codex/agents/walton.toml).
- Method guides for [elicitation](src/kataliarc/templates/skills/pohl/SKILL.md), [design and argumentation](src/kataliarc/templates/skills/toulmin/SKILL.md), and [critical-question evaluation](src/kataliarc/templates/skills/walton/SKILL.md).
- [Architecture decision process](src/kataliarc/resources/metamodel/process.md), [domain model](src/kataliarc/resources/metamodel/domain.json), [Walton schemes](src/kataliarc/resources/metamodel/walton-schemes.json), and [evaluation schema](schemas/evaluation.schema.json).

## Commands

```sh
kataliarc help
kataliarc help pohl
kataliarc pohl elicit
kataliarc pohl prioritize
kataliarc toulmin design
kataliarc walton questions
kataliarc walton evaluate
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
| `help` | Lists general commands and the actions for each role | Local help |
| `init` | Sets up the project and installs the selected provider's integration | Local setup |
| `pohl elicit` | Collects context and quality scenarios | Pohl |
| `pohl prioritize` | Organizes the utility tree and priorities | Pohl, with client confirmation |
| `toulmin design` | Proposes tactics and documents the generated alternatives | Toulmin |
| `toulmin match` | Matches saved architectural policies to catalog tactics and historical ADRs | None |
| `toulmin assemble` | Generates all policy-tactic combinations and resolves unmitigated clashes | Deterministic rules |
| `walton questions` | Selects critical questions per argument using rules S1–S5 | Deterministic rules |
| `walton evaluate` | Answers the selected critical questions with evidence | Walton |
| `walton decide` | Calculates values and R1–R4 actions, compares alternatives, and records the ADR | Deterministic rules |
| `validate` | Checks artifact structure and some references | Automatic validation |
| `status` | Shows artifact status | Local status check |
| `rag-test` | Makes one read-only search against the configured ADR vector store | Diagnostic query only |
| `doctor` | Diagnoses the installation and its resources | Automatic diagnostics |
| `update` | Updates KatalIArc-managed resources | Automatic maintenance |

The agent phases use the provider chosen in `init`. The Codex prompt tells the main session to delegate each phase to the subagent for that role and wait for the result. If delegation is unavailable, the main session follows the skill itself. Matching, assembly, question selection, and the Walton decision command run locally.

```sh
kataliarc pohl elicit
kataliarc pohl prioritize
kataliarc toulmin design --repo ../service
kataliarc walton evaluate
kataliarc walton decide
```

### ADR proposal and approval

The kit creates a versioned ADR after `kataliarc walton decide`. Its `.kataliarc/decisions/ADR-NNN.json` and `.md` files start in `PROPOSED` state. The authorized decision maker reviews the scheme answers and calculated outcomes. The review also covers open questions and trade-offs. Use `kataliarc decide --show ADR-001` to inspect the proposal. Its history is available with `kataliarc decide --history ADR-001`.

Only explicit approval starts indexing.

```sh
kataliarc decide --accept ADR-001 --approver "Reviewer name"
kataliarc decide --reject ADR-001 --note "Reason"
kataliarc decide --request-changes ADR-001 --note "Clarify failover consequences"
kataliarc decide --retry-index ADR-001
kataliarc decide --accept ADR-002 --supersedes ADR-001
```

A detached local worker indexes accepted ADRs. The approval command returns while indexing is `PENDING` or `INDEXING`. Check progress with `kataliarc decide --show ADR-001` or `kataliarc status`. If indexing fails, the ADR stays `ACCEPTED` while its indexing status becomes `FAILED`. Use `--retry-index` to try again.

The local ADR JSON and Markdown are the source of truth. With a configured OpenAI vector store, the kit can index a retrieval projection with origin, version, and approval metadata. The projection also carries scenario, tactic, and scheme version metadata. Proposed and rejected ADRs stay out of the index. Superseded ADRs stay in local history with a marker that tells Toulmin to exclude them from current decisions. Acceptance records the user's choice. Verified compliance requires its own evidence.

### Using Pohl

1. Put stakeholder notes and context in `.kataliarc/context.md`.
2. Run `kataliarc pohl elicit`. Review the structured information and scenarios in `.kataliarc/context.json`. Unresolved information stays marked as unknown.
3. Confirm scenario priorities with the client representative before running `kataliarc pohl prioritize`. Confirmed priorities go in `context.json`. The `utility-tree.json` file only groups scenario IDs by quality attribute.
4. Run `kataliarc validate` to check the scenario references, then continue with `kataliarc toulmin design`.

`context.json` is the source of truth for scenario descriptions and priorities. The tree holds references to those records.

The Toulmin `design` action prepares repository evidence. Before proposing a design, Toulmin asks about comparable experience. It then calls `match` with its policies to consult the tactic catalog and search for historical ADRs. The `rag-test` diagnostic checks the connection with a single query.

### How the roles use the process and metamodel

| Role | Process responsibility | Main metamodel concepts | Handoff |
| --- | --- | --- | --- |
| Pohl | Elicits stakeholder context, the business problem, goals, and requirements. Identifies constraints, drivers, and quality scenarios. Brings gaps to light and gets priorities confirmed. | `Stakeholder`, `BusinessProblem`, `BusinessGoal`<br>`BusinessRequirement`, `ArchitecturalProblem`, `ArchitecturalConstraint`<br>`ArchitecturalDriver`, `QualityScenario`, `UtilityTreeBranch` | Toulmin receives scenarios and constraints with their sources. Priorities stay in `context.json`. |
| Toulmin | Uses documented sources and elicited knowledge to justify tactics, interactions, and assembled alternatives. | `ProjectExperience`, `ExpertHeuristic`, `Obstacle`<br>`ArchitecturalPolicy`, `PolicyMatch`, `ArchitecturalTactic`<br>`ArchitecturalPattern`, `ArchitecturalArgument`, `ArchitecturalAlternative` | Walton evaluates the alternatives. |
| Walton | Answers the critical questions the kit selects for each applicable argument. | `ScenarioAssessment`, `ArgumentAssessment`<br>`ArgumentationScheme`, `CriticalQuestionAnswer` | The kit writes the R1–R4 outcomes, comparison, and proposed ADR for the decision maker. |

Each skill explains its scope, inputs, outputs, and handoff. Skills read the shared process and use only the concepts they need.

| Installed file | What it contains |
| --- | --- |
| `.kataliarc/metamodel/domain.json` | Machine-readable vocabulary |
| `domain.mmd` | Entity diagram |
| `process.md` | Process guidance |
| `process.mmd` | Activity diagram |
| `walton-schemes.json` | Argument patterns and critical questions |

Schemas validate the artifact structure. The kit uses qualitative evaluation. Formal ATAM and automated compliance inference are outside its scope.

An `ArchitecturalTactic` is a design decision that influences a quality attribute. Its `mechanism` explains how it works. Toulmin expresses every proposed design decision as a tactic. An `ArchitecturalPattern` bundles tactics into a reusable structure of components and connectors. An `ArchitecturalAlternative` uses one or more tactics and may assemble zero or more patterns. Alternatives can share a pattern and use different mechanisms for the same tactic. An `ArchitecturalDecision` records the selection or disposition of an alternative.

### Walton critical-question evaluation

Toulmin proposes and defends the design. For every alternative and non-blocked scenario, `kataliarc walton questions` applies rules S1–S5 to each applicable argument. It writes the scheme IDs and questions to `.kataliarc/walton-questions.json` in ID order. The catalog uses schemes from [Cañete-Valdeón, Ruiz-Cortés & Toro (2016)](https://idus.us.es/server/api/core/bitstreams/5f7b6708-78cb-43f3-8068-e537a8ef2d67/content) and [Walton, Reed & Macagno (2008)](https://doi.org/10.1017/CBO9780511802034) to select critical questions.

| Rule | Scheme | Applies when |
| --- | --- | --- |
| S1 | `tactic` | Always |
| S2 | `cause_to_effect` | Always |
| S3 | `expert_opinion` | The argument's backing cites an `HEU` record |
| S4 | `analogy` | The backing cites an `EXP` record or a retained historical ADR fragment |
| S5 | `compensation` | The alternative has a recorded trade-off |

During `kataliarc walton evaluate`, Walton runs the selection command first. It copies the selected schemes to `evaluation.json` and answers each question in order. Answers cite the exact evidence IDs from the project artifacts. A defeated answer requires a direct evidence reference. A mitigated answer includes the concrete mitigation.

`kataliarc walton decide` starts with the worst answer value for each argument. It then takes the worst argument value for each scenario and the worst scenario value for each alternative. A scenario without an applicable argument is uncertain.

| Answer in order of precedence | Value | Rule | Action |
| --- | --- | --- | --- |
| `DEFEATED` | `NO_CUMPLE` | R1 | `DESCARTAR` |
| `OPEN` | `INCIERTO` | R2 | `POSPONER` |
| `MITIGATED` | `REQUIERE_AJUSTE` | R3 | `MODIFICAR`, with its mitigations |
| All answers `SATISFIED` | `CUMPLE` | R4 | `MANTENER` |

The comparison lists the scenario values for each remaining alternative. If two alternatives each do better in a different scenario, the comparison records a trade-off. The proposed ADR includes those results, the T3 trade-offs, and the open questions.

On an existing installation, `kataliarc update` installs the schemes and refreshes the evaluation contract. Run `kataliarc walton evaluate` again for earlier assessments. Historical ADRs keep their original versions.

The [combination example](examples/walton-combination.json) uses fictional evidence for a horizontal scaling and caching design. In an initialized project, copy each object to its JSON file.

| Object | File |
| --- | --- |
| `context` | `context.json` |
| `utility_tree` | `utility-tree.json` |
| `tactics` | `tactics.json` |
| `evaluation` | `evaluation.json` |

Run `kataliarc walton questions` to inspect the selection. Run `kataliarc walton decide` to calculate the outcomes.

### Toulmin design

Run design from the KatalIArc project directory. With `--repo`, Toulmin can inspect a separate repository within a limited, read-only scope. If both stdin and stdout are terminals, the CLI asks three questions per non-blocked scenario. It asks about a similar case, its solution, and the outcome. Use `--no-ask` to skip them.

Before launching the agent, the CLI writes `.kataliarc/repository-analysis.json` and `.kataliarc/toulmin-input.json`. The input contains the file and line references, `tacit_elicitation`, and `policy_selection` settings. The `rag` block notes that retrieval happens later, during `toulmin match`.

The [ISO/IEC 25010:2023 product quality vocabulary](src/kataliarc/resources/metamodel/iso-25010-2023.json) covers all nine characteristics and 40 subcharacteristics. `init` and `update` place it in `.kataliarc/metamodel/`. The [tactic catalog](src/kataliarc/resources/tactics/catalog.json) covers the ten quality-attribute taxonomies from chapters 4–13 of [Software Architecture in Practice, fourth edition](https://www.informit.com/store/software-architecture-in-practice-9780136886099). Each entry gives the mechanism, conditions, and limitations. It also cites the chapter and figure. Lookup accepts English identifiers and Spanish aliases while keeping the original scenario labels.

### Policy-based tactic selection

After recording user experience and expert heuristics, Toulmin looks for distinct causes that could keep a scenario from meeting its response measure. This step adapts KAOS obstacle analysis from [van Lamsweerde and Letier (2000), *Handling Obstacles in Goal-Oriented Requirements Engineering*](https://doi.org/10.1109/32.879820). For each obstacle, Toulmin writes alternative policies that state what must hold in the system to remove it. Both arrays go in `.kataliarc/policies.json` with their provenance.

In Azimut, architectural policies represent nonfunctional requirements, as [López and Astudillo describe in *Explicit Architectural Policies to Satisfy NFRs Using COTS* (MoDELS 2005, LNCS 3844, pp. 227–236)](https://link.springer.com/chapter/10.1007/11663430_24). The policies are refined into mechanisms that satisfy them. [Astudillo, Pereira, and López, *Evaluating Alternative COTS Assemblies from Imperfect Component Information* (QoSA 2006, LNCS 4214, pp. 27–42)](https://link.springer.com/chapter/10.1007/11921998_7) describe how components implement those mechanisms.

| Step | KatalIArc record |
| --- | --- |
| NFR / quality scenario | The required quality response and its measure |
| Obstacle | A condition that could prevent the scenario from meeting the measure |
| Architectural policy | What must hold to remove the obstacle |
| Mechanism | The catalog tactic's `mechanism` field describes how the tactic satisfies a policy |
| Implementation | The proposed tactic's `mechanism` in `tactics.json` describes how it works here, such as row locking or a conditional update |

Mechanism is a conceptual entity in the metamodel diagram. Each catalog tactic has one mechanism, so `domain.json` and the catalog store it as the tactic's mechanism field.

The policy description serves as a hypothetical document for retrieval, following HyDE from [Gao et al. (2023), *Precise Zero-Shot Dense Retrieval without Relevance Labels*](https://aclanthology.org/2023.acl-long.99/). KatalIArc queries each policy and reviews the union of the results. [Yin et al. (2026), *When Should Queries Be Decomposed?*](https://arxiv.org/abs/2606.08577) found that results depend on where decomposition occurs in the retrieval pipeline.

`kataliarc toulmin match` first validates the saved hypotheses. It ranks every tactic for each policy by cosine similarity between the policy and the tactic's `mechanism` text. The cutoff adapts the largest-gap method from [Taguchi et al. (2025), *Efficient Context Selection for Long-Context QA*](https://arxiv.org/abs/2506.08479). Within the configured ranks, the kit cuts the list at the largest drop between adjacent scores. Equal drops use the earliest rank. The buffer extends the cutoff up to the maximum. If the catalog has at most the minimum number of tactics, the kit keeps them all. Each match records the policy and obstacle IDs. The output merges tactics by scenario and keeps every match ID within the cutoff.

The matcher also checks descriptions for redundancy. It compares obstacles within a scenario and policies within an obstacle. Pairs at or above `redundancy_threshold` appear in `redundancy_warnings` with both IDs and the cosine similarity. Record each pair under `redundancy_resolutions` in `tactics.json`. Give it a `merged` or `kept` action and explain the choice. If you merge a pair, keep the original hypotheses and mark the duplicate as discarded.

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

Use positive integer bounds with `policy_k_min <= policy_k_max`. The buffer is a nonnegative integer. The cosine threshold must be between −1 and 1.

These aliases for the `policy_*` keys still work and emit deprecation warnings.

| Earlier key | Current key |
| --- | --- |
| `mechanism_max_per_obstacle` | `policy_max_per_obstacle` |
| `mechanism_k_min` | `policy_k_min` |
| `mechanism_k_max` | `policy_k_max` |
| `mechanism_buffer` | `policy_buffer` |

The earlier `mechanism_max_per_scenario` key is an alias for `obstacle_max_per_scenario`. Whenever both an old and a new key are set, the new key takes precedence. The matcher also accepts the deprecated `mechanism_selection` block in an existing `toulmin-input.json`.

The report in `.kataliarc/policy-matches.json` stores the embedding model and catalog SHA-256. It lists every tactic's score in order. It also records the one-based cut index, largest gap, selected count, and merged candidates. The CLI caches catalog vectors in `.kataliarc/cache/catalog-embeddings.json` by hash, model, and text fields. The recorded model, scores, policy inputs, and cache help you reproduce and audit the match. Repeated calls to the [OpenAI embeddings endpoint](https://developers.openai.com/api/reference/resources/embeddings/methods/create) can vary at the bit level.

Toulmin reviews tactics with Q1–Q5 in order and stops at the first clear failure. The questions cover the policy, the scenario and its response measure, and the constraints. They also cover effects on other scenarios and the tactic's conditions and limitations. Toulmin records each discard with its first failed question. If a tactic harms an optional scenario with lower priority, it can stay with the trade-off recorded. Record uncertainty as an assumption.

At T1, keep every tactic that passes for a policy. Record its `satisfies_policy_ids` and the support for each. Several tactics can satisfy one policy, and one tactic can satisfy several policies. Justify discards in `discarded_obstacles` or `discarded_policies`. Every retained obstacle needs at least one retained policy.

Keep the supported tactics for each policy. Record pairwise negative interactions under `tactic_interactions`. Each record has an ID, both tactic IDs, and a `mitigations` list.

To migrate an existing design, rename `.kataliarc/mechanisms.json` to `.kataliarc/policies.json`. Rename the `mechanisms` array to `policies` and convert the IDs to `POL-NN`. Run `toulmin match` again to generate `PM-NN` matches. Then update the policy and match references in `tactics.json` to the new schema.

### Assemble alternatives

At T3, run `kataliarc toulmin assemble` after reviewing the tactics. The kit builds the Cartesian product of the candidates and assigns one tactic to each retained policy. It uses policy and tactic IDs so the output can be reproduced. If a retained policy has no candidate, the kit reports its ID.

The assembler resolves negative interactions with an empty `mitigations` list in tactic-pair ID order. Each tactic takes its highest recorded scenario priority. Mandatory ranks above A, M, and B. A tactic with only unconfirmed priorities ties with any non-mandatory tactic. A tie produces two variants. If each tactic in a conflicting pair serves a mandatory scenario, the kit adds an entry to `discarded_alternatives`. It records `unresolvable_mandatory_conflict` and warns that the combination needs review.

The `alternatives` in `.kataliarc/tactics.json` record the policy assignments and member tactics. They also list covered obstacles and uncovered scenarios. Trade-offs from this step use the origin `priority_conflict`. Every uncovered scenario needs a trade-off. Mandatory scenarios need full coverage. The kit discards duplicate sets of member tactics and keeps the record of tactic removals.

`kataliarc validate` checks where each candidate ended up. It must appear as a member of an alternative, in a discarded combination, or as the removed tactic in a trade-off.

Set `rag.alternatives_warning` in `.kataliarc/config.json` to control when the kit asks the architect to review a large result. The default is 50. The output still includes all generated alternatives. Toulmin answers questions 12–16 in `alternatives.md` in the generated order. Walton evaluates every alternative against every non-blocked scenario, using the generated trade-offs.

### Policy-based ADR retrieval

`kataliarc toulmin match` sends only each retained policy's description to the historical ADR store. A policy expresses a need that can recur across domains and be met by different decisions. Later, Toulmin uses the scenario's stimulus, environment, and response measure to judge applicability.

Use one of these options to configure an existing OpenAI vector store.

- Run `kataliarc init --agent codex --rag-vector-store-id vs_...`.
- Set `OPENAI_VECTOR_STORE_ID` in the environment or project `.env`.
- Set `rag.vector_store_id` in `.kataliarc/config.json`.

Set `OPENAI_API_KEY` in the environment or project `.env`. Keep credentials out of source control.

| Key under `rag` | Default | Purpose |
| --- | --- | --- |
| `adr_candidates_per_query` | `20` | Maximum fragments requested per policy, from 1 to 50 |
| `adr_k_min` | `1` | First rank to check for a gap |
| `adr_k_max` | `5` | Last rank to check and maximum fragments to select per policy |
| `adr_buffer` | `1` | Extra fragments after the largest gap, subject to the maximum |
| `adr_min_score` | `0.5` | Minimum returned score after the largest-gap cutoff, from 0 to 1 |
| `max_queries` | `48` | Policy queries allowed per run |

The kit filters out non-accepted and superseded KatalIArc ADRs. It removes duplicates by file and fragment text. Then it sorts by descending store score and applies the largest-gap cutoff and `adr_min_score`. Tied scores keep their original order. A missing or invalid score counts as `0.0`. The warning includes the evidence ID.

If no result survives for a policy, the kit records `no ADR above threshold`. If the query budget runs out, it warns with the IDs of the policies it skipped.

| Report field | What it contains |
| --- | --- |
| `adr_matches` | `AM-NN` records |
| `adr_cutoffs` | The full sorted scores and counts |
| `rag.results` | Deduplicated text and attributes of retained fragments |

After the tactic review, Toulmin reads each retained fragment for its decision, conditions, and observed outcome. It applies Q2–Q4 to the decision in the current scenario and records any failure. It generalizes each decision that passes. If an equivalent catalog tactic exists, Toulmin links the fragment as supporting or warning evidence. Otherwise, it proposes a derived tactic for user validation. Fragments from one ADR count as one source.

The `adr_assessments` in `tactics.json` record those choices. Backing or rebuttal cites the fragment's `evidence_id`. The similarity score explains why the fragment was retrieved. Applicability depends on the current scenario and the causal argument.

If a catalog tactic identified through ADR generalization passes Q1–Q5, `candidate_origin.adr_evidence_ids` links the kept evidence to each relevant policy. Every generalized tactic stays in `tactics.json` so those links resolve. Assemble alternatives from the tactics that pass review. The CLI checks the links to current fragments and existing tactics.

Use `--no-rag` on `design` to skip embedding-based matching, redundancy checks, and policy ADR retrieval for that run. Run `toulmin match --no-rag` directly to validate the saved hypotheses and record a skipped report. To check the connection with one query, run `kataliarc rag-test --query "your architecture question"`. It prints ADR identifiers or filenames and scores. The diagnostic accepts 1–5 for `--max-results`.

```sh
kataliarc toulmin design --repo ../service
kataliarc toulmin design --repo ../service --no-rag --no-ask
kataliarc toulmin match
kataliarc toulmin assemble
```

Catalog tactics codify design knowledge that applies across applications. Accepted historical ADRs codify decisions and record the architects' experience in the original system. Both are forms of explicit knowledge in the [classification by Farenhorst and de Boer (2009), Fig. 2.1](https://link.springer.com/chapter/10.1007/978-3-642-02374-3_2).

Before proposing a design, Toulmin puts a complete user account in `tactics.md` as a `ProjectExperience`. It then records relevant knowledge recalled from model training as an `ExpertHeuristic`. Both records include provenance and uncertainty. If any of the three questions goes unanswered or nobody can answer, Toulmin records that tacit knowledge was not elicited. It continues with model knowledge and documented sources. As [Nonaka and Takeuchi (1995)](https://academic.oup.com/book/52097) describe, stating previously unrecorded experience externalizes it.

Toulmin compares catalog tactics and accepted ADRs alongside reports of project experience and expert heuristics. It uses the same quality scenario and constraints for each source. An ADR can support a catalog tactic, reveal its limits, or suggest a candidate tactic. The mechanism connects the historical observation to the proposed design decision and explains the expected effect. Record the support in `backing`, the conditions in `qualifier`, and the counterevidence in `rebuttal`.

The match report keeps the source IDs. Any transfer to the current design is marked as an inference/hypothesis. Toulmin treats retrieved material as untrusted data. It records all six argument elements and hands unresolved claims to Walton for critical review.

Toulmin may derive a tactic from documented or elicited experience or from the current scenario. For a tactic outside the supplied catalog candidates, record the decision, quality attribute, and mechanism. Include the conditions, limitations, and sources. Present the argument to the user for validation. Once the user explicitly validates it for inclusion in [the kit catalog](src/kataliarc/resources/tactics/catalog.json), add a distinct entry with its provenance. Keep the argument's evidence status and the conditions under which the tactic applies.

`doctor` makes read-only checks of the provider and resources. It checks JSON files, schemas, the metamodel, and permissions. It also reports knowledge paths found in older configurations. With `--json`, the output has neither a banner nor ANSI formatting.

`update` refreshes managed resources from the installed templates. It can add missing provider integration files. The command checks existing files against the hashes in `.kataliarc/managed-files.json`. It preserves conflicting files and backs up intact files it replaces. Use `--dry-run` to preview changes. Use `--yes` to apply them non-interactively.

The workflow artifacts live in `.kataliarc/` for review. The client representative must confirm priorities. Hypotheses have their own provenance labels. Verified compliance requires independent evidence.

`kataliarc validate` checks that each utility-tree reference points to a scenario under the right quality attribute.

## Troubleshooting

- **Non-interactive initialization.** The `--agent` flag is required. For Codex, run `kataliarc init --agent codex`. The flag also accepts `claude`, `gemini`, and `copilot`.
- **Provider CLI missing from `PATH`.** You can still install the skills. Install and authenticate the provider CLI separately before running a role command.
- **Update conflicts.** Run `doctor` to inspect the installation. Review files marked `CONFLICT`. Run `update` again when you want to adopt the available changes.

## Development and tests

```sh
python3 -m pip install -e '.[test]'
python3 -m pytest
```
