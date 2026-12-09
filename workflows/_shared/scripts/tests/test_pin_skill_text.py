# carries: workflows/_shared/skills/publish.md, workflows/_shared/skills/merge.md
"""The skills teach the repo branch pin (polyforge#45): publish.md resolves
`<default>` from the capsule's pin ahead of origin/HEAD — a pinned lane that
opened its PR against the server-advertised default would die at merge — and
merge.md names the pin as a pinned repo's landing target. Compared with
whitespace folded, as the lane's other text contracts are."""

import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
PUBLISH_SKILL = os.path.join(WORKFLOWS, "_shared", "skills", "publish.md")
MERGE_SKILL = os.path.join(WORKFLOWS, "_shared", "skills", "merge.md")


def folded(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return " ".join(f.read().split())


class PinSkillTextTest(unittest.TestCase):
    def test_publish_resolves_default_from_the_pin_first(self) -> None:
        skill = folded(PUBLISH_SKILL)
        # the <default> resolution names the pin (capsule.json's repo_branches)
        self.assertIn("`<default>` is the repo's branch pin (capsule.json's `repo_branches`)", skill)
        self.assertIn("when the capsule records one", skill)
        # the origin/HEAD reading survives for unpinned repos, verbatim
        self.assertIn("`git symbolic-ref --short refs/remotes/origin/HEAD` less `origin/` (else `main`)", skill)
        # and the pin is resolved AHEAD of it: a lane that read origin/HEAD
        # first would open the PR against the wrong branch
        self.assertLess(skill.index("repo's branch pin (capsule.json's"),
                        skill.index("`git symbolic-ref --short refs/remotes/origin/HEAD`"))

    def test_merge_names_the_pin_as_the_landing_target(self) -> None:
        skill = folded(MERGE_SKILL)
        self.assertIn("a pinned repo's landing target is its pin", skill)
        # and the landing rules still hold for everything unpinned
        self.assertIn("an unpinned repo lands on the default branch, exactly as before", skill)


class PostMergeSkillTextTest(unittest.TestCase):
    """merge.md teaches the optimistic landing's post-merge light
    verification (polyforge#50): the command — never the agent — reverts a
    red landing's baseline to the landing's predecessor and writes the fix
    ticket; the agent files it with the one pre-written `pf step hub file`
    line, hands off `done` (a red post-merge is no FAIL), and reports each
    landing's post_merge outcome in its hand-off."""

    def test_the_optimistic_landing_and_its_post_merge_verification(self) -> None:
        skill = folded(MERGE_SKILL)
        # the landing: opt-in, zero intersection, the record's mark
        self.assertIn("intersect none of the default branch's new commits", skill)
        self.assertIn("`mode: optimistic`", skill)
        # the verification: at the merge commit, inside the merge lock
        self.assertIn("runs the light verification at the merge commit itself, inside the merge lock", skill)
        # the red one: the command reverts and writes; the agent only files
        self.assertIn("reverts the baseline to the landing's predecessor", skill)
        self.assertIn("You never revert the baseline, and you never write the fix ticket yourself", skill)
        self.assertIn("`pf step hub file --key <this work item's id>/fix/post-merge/<repo> --lane develop", skill)
        # the re-land ticket names the work item it re-lands (a bare
        # "re-land <repo>'s optimistic landing" made two queues indistinguishable)
        self.assertIn("re-land <ticket> (repos/<repo>): its optimistic landing was reverted", skill)
        # the red post-merge keeps the gate green
        self.assertIn("the gate stays green", skill)
        # the crash window: the pending entry the re-run resumes
        self.assertIn("the re-run resumes it", skill)

    def test_the_hand_off_reports_the_post_merge_outcome(self) -> None:
        skill = folded(MERGE_SKILL)
        self.assertIn("each optimistic landing's `post_merge` outcome", skill)
        self.assertIn("the fix ticket's key when one was filed", skill)


if __name__ == "__main__":
    unittest.main()
