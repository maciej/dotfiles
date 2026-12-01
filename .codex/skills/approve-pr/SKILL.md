---
name: approve-pr
description: Submit a GitHub pull request approval with a note to the author based on a completed review in the current conversation. Use when explicitly asked to run $approve-pr.
---

# Approve a reviewed pull request

1. Confirm the current conversation is a review of a specific GitHub pull request. If you are outside a PR review, stop and tell the user. If the PR or the completed review result is unclear, stop and ask the user to confirm before taking further action. Use the latest review result, including any follow-up that changed the findings.
2. Read the PR metadata from GitHub to verify the target, its open state, and the author's login. If the review identifies a commit, check that it still matches the PR head. If the head has changed, stop and tell the user which revision the review covered.
3. When the user invokes `$approve-pr` to run the workflow, submit one GitHub approval review with the message in the review body. Address the author by their actual `@login`.

   - With no findings, use wording close to “@author, I reviewed and approve this PR.”
   - With findings, use wording close to “@author, I reviewed and approve this PR. I'd like you to consider the findings my agent brought up.” Follow with the findings that still stand, preserving their substance and any relevant file references. Include each finding's original severity label (`[P0]` through `[P3]`) when the review assigned one.

4. Report the PR link and whether GitHub accepted the approval. If the submission outcome is unclear, check the PR's reviews before retrying.
