from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_public_website_workflow_renders_only_published_stable_metadata() -> None:
    workflow = (ROOT / ".github" / "workflows" / "public-website.yml").read_text(encoding="utf-8")
    publisher = (ROOT / "scripts" / "deploy-public-website.sh").read_text(encoding="utf-8")

    assert 'version=$(python3 "$root/scripts/read-public-stable-version.py")' in publisher
    assert "BEAGLE_PUBLIC_SITE_EXPECT_VERSION" in publisher
    assert '--write VERSION' not in workflow
    assert "\"$root/VERSION\"" not in publisher


def test_successful_release_sync_requires_a_verified_artifact_publish() -> None:
    workflow = (ROOT / ".github" / "workflows" / "public-website.yml").read_text(encoding="utf-8")

    assert "workflows: [release]" in workflow
    assert "types: [completed]" in workflow
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in workflow
    assert "github.event.workflow_run.conclusion == 'success'" in workflow
    assert '.name == "Verify public update mirror" and .conclusion == "success"' in workflow
    assert "steps.stable_update.outputs.ready == 'true'" in workflow
    assert "Publish website" in workflow
