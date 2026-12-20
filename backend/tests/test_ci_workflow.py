import ast
from itertools import product
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
import yaml


def test_github_checks_run_on_push_and_keep_release_explicit():
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.load((root / ".github/workflows/checks.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"] == {"branches": ["**"]}
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    for name in ("containers", "publish_images", "deploy_production"):
        assert inputs[name]["type"] == "boolean"
        assert inputs[name]["default"] == "false"
    assert inputs["deployment_confirmation"]["type"] == "string"
    assert inputs["deployment_confirmation"]["default"] == ""
    assert workflow["permissions"] == {"contents": "read"}

    jobs = workflow["jobs"]
    # Допуск проверяется до тестов; публикация и выпуск не обходят их результат.
    for name in ("lint", "web-build", "test-and-migrations"):
        assert jobs[name]["needs"] == "validate-inputs"
    validation = jobs["validate-inputs"]["steps"][0]
    assert validation["env"]["WANT_PUBLISH"] == (
        "${{ github.event_name == 'workflow_dispatch' && inputs.publish_images || false }}"
    )
    assert validation["env"]["WANT_DEPLOY"] == (
        "${{ github.event_name == 'workflow_dispatch' && inputs.deploy_production || false }}"
    )
    assert validation["env"]["CONFIRMATION"] == (
        "${{ github.event_name == 'workflow_dispatch' && inputs.deployment_confirmation || '' }}"
    )
    assert validation["env"]["DEFAULT_REF"] == "refs/heads/${{ github.event.repository.default_branch }}"
    assert 'if (publish or deploy) and os.environ["GITHUB_REF"] != os.environ["DEFAULT_REF"]:' in validation["run"]
    assert 'if deploy and (not publish or os.environ["CONFIRMATION"] != "DEPLOY"):' in validation["run"]

    containers = jobs["container-images"]
    assert containers["if"] == (
        "${{ github.event_name == 'workflow_dispatch' && (inputs.containers || inputs.publish_images || inputs.deploy_production) }}"
    )
    assert set(containers["needs"]) == {"lint", "web-build", "test-and-migrations"}
    build = next(step for step in containers["steps"] if "scripts/ci_images.py" in step.get("run", ""))
    assert build["env"]["PUBLISH_IMAGES"] == "${{ inputs.publish_images }}"
    assert 'if [ "$PUBLISH_IMAGES" = "true" ]; then args+=(--publish); fi' in build["run"]
    assert '--revision "$GITHUB_SHA"' in build["run"]
    assert any(step.get("with", {}).get("path") == "ci-artifacts/images.json" for step in containers["steps"])
    # Backup переехал в проверку тех же образов, а не исчез вместе со старым job.
    images_script = (root / "scripts/ci_images.py").read_text()
    assert 'checked(["python3", "scripts/backup_database.py"' in images_script

    production = jobs["deploy-production"]
    assert production["needs"] == "container-images"
    assert production["if"] == (
        "${{ github.event_name == 'workflow_dispatch' && inputs.deploy_production && github.ref == format('refs/heads/{0}', github.event.repository.default_branch) }}"
    )
    assert production["environment"]["name"] == "production"
    assert production["permissions"] == {"contents": "read", "packages": "read"}
    assert production["concurrency"] == {"group": "smartbite-production", "cancel-in-progress": "false"}
    release = next(step for step in production["steps"] if "scripts/ci_deploy.py" in step.get("run", ""))
    assert release["env"]["CONFIRMATION"] == "${{ inputs.deployment_confirmation }}"
    assert release["env"]["CI_COMMIT_SHA"] == "${{ github.sha }}"
    assert release["env"]["CI_DEFAULT_BRANCH_ALLOWED"] == "true"
    assert '--confirm "$CONFIRMATION"' in release["run"]
    assert any(step.get("with", {}).get("name") == "smartbite-images" for step in production["steps"])

    # Незавершённый выпуск нельзя отменить следующим запуском; бюджеты конечны.
    assert workflow["concurrency"]["cancel-in-progress"] == "false"
    caps = {"validate-inputs": 2, "lint": 5, "web-build": 10, "test-and-migrations": 12,
            "container-images": 25, "deploy-production": 25}
    assert set(jobs) == set(caps)
    assert all(0 < int(job["timeout-minutes"]) <= caps[name] for name, job in jobs.items())


def test_automatic_checks_have_read_only_permissions_and_no_release_secrets():
    """Обычные автопроверки не получают права выпуска или секреты окружения."""
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.load(
        (root / ".github/workflows/checks.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    for name in ("validate-inputs", "lint", "web-build", "test-and-migrations"):
        job = workflow["jobs"][name]
        assert job.get("permissions", workflow["permissions"]) == {"contents": "read"}
        assert "environment" not in job
        assert "secrets." not in yaml.dump(job)


def _validation_program():
    """Извлекает только Python-блок допуска из настоящего workflow, без shell."""
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.load(
        (root / ".github/workflows/checks.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    lines = workflow["jobs"]["validate-inputs"]["steps"][0]["run"].strip().splitlines()
    assert lines[0] == "python3 - <<'PY'"
    assert lines[-1] == "PY"
    program = textwrap.dedent("\n".join(lines[1:-1]))
    ast.parse(program)
    return program


@pytest.mark.parametrize(
    "default_branch,publish,deploy,confirmation",
    list(product((False, True), (False, True), (False, True), ("", "deploy", "DEPLOY"))),
)
def test_validate_inputs_executes_admission_matrix(
    default_branch, publish, deploy, confirmation, tmp_path,
):
    """Проверяет 24 сочетания допуска без Docker, SSH и наследования секретов."""
    branch = "refs/heads/main" if default_branch else "refs/heads/ci/synthetic-feature"
    environment = {
        "WANT_PUBLISH": "true" if publish else "false",
        "WANT_DEPLOY": "true" if deploy else "false",
        "CONFIRMATION": confirmation,
        "DEFAULT_REF": "refs/heads/main",
        "GITHUB_REF": branch,
    }
    expected = (
        (default_branch or not (publish or deploy))
        and (not deploy or (publish and confirmation == "DEPLOY"))
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", _validation_program()],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )
    assert result.returncode in (0, 1)
    assert (result.returncode == 0) is expected, (
        "validate-inputs нарушил контракт допуска: "
        f"default_branch={default_branch}, publish={publish}, "
        f"deploy={deploy}, confirmation={confirmation!r}"
    )
    assert result.stdout == ""
    if expected:
        assert result.stderr == ""
    elif not default_branch and (publish or deploy):
        assert result.stderr.strip() == (
            "Публикация и production допускаются только с основной ветки."
        )
    else:
        assert result.stderr.strip() == (
            "Для выпуска нужны publish_images и отдельное DEPLOY."
        )
