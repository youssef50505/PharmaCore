"""The release order: nothing is tagged until the installer has been built, installed and started.

The scar this guards is tag v2.0.9, which exists with no GitHub Release: the tag was pushed first, the build
died, and the version number was spent. The tag is what starts the build, so a failed build always left it
behind. These tests pin the order that replaced it, and the payload that carries the commit across the two
workflows. Background: docs/operations/release-automation.md.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUTO = (ROOT / ".github" / "workflows" / "auto-release.yml").read_text()
DESKTOP = (ROOT / ".github" / "workflows" / "desktop-release.yml").read_text()


def job(workflow_text: str, name: str) -> str:
    """One job block of a workflow file, as text, from its key up to the next job key."""
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", workflow_text)
    if match is None:
        raise AssertionError(f"no job {name} in the workflow")
    return match.group(1)


class AutoReleaseStartsTheBuildWithoutTagging(unittest.TestCase):
    def test_the_workflow_never_creates_or_pushes_a_tag(self):
        self.assertFalse(
            re.search(r"git tag -a", AUTO),
            "auto-release.yml must not create the tag: the tag is what the build runs on, so a build that "
            "will not start would leave it behind and spend the version number (tag v2.0.9)",
        )
        self.assertFalse(re.search(r"git push origin", AUTO), "auto-release.yml must not push a tag before the build")

    def test_the_dispatch_carries_the_version_and_the_commit(self):
        block = job(AUTO, "dispatch-build")
        self.assertTrue(
            "client_payload[tag]" in block, "the dispatch must carry the version the build checks itself against"
        )
        self.assertTrue(
            "client_payload[sha]" in block,
            "the dispatch must carry the commit CI ran on, because no tag exists yet to check out",
        )


class DesktopReleaseTagsOnlyAfterTheInstallCheck(unittest.TestCase):
    def test_the_build_checks_out_the_commit_when_there_is_no_tag(self):
        build = job(DESKTOP, "build-windows-installer")
        self.assertTrue(
            "client_payload.sha || github.event.client_payload.tag || github.ref" in build,
            "an auto-release dispatch has no tag yet, so the build must check out the payload commit",
        )

    def test_publish_waits_for_the_clean_machine_install(self):
        publish = job(DESKTOP, "publish-release")
        self.assertTrue(
            re.search(r"needs:\s*verify-install", publish), "publish-release must need verify-install"
        )

    def test_the_tag_is_created_at_the_commit_that_was_built(self):
        publish = job(DESKTOP, "publish-release")
        self.assertTrue(
            "--target" in publish,
            "the tag must be created at the commit that was built, not at whatever the branch head is at "
            "publish time",
        )
        self.assertTrue("steps.tag.outputs.target" in publish)

    def test_the_tag_step_runs_before_the_release_is_created(self):
        publish = job(DESKTOP, "publish-release")
        self.assertLess(
            publish.index("Point the tag at the commit that was built"),
            publish.index("Create the release"),
            "the tag must be decided before the release is created",
        )

    def test_a_tag_pointing_somewhere_else_fails_the_publish(self):
        publish = job(DESKTOP, "publish-release")
        self.assertTrue('rev-parse "$TAG^{commit}"' in publish)
        self.assertTrue("already points at" in publish, "a tag at another commit must fail the job, not be moved")
        self.assertTrue("already exists" in publish, "a published release for the tag must fail the job, not be redone")


if __name__ == "__main__":
    unittest.main()
