import { ACTION_LABEL, baseMismatch, can, issueBlocked, type Item, missingLaunch, releases, type Repo, stale, verifiedHead } from "./engineeringApi";

export function attemptLimit(item: Item) {
  return item.attempts_left ? "" : "Attempt limit reached. Review Attempts per item in Automation or finish the work manually.";
}

// Wording only. The server has already decided which actions are available.
const queueAdvice: Record<string, string> = {
  issue_labels: "Review the labels, then choose Queue to override the filter.",
  selection_changed: "Review the labels, then choose Queue to override the filter.",
  issue_read_failed: "Restore GitHub access, then choose Queue.",
  authority_changed: "Choose Queue to authorize a new launch yourself.",
  settings_changed: "Review repository settings, then choose Queue.",
  blocked: "Check capacity, dependencies and conflicts, then choose Queue.",
  budget: "Check usage and token limits before choosing Queue.",
  team_unavailable: "Choose an available team in Teams before choosing Queue.",
  base_fetch_failed: "No attempt was used. Check the remote branch and checkout access, then choose Queue.",
  base_unknown: "Choose Queue for fresh verification.",
  revision_changed: "Restore the PR and access on GitHub, then choose Refresh before Queue.",
};

export function nextStep(item: Item, repo?: Repo) {
  const code = item.reason_code;
  if (item.launching) return "Launching in Studio. Wait for the launch to finish.";
  if (!item.actions.length) return "Another operation is in progress. Wait for it to finish.";
  if (item.status === "merged") return;
  const queue = can(item, "queue"), abandon = can(item, "abandon");
  const refresh = can(item, "refresh") ? "Choose Refresh to check the current state." : undefined;
  if (item.candidates.length && abandon) return "Inspect every candidate before choosing Abandon" + (code === "candidate_confirmation" ? " again." : ".") + " Only an owner can start detachment. A changed set found by Refresh requires two new Abandon requests. To identify your PR instead, restore the marker only on your own PR and choose Refresh.";
  if (item.observation_data.absent && item.observation_data.remote_head === null && queue && releases(item))
    return "No PR or branch found. Choose Release to restore verified status" + (can(item, "revise") ? " or Request revision to change the work" : "") + ".";
  if (code === "observation_stale" || code === "observation_changed") {
    const step = queue && item.held_from === "merged" ? "Choose Release to accept the verified merge."
      : abandon ? "Choose Abandon to confirm detachment." : refresh ? "Choose Refresh to check again." : "Review the current item before continuing.";
    return `Inspect the current observation on GitHub. ${step}`;
  }
  if (code === "identity_unconfirmed") return "Inspect the PR and its marker on GitHub, then choose Refresh." + (abandon ? " Choose Abandon to start detachment." : "");
  if (item.publication_pending) {
    if (code === "absence_unconfirmed") return "Choose Refresh to check GitHub again.";
    if (code === "branch_only" && abandon) return "Inspect the branch on GitHub. Choose Refresh or confirm the same observation with Abandon.";
    return "Publication unresolved. Inspect GitHub and choose Refresh. Restore the marker only on your own PR and select its number if needed.";
  }
  if (item.status === "closed") return "Reopen the issue on GitHub, then choose Sync issues in Repositories.";
  if (code === "attempt_unknown") return "Repair the reservation before checking Studio.";
  if (missingLaunch(item)) {
    if (code === "studio_unavailable") return "Restore Studio access, then choose Refresh.";
    if (!can(item, "release-launch")) return "Inspect Studio, then choose Refresh.";
    if (!item.run_key || code === "snapshot_missing") return "Inspect Studio, then choose Refresh to find the mission by attempt or Release launch if there is none.";
    if (code === "recovery_blocked" || code === "replay_failed") return "Automatic replay has stopped. Inspect Studio, then choose Refresh to retry or attach. Choose Release launch only after confirming absence.";
    if (repo?.paused) return "Refresh can find an existing mission while paused. Resume in Automation to retry the same launch, or choose Release launch if there is none.";
    return "The slot and conflict keys remain reserved. Inspect Studio, then choose Refresh to recover the same attempt. If recovery fails and there is no mission, choose Release launch.";
  }
  if (item.intent && !item.pr_number) return "Wait for the GitHub operation to finish, then refresh the workspace.";
  if (item.intent) return `GitHub: ${ACTION_LABEL[item.intent]} in progress or interrupted. Once the action stops, choose Refresh on this item to reconcile with GitHub before making changes.`;
  if (item.merge_queued) return "Merge pending. Refresh to check whether GitHub has merged the PR.";
  if (code === "mission_read_failed") return "Restore Studio access, then choose Refresh.";
  if (item.status === "running") return "Choose Refresh to inspect the mission.";
  if (code === "confirmation_pending" || (code === "github_error" && item.pr_state === "merged")) return "Choose Refresh to confirm the merge again.";
  if (code === "github_error" && item.pr_state === "closed") return "Choose Refresh to confirm the closed PR again.";
  if (queue && item.held_from === "merged") return code === "merge_description_changed" ? "Inspect the edited title and body on GitHub before choosing Release." : "Choose Release to accept the verified merge and unblock dependent items.";
  if (abandon && code === "closed_head_changed") return "Inspect the changed head on GitHub before choosing Abandon.";
  if (abandon && item.pr_state === "closed") return "This closed PR still reserves conflict keys. Reopen it on GitHub and choose Refresh, or choose Abandon to release them.";
  if (abandon && item.pr_state === "merged") return "Inspect the disputed merge on GitHub. Choose Abandon to release conflict keys without satisfying dependent items.";
  if (baseMismatch(item, repo)) return `This PR targets ${item.pr_base || "an unknown base"}. Restore the base to ${repo?.base} on GitHub, then choose Refresh.`;
  if ((issueBlocked(item) || code === "issue_unavailable") && !releases(item)) return "Check the issue location and access on GitHub. Reopen or unlock it if needed, then choose Sync issues in Repositories.";
  if (code === "head_changed" || (item.status === "held" && item.held_from !== "verified" && stale(item))) return "Restore the published head on GitHub and choose Refresh, or close the PR and choose Refresh to abandon it.";
  if (code === "revision_read_failed") return (item.revision_instructions ? "Your revision instructions are saved. " : "") + "Restore the PR and access on GitHub, then choose Refresh.";
  if (code === "finished_read_failed") return "Inspect the PR and choose Refresh.";
  if (["pr_read_failed", "github_error", "ready_failed", "merge_failed"].includes(code)) return refresh ? "Resolve the GitHub problem, then choose Refresh." : "Check GitHub access and the repository settings.";
  if (queue && releases(item)) {
    if (code === "publication_refused") return "Correct the publication problem, then choose Release to restore verified status.";
    if (code === "feedback_changed" || code === "automatic_merge_failed") return "Inspect the PR and choose Refresh before Release.";
    if (code === "pr_restored" || code === "pr_reopened") return "Choose Release to resume work.";
    if (item.held_from === "verified") return item.pr_number ? "Inspect the branch and PR on GitHub. Choose Refresh to check again or Release to restore verified status." : "Check GitHub, then Release to restore verified status.";
    if (code === "feedback_oversized") return can(item, "revise") ? "Revise manually or correct the feedback on GitHub, then choose Refresh and Release." : "Correct the feedback on GitHub, then choose Refresh and Release.";
    if (code === "feedback_exhausted") return "Check Attempts per item in Automation or finish the PR on GitHub.";
    if (verifiedHead(item)) return "Check GitHub, then choose Release to resume review.";
  }
  if (!verifiedHead(item) && (item.status === "review" || item.held_from === "review")) return "The verified commit, published commit and PR head must match. Choose Refresh before continuing.";
  if (can(item, "retry")) return "Choose Retry to start the next attempt.";
  if (code === "dependency") return "Wait for the required items to merge.";
  if (code === "conflict") return "Land or abandon the conflicting work.";
  if (code === "feedback_withdrawn") return can(item, "revise") ? "Review the PR on GitHub before requesting another revision." : "Review the PR on GitHub.";
  if (queue) {
    if (Object.prototype.hasOwnProperty.call(queueAdvice, code)) return queueAdvice[code];
    if (code === "pr_restored" || code === "pr_reopened") return "Choose Queue to resume work.";
    if (code === "branch_taken") return abandon ? "Choose Queue for a fresh attempt on a new branch, or Abandon to discard this work." : "Choose Queue for a fresh attempt on a new branch.";
    if (item.held_from === "backlog") return "Choose Queue to start a new attempt.";
    if (item.status === "held") return "Resolve the hold reason, then choose Queue.";
    if (item.status === "backlog") return "Choose Queue to schedule this item.";
  }
  if (item.status === "queued") return repo?.paused ? "Resume in Automation to allow dispatch." : can(item, "hold") ? "Choose Hold to stop dispatch." : refresh;
  if (can(item, "publish")) return "Choose Publish to send the verified work to GitHub.";
  if (item.status === "verified") return !item.branch && abandon ? "No branch to publish. Choose Abandon to release the work." : refresh;
  if (can(item, "ready")) return "Choose Mark ready for review in Pull requests.";
  if (can(item, "merge")) return "Review the PR on GitHub before choosing Merge.";
  if (item.status === "review" && item.pr_state === "conflict") return "Resolve the conflict on GitHub, then choose Refresh.";
  if (item.status === "review") return `Refresh to check the verified head, passing CI${repo?.mode === "automatic" ? ", current approval" : ""} and resolved feedback before merging.`;
  const limit = attemptLimit(item);
  if (!limit || releases(item)) return refresh;
  if (item.pr_number) return `${limit} Close the PR on GitHub, then choose Refresh to check its state.`;
  return limit + (abandon ? " Choose Abandon to release the conflict keys and unlock settings for this work." : "");
}
