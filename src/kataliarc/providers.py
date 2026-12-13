"""Adaptadores de agente. El núcleo usa un contrato pequeño intercambiable."""
from dataclasses import dataclass
import shutil
import subprocess
from pathlib import Path
from typing import Optional


@dataclass
class AgentResult:
    returncode: int
    error: Optional[str] = None
    stdout: Optional[str] = None


class CodexProvider:
    """Invoca Codex CLI con su configuración de permisos predeterminada."""

    def run(self, prompt: str, cwd: Path) -> AgentResult:
        executable = shutil.which("codex")
        if not executable:
            return AgentResult(2, "No se encontró Codex CLI. Instálalo o ejecuta la fase sin --with-agent.")
        try:
            result = subprocess.run([executable, "exec", prompt], cwd=cwd, check=False)
            return AgentResult(result.returncode)
        except OSError as exc:
            return AgentResult(2, f"No se pudo ejecutar Codex: {exc}")


class AgentProvider:
    """Invokes the selected local agent in its documented prompt mode."""
    COMMANDS = {
        "codex": ("codex", "exec"),
        "claude": ("claude", "-p"),
        "gemini": ("gemini", "-p"),
        "copilot": ("copilot", "-p"),
    }
    RESPONSE_COMMANDS = {
        "codex": ("codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check"),
        "claude": ("claude", "--disallowedTools", "*", "-p"),
        "gemini": ("gemini", "--approval-mode", "default", "--output-format", "text", "-p"),
        "copilot": ("copilot", "--silent", "--available-tools=view", "-p"),
    }

    def run(self, agent: str, prompt: str, cwd: Path, *, capture_output: bool = False) -> AgentResult:
        commands = self.RESPONSE_COMMANDS if capture_output else self.COMMANDS
        command = commands[agent]
        executable = shutil.which(command[0])
        if not executable:
            return AgentResult(2, f"No se encontró {command[0]} CLI. Instálalo o ejecuta la fase sin --with-agent.")
        try:
            arguments = [executable, *command[1:], prompt]
            if capture_output:
                result = subprocess.run(
                    arguments, cwd=cwd, check=False, capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                )
                return AgentResult(result.returncode, stdout=result.stdout)
            result = subprocess.run(arguments, cwd=cwd, check=False)
            return AgentResult(result.returncode)
        except (OSError, UnicodeError) as exc:
            return AgentResult(2, f"No se pudo ejecutar {command[0]}: {exc}")
