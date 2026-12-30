"""Shared adapter contract and safe file installation."""
from pathlib import Path
import shutil
from typing import Optional


class BaseAdapter:
    key = ""
    label = ""
    skill_root = ""
    instruction_files: dict[str, str] = {}
    extra_files: dict[str, str] = {}
    executable = ""
    capabilities: tuple[str, ...] = ("skills", "project instructions")

    def configure_global(self) -> None:
        """Switch resource paths to documented per-user locations where supported."""
        if self.key == "claude":
            self.instruction_files = {".claude/CLAUDE.md": COMMON_INSTRUCTIONS}
        elif self.key == "gemini":
            self.instruction_files = {".gemini/GEMINI.md": COMMON_INSTRUCTIONS}
        elif self.key == "copilot":
            self.skill_root = ".copilot/skills"
            self.instruction_files = {}
            self.extra_files = {}
            self.capabilities = ("user-level skills", "no global instruction file generated")

    def detect(self) -> Optional[str]:
        return shutil.which(self.executable) if self.executable else None

    def validate(self, project: Path) -> list[str]:
        missing = []
        for relative in [self.instruction_files, self.extra_files]:
            for path in relative:
                if not (project / path).is_file():
                    missing.append(path)
        for skill in ("pohl", "toulmin", "walton"):
            if not (project / self.skill_root / f"kataliarc-{skill}" / "SKILL.md").is_file():
                missing.append(f"{self.skill_root}/kataliarc-{skill}/SKILL.md")
        return missing

    def install(self, project: Path, source: Path, *, overwrite: bool = False) -> list[Path]:
        written: list[Path] = []
        skills = source / "templates" / "skills"
        for skill in ("pohl", "toulmin", "walton"):
            src = skills / skill
            dst = project / self.skill_root / f"kataliarc-{skill}"
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                for item in src.iterdir():
                    if item.is_file() and self._copy(item, dst / item.name, overwrite):
                        written.append(dst / item.name)
        for relative, contents in {**self.instruction_files, **self.extra_files}.items():
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if self._write(target, contents, overwrite):
                written.append(target)
        return written

    @staticmethod
    def _write(path: Path, contents: str, overwrite: bool) -> bool:
        if path.exists():
            if not overwrite:
                return False
            try:
                existing = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                return False
            if "KatalIArc managed" not in existing:
                return False
        path.write_text(contents, encoding="utf-8")
        return True

    @staticmethod
    def _copy(source: Path, target: Path, overwrite: bool) -> bool:
        if target.exists():
            if not overwrite:
                return False
            try:
                if "KatalIArc managed" not in target.read_text(encoding="utf-8"):
                    return False
            except (OSError, UnicodeError):
                return False
        shutil.copyfile(source, target)
        return True


RECORD_INSTRUCTIONS = """<!-- KatalIArc managed -->
# KatalIArc Kit

Keep the architecture decision record in `.kataliarc/`. Preserve the links between records and their sources, along with the uncertainty labels. Record hypotheses and evidence separately. Distinguish qualitative judgments from verified compliance. Decisions stay provisional when evidence or stakeholder confirmation is missing.
"""
COMMON_INSTRUCTIONS = RECORD_INSTRUCTIONS + """
Pohl records business_needs, critical gaps and architect estimates of difficulty. The client confirms priorities.
Toulmin reads change_request first. At T1, record obstacles, countermeasures and policies. Review tactics with Q1–Q4 and ADR fragments with Q2–Q3. In mechanism, record how each kept tactic would work in this system.
At T2, record each tactic’s individual harms with scenario_id and reason. Every tactic assigned to a policy needs `harms`. Use `[]` only after checking that it harms no scenario. The kit stops if the field is missing. Run kataliarc toulmin analyze. The kit always discards a tactic that harms a mandatory scenario. Otherwise, harm must outrank benefit and both ranks must be known for the kit to discard it. Use the highest rank on each side. Mandatory ranks above A, M, B and pending. Difficulty has no effect. Return to T1 for policies_without_tactics.
At T3, run kataliarc toulmin assemble. The kit combines surviving tactics and resolves pairwise clashes. Explain each alternative. Preserve tactic_discard entries. Walton checks trade-offs using the selected questions.

Use the installed methodology guides to carry out the requested phase. Apply `kataliarc-pohl` for elicitation and the utility tree, `kataliarc-toulmin` for architectural design and argumentation, and `kataliarc-walton` to answer the critical questions the kit selects for Toulmin's arguments.
"""
ADAPTERS: dict[str, type[BaseAdapter]] = {}


def register(cls: type[BaseAdapter]) -> type[BaseAdapter]:
    ADAPTERS[cls.key] = cls
    return cls


def get_adapter(key: str) -> BaseAdapter:
    return ADAPTERS[key]()


from .codex import CodexAdapter
from .claude import ClaudeAdapter
from .gemini import GeminiAdapter
from .copilot import CopilotAdapter
