from datetime import date
import hashlib
import json
from pathlib import Path
import sys

import pytest

from kataliarc import catalog, cli
from kataliarc.providers import AgentProvider, AgentResult


def _proposal_entry(identifier="T-01"):
    return {
        "id": identifier,
        "problem_labels": {
            "status": "proposed",
            "es": ["muchos usuarios al mismo tiempo", "cola de solicitudes saturada", "picos de tráfico"],
            "en": ["many users at the same time", "request queue saturation", "traffic spikes"],
        },
    }


def _approved_entry():
    entry = _proposal_entry()
    entry["problem_labels"].update(status="approved", approved_by="Model", approved_at="2026-01-01")
    return entry


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _run_cli(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["kataliarc", "catalog", "labels", *map(str, arguments)])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code


@pytest.fixture
def catalog_file(tmp_path):
    path = tmp_path / "catalog.json"
    _write_json(path, {"source": {}, "tactics": [
        {
            "id": "T-01",
            "name": "Hypothetical request admission",
            "mechanism": "Limit active work.",
            "target_attributes": ["performance"],
            "conditions": ["Peak load can be measured."],
            "limitations": ["Some requests may wait."],
        },
        {"id": "T-02", "name": "Hypothetical recovery", "mechanism": "Restore a replica."},
    ]})
    return path


def test_catalog_accepts_optional_proposed_and_approved_problem_labels(catalog_file):
    data = catalog.load_tactic_catalog(catalog_file)
    proposed = _proposal_entry()["problem_labels"]
    approved = {**proposed, "status": "approved", "approved_by": "Reviewer", "approved_at": "2026-12-12"}
    data["tactics"][1]["problem_labels"] = proposed
    data["tactics"].append({"id": "T-03", "problem_labels": approved})
    _write_json(catalog_file, data)
    assert catalog.load_tactic_catalog(catalog_file) == data


@pytest.mark.parametrize("changes", [
    {"en": [f"problem {index}" for index in range(9)]},
    {"es": ["x" * 81]},
    {"en": []},
    {"en": [""]},
    {"en": ["   "]},
    {"en": ["traffic spikes", "traffic spikes"]},
    {"en": ["traffic spikes", " Traffic spikes "]},
    {"status": "approved", "approved_at": "2026-12-12"},
    {"status": "approved", "approved_by": "Reviewer"},
    {"status": "approved", "approved_by": "Reviewer", "approved_at": "2026-02-30"},
    {"status": "approved", "approved_by": "Reviewer", "approved_at": "20261212"},
])
def test_catalog_rejects_invalid_problem_labels(catalog_file, changes):
    tactic = _proposal_entry()
    tactic["problem_labels"].update(changes)
    _write_json(catalog_file, {"source": {}, "tactics": [tactic]})
    with pytest.raises(ValueError, match="problem_labels|problem labels"):
        catalog.load_tactic_catalog(catalog_file)


def test_propose_uses_configured_provider_and_writes_only_proposal(tmp_path, monkeypatch, catalog_file):
    monkeypatch.chdir(tmp_path)
    _write_json(tmp_path / ".kataliarc/config.json", {"agent": "gemini"})
    original = catalog_file.read_bytes()
    proposal = _proposal_entry()
    claimed_approval = {**proposal["problem_labels"], "approved_by": "Model", "approved_at": "2026-01-01"}

    def run(self, agent, prompt, cwd, *, capture_output):
        assert agent == "gemini"
        assert capture_output
        assert cwd.is_dir() and cwd != tmp_path
        assert str(catalog_file) not in prompt
        assert "3 to 6" in prompt and "situations or symptoms" in prompt
        inputs = json.loads(prompt.split("\n\n", 1)[1])
        assert inputs == [json.loads(original)["tactics"][0]]
        return AgentResult(0, stdout=json.dumps({"tactics": [{**proposal, "problem_labels": claimed_approval}]}))

    monkeypatch.setattr(AgentProvider, "run", run)
    assert _run_cli(monkeypatch, "propose", "--catalog", catalog_file, "--only", "T-01") == 0
    output = tmp_path / catalog.DEFAULT_LABEL_PROPOSAL
    assert json.loads(output.read_text(encoding="utf-8")) == {"tactics": [proposal]}
    assert catalog_file.read_bytes() == original


def test_propose_uses_all_tactics_and_honors_custom_output(tmp_path, monkeypatch, catalog_file):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "review/labels.json"

    def run(self, agent, prompt, cwd, *, capture_output):
        assert agent == "codex"
        inputs = json.loads(prompt.split("\n\n", 1)[1])
        assert [item["id"] for item in inputs] == ["T-01", "T-02"]
        return AgentResult(0, stdout=json.dumps({"tactics": [_proposal_entry("T-02"), _proposal_entry()]}))

    monkeypatch.setattr(AgentProvider, "run", run)
    assert _run_cli(monkeypatch, "propose", "--catalog", catalog_file, "--out", output) == 0
    assert json.loads(output.read_text(encoding="utf-8")) == {"tactics": [_proposal_entry(), _proposal_entry("T-02")]}


