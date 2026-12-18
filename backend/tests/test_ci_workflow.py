from pathlib import Path

import yaml


def test_github_checks_require_manual_launch_and_explicit_container_choice():
    path = Path(__file__).resolve().parents[2] / ".github/workflows/checks.yml"
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["on"]["workflow_dispatch"]["inputs"]["containers"]["default"] == "false"
    for name in ("docker-smoke", "vps-smoke"):
        assert workflow["jobs"][name]["if"] == "${{ inputs.containers }}"
    assert workflow["concurrency"]["cancel-in-progress"] == "true"
    assert all(int(job["timeout-minutes"]) <= 15 for job in workflow["jobs"].values())
    assert any("scripts/backup_database.py" in step.get("run", "") for step in workflow["jobs"]["vps-smoke"]["steps"])
