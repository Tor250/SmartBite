from pathlib import Path

import yaml


def test_github_checks_require_manual_launch_and_explicit_container_choice():
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.load((root / ".github/workflows/checks.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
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
    assert validation["env"]["WANT_PUBLISH"] == "${{ inputs.publish_images }}"
    assert validation["env"]["WANT_DEPLOY"] == "${{ inputs.deploy_production }}"
    assert validation["env"]["CONFIRMATION"] == "${{ inputs.deployment_confirmation }}"
    assert validation["env"]["DEFAULT_REF"] == "refs/heads/${{ github.event.repository.default_branch }}"
    assert 'if (publish or deploy) and os.environ["GITHUB_REF"] != os.environ["DEFAULT_REF"]:' in validation["run"]
    assert 'if deploy and (not publish or os.environ["CONFIRMATION"] != "DEPLOY"):' in validation["run"]

    containers = jobs["container-images"]
    assert containers["if"] == "${{ inputs.containers || inputs.publish_images || inputs.deploy_production }}"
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
    assert production["if"] == "${{ inputs.deploy_production && github.ref == format('refs/heads/{0}', github.event.repository.default_branch) }}"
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