@pytest.mark.parametrize(("response", "message"), [
    ("This is not JSON.", "invalid label proposal JSON"),
    (json.dumps({"tactics": [_proposal_entry("other")]}), "requested tactic ID"),
    (json.dumps({"tactics": [{"id": "T-01", "problem_labels": {"status": "proposed", "en": [], "es": ["x"]}}]}), "problem_labels"),
    (json.dumps({"tactics": [_approved_entry()]}), "status set to proposed"),
])
def test_invalid_model_output_leaves_catalog_and_proposal_intact(tmp_path, monkeypatch, capsys, catalog_file, response, message):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / catalog.DEFAULT_LABEL_PROPOSAL
    _write_json(output, {"tactics": [_proposal_entry()]})
    original, prior_proposal = catalog_file.read_bytes(), output.read_bytes()
    monkeypatch.setattr(AgentProvider, "run", lambda *args, **kwargs: AgentResult(0, stdout=response))

    assert _run_cli(monkeypatch, "propose", "--catalog", catalog_file, "--only", "T-01") == 2
    assert message in capsys.readouterr().err
    assert output.read_bytes() == prior_proposal
    assert catalog_file.read_bytes() == original


def test_propose_rejects_output_overlapping_catalog(tmp_path, monkeypatch, capsys, catalog_file):
    monkeypatch.chdir(tmp_path)
    original = catalog_file.read_bytes()
    monkeypatch.setattr(AgentProvider, "run", lambda *args, **kwargs: pytest.fail("An invalid output path skips the agent"))
    assert _run_cli(monkeypatch, "propose", "--catalog", catalog_file, "--out", catalog_file) == 2
    assert "separate from the tactic catalog" in capsys.readouterr().err
    assert catalog_file.read_bytes() == original


def test_approve_updates_only_reviewed_tactics_atomically(tmp_path, monkeypatch, capsys, catalog_file):
    source = tmp_path / "src/kataliarc/resources/tactics/catalog.json"
    source.parent.mkdir(parents=True)
    catalog_file.replace(source)
    (tmp_path / "pyproject.toml").touch()
    monkeypatch.chdir(source.parent)
    proposal = tmp_path / "reviewed.json"
    entry = _proposal_entry()
    entry["problem_labels"]["es"] = ["solicitudes llegan de golpe"]
    _write_json(proposal, {"tactics": [entry, _proposal_entry("missing")]})
    original = source.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    before = catalog.load_tactic_catalog(source)
    original_replace = Path.replace
    replacements = []

    def replace(temporary, destination):
        if destination == source:
            assert temporary != source and temporary.parent == source.parent
            assert source.read_bytes() == original
            replacements.append(catalog.load_tactic_catalog(temporary))
        return original_replace(temporary, destination)

    monkeypatch.setattr(Path, "replace", replace)
    assert _run_cli(monkeypatch, "approve", "--file", proposal, "--approver", "Reviewer") == 0
    summary = capsys.readouterr().out
    assert "Updated IDs: T-01" in summary and "Skipped IDs: missing" in summary
    after, new_digest = catalog.read_tactic_catalog(source)
    assert replacements == [after]
    assert new_digest != digest
    assert after["tactics"][1] == before["tactics"][1]
    assert after["tactics"][0] == {
        **before["tactics"][0],
        "problem_labels": {
            **entry["problem_labels"], "status": "approved", "approved_by": "Reviewer", "approved_at": date.today().isoformat(),
        },
    }
    assert _run_cli(monkeypatch, "approve", "--file", proposal, "--approver", "Reviewer") == 0
    assert capsys.readouterr().out.startswith("Updated 0 tactics.")
    assert catalog.read_tactic_catalog(source)[1] == new_digest


def test_failed_approval_replace_leaves_original_catalog(tmp_path, monkeypatch, capsys, catalog_file):
    monkeypatch.chdir(tmp_path)
    proposal = tmp_path / "reviewed.json"
    _write_json(proposal, {"tactics": [_proposal_entry()]})
    original = catalog_file.read_bytes()
    original_files = set(tmp_path.iterdir())

    def fail_replace(temporary, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(Path, "replace", fail_replace)
    assert _run_cli(monkeypatch, "approve", "--file", proposal, "--approver", "Reviewer", "--catalog", catalog_file) == 2
    assert "replace failed" in capsys.readouterr().err
    assert catalog_file.read_bytes() == original
    assert set(tmp_path.iterdir()) == original_files


def test_approve_validates_the_entire_proposal_before_writing(tmp_path, monkeypatch, capsys, catalog_file):
    monkeypatch.chdir(tmp_path)
    proposal = tmp_path / "reviewed.json"
    invalid = _proposal_entry("T-02")
    invalid["problem_labels"]["en"] = [""]
    _write_json(proposal, {"tactics": [_proposal_entry(), invalid]})
    original = catalog_file.read_bytes()
    assert _run_cli(monkeypatch, "approve", "--file", proposal, "--approver", "Reviewer", "--catalog", catalog_file) == 2
    assert "problem_labels.en" in capsys.readouterr().err
    assert catalog_file.read_bytes() == original


def test_catalog_path_is_required_outside_kit(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert _run_cli(monkeypatch, "approve", "--file", "reviewed.json", "--approver", "Reviewer") == 2
    assert "Specify --catalog PATH" in capsys.readouterr().err


@pytest.mark.parametrize("agent", ["codex", "claude", "gemini", "copilot"])
def test_agent_provider_can_capture_label_proposal_stdout(tmp_path, monkeypatch, agent):
    monkeypatch.setattr("kataliarc.providers.shutil.which", lambda name: f"/bin/{name}")

    def capture(arguments, **options):
        assert arguments[0] == f"/bin/{agent}" and arguments[-1] == "Return JSON."
        assert options["capture_output"] and options["encoding"] == "utf-8"
        return type("Result", (), {"returncode": 0, "stdout": "{}"})()

    monkeypatch.setattr("kataliarc.providers.subprocess.run", capture)
    result = AgentProvider().run(agent, "Return JSON.", tmp_path, capture_output=True)
    assert (result.returncode, result.stdout) == (0, "{}")
