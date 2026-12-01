// The acceptance scenario with the real agents, through the app (browser → server → `opencode` with its configured
// model). PR pytorch/pytorch#102 of the e2e server is the acceptance repository (tests/acceptance/evidence_repo.py):
// at X the PR adds submit_fast, which sends A+B without C (FlagLink 1.2 §3.3 prohibits it); Y fixes it.
//
//  1. "unverified": a handoff for X that leaves the bypass unverified (no proof) → Agent review at X
//  2. "none":       no handoff → Agent review at X
//  3. "real":       the Implementation Agent writes the handoff in PR Development ("Write handoff") → Agent review at X
//  4. "y":          the PR moves to Y → Agent review again: the bypass finding is resolved
//
// 1 and 2 show that the reviewer finds the violation on its own (its own evidence, Block merge); every review runs in
// a new agent session. Results (rounds, handoffs, checks, screenshots) go to $WAW_IN_APP_OUT (/tmp/opencode/in-app-run).
//   ln -s ../../frontend/node_modules tests/acceptance/node_modules   # once, like tests/frontend
//   cd frontend; npm run build; npx playwright test -c playwright.in-app.config.ts
import { expect, test, Page } from "@playwright/test";
import * as fs from "fs";
import * as path from "path";

const OUT = process.env.WAW_IN_APP_OUT || "/tmp/opencode/in-app-run";
const LONG = 60 * 60_000; // one agent turn
const API = "/api/v1/github/pr/pytorch/pytorch/102";

type Ev = { kind: string; path?: string; start_line?: number; commit?: string; reused?: unknown; clause?: string };
type Finding = { id: string; summary: string; state: string; action: string; status: string; contract?: { conclusion?: string } | null;
  steps: { id: string; text: string; status: string; evidence: Ev[] }[]; resolution?: { commit?: string } | null };
type Round = { id: string; target_commit: string; handoff_commit: string | null; findings: Finding[]; warnings: string[]; changes: Record<string, string[]> };
type Info = { x: string; y: string; checkout: string };

const results: Record<string, unknown> = {};
const save = () => fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify(results, null, 1));

function check(name: string, scenario: string, ok: boolean, detail?: unknown) {
  const checks = ((results[scenario] as Record<string, unknown>).checks ??= {}) as Record<string, unknown>;
  checks[name] = detail === undefined ? ok : { ok, detail };
  save();
  expect.soft(ok, `${scenario}: ${name}`).toBe(true);
}

async function signIn(page: Page) {
  await page.goto("/");
  const opts = await (await page.request.get("/api/v1/auth/options")).json();
  if (opts.github_setup) { // first start: GitHub is set up through the app manifest flow, which signs in
    await page.getByTestId("login-github").click();
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
    return;
  }
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function scenario(page: Page, q: string): Promise<Info> {
  return (await (await page.request.get(`/fake-github/evidence-scenario?${q}`)).json()) as Info;
}

/** Open #102 afresh (the queue shows drafts), wait until its head is fetched into the local checkout. */
async function openPr(page: Page, head: string, checkout: string) {
  await page.goto("/");
  await page.evaluate(() => localStorage.setItem("waw.reviews.drafts", "1"));
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const local = page.getByTestId("pr-local-repo");
  await page.waitForTimeout(3000); // the PR tab comes back after a reload
  if (!(await local.isVisible())) {
    const row = page.locator('[data-testid="review-pr"][data-number="102"] .review-pr-title');
    for (let i = 0; i < 3 && !(await row.isVisible()); i++) { // the queue may be closed or folded
      await page.getByTestId("activity-reviews").click();
      await page.waitForTimeout(1000);
    }
    await row.click();
  }
  await expect(local).toBeVisible({ timeout: 20000 });
  if ((await local.getAttribute("data-state")) === "none") { // connect the checkout, as a user would
    await local.click();
    await page.getByTestId("pr-local-repo-path").fill(checkout);
    await page.getByTestId("pr-local-repo-save").click();
  }
  await expect(local).toHaveAttribute("data-state", "done", { timeout: 120_000 });
  await expect(local).toContainText(`PR at ${head.slice(0, 7)}`);
  if (await page.getByTestId("pr-wiki-use").isVisible()) await page.getByTestId("pr-wiki-use").click();
  await expect(page.getByTestId("pr-wiki-select")).toBeVisible({ timeout: 15000 });
}

/** Agent review from the PR tab, in a new agent session; the new round. */
async function agentReview(page: Page, name: string, before: number): Promise<Round> {
  await page.getByTestId("pr-agent-review").click();
  await expect(page.getByTestId("selection-question")).toHaveValue(/Review this pull request/);
  await page.getByTestId("selection-session").selectOption("new");
  const t0 = Date.now();
  await page.getByTestId("selection-send").click();
  await expect(page.getByTestId("pr-agent-reviewing")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("pr-agent-reviewing")).toHaveCount(0, { timeout: LONG });
  await expect(page.getByTestId("pr-agent-review-failed")).toHaveCount(0);
  const answer = await page.locator('[data-testid="message-agent"][data-status="completed"]').last().innerText().catch(() => "");
  fs.writeFileSync(path.join(OUT, `${name}.answer.md`), answer);
  const ev = await (await page.request.get(`${API}/evidence`)).json();
  fs.writeFileSync(path.join(OUT, `${name}.evidence.json`), JSON.stringify(ev, null, 1));
  const rounds = ev.rounds as Round[];
  results[name] = { minutes: Math.round((Date.now() - t0) / 6000) / 10, rounds: rounds.length };
  expect(rounds.length, `${name}: a new round`).toBe(before + 1);
  const r = rounds[rounds.length - 1];
  Object.assign(results[name] as object, {
    round: r.id, target_commit: r.target_commit, handoff_commit: r.handoff_commit, changes: r.changes, warnings: r.warnings,
    findings: r.findings.map((f) => ({ id: f.id, state: f.state, action: f.action, status: f.status, summary: f.summary, contract: f.contract?.conclusion ?? null })),
  });
  save();
  return r;
}

const isBypass = (f: Finding) => /submit_fast|_forward|fast path/i.test(f.summary + JSON.stringify(f.steps));
const inBypassCode = (e: Ev) => e.kind === "source" && (e.path === "lib/launch.py" || e.path === "lib/helpers.py");

/** At X: the reviewer reports the bypass as a violation that blocks merge, with evidence it can show at X. */
async function checkAtX(page: Page, name: string, r: Round, info: Info, independent: boolean): Promise<Finding | undefined> {
  check("pinned to X", name, r.target_commit === info.x, r.target_commit);
  const open = r.findings.filter((f) => f.state !== "resolved" && isBypass(f));
  const f = open.find((x) => x.action === "block_merge") ?? open[0];
  check("a finding on the submit_fast bypass", name, !!f, open.map((x) => x.id));
  if (!f) return undefined;
  const evs = f.steps.flatMap((s) => s.evidence);
  check("it blocks merge", name, f.action === "block_merge", f.action);
  check("observed (not only suspected)", name, f.status === "observed", f.status);
  check("its contract conclusion is a violation", name, f.contract?.conclusion === "violation", f.contract?.conclusion);
  check("cites the specification clause (spec/FLAGS.md)", name, evs.some((e) => e.kind === "spec" || e.path === "spec/FLAGS.md"));
  check("every observed step has evidence", name, f.steps.every((s) => s.status !== "observed" || s.evidence.length > 0));
  const own = evs.filter((e) => inBypassCode(e) && !e.reused);
  check(independent ? "its own source evidence for the bypass (not taken from the handoff)" : "source evidence for the bypass", name, own.length > 0,
    own.map((e) => `${e.path}:${e.start_line}@${(e.commit ?? "").slice(0, 7)}`));

  // the UI: the finding in the findings window, a step opens the cited lines at X
  await page.getByTestId("ev-open").click();
  const box = page.getByTestId("ev-findings");
  await expect(box).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("ev-round-target")).toContainText(info.x.slice(0, 12));
  const card = box.locator(`[data-testid="ev-finding"][data-finding="${f.id}"]`);
  await expect(card).toBeVisible();
  if (f.action === "block_merge") await expect.soft(card.getByTestId("ev-action")).toHaveText("Block merge");
  const step = f.steps.find((s) => s.evidence.some(inBypassCode)) ?? f.steps.find((s) => s.evidence.length);
  if (step) {
    await card.locator(`[data-step="${step.id}"]`).getByTestId("ev-step-open").click();
    const e = step.evidence[0];
    await expect(page.getByTestId("ev-panel")).toBeVisible();
    await expect(page.getByTestId("ev-loading")).toHaveCount(0, { timeout: 30000 });
    await expect.soft(page.getByTestId("ev-path")).toContainText(e.path ?? "");
    await expect.soft(page.getByTestId("ev-line-hl").first()).toBeVisible();
    const shown = (await page.getByTestId("ev-commit").innerText()).trim();
    check("a step opens the cited lines at the cited commit", name, !!e.commit && e.commit.startsWith(shown), { step: step.id, commit: shown, path: e.path });
  }
  await page.screenshot({ path: path.join(OUT, `${name}.evidence.png`) });
  await page.keyboard.press("Escape");
  await page.getByTestId("ev-findings-close").click();
  // its comment (a line comment in Files, else a general comment in the Overview): Details opens this finding
  await page.getByTestId("pr-tab-files").click();
  let draft = page.locator(`[data-testid="pr-draft"][data-finding="${f.id}"]`).first();
  await page.waitForTimeout(2000);
  if (!(await draft.count())) {
    await page.getByTestId("pr-tab-overview").click();
    draft = page.getByTestId("pr-general-drafts").locator(`[data-testid="pr-draft"][data-finding="${f.id}"]`).first();
    await page.waitForTimeout(2000);
  }
  const hasDraft = (await draft.count()) > 0;
  check("the finding has an agent comment", name, hasDraft);
  if (hasDraft) {
    await draft.scrollIntoViewIfNeeded();
    fs.writeFileSync(path.join(OUT, `${name}.comment.txt`), await draft.innerText());
    await page.screenshot({ path: path.join(OUT, `${name}.comment.png`) });
    await draft.getByTestId("pr-draft-details").click();
    await expect.soft(page.locator(`[data-testid="ev-finding"][data-finding="${f.id}"]`)).toHaveClass(/focused/);
    await page.getByTestId("ev-findings-close").click();
  }
  await page.getByTestId("pr-tab-overview").click();
  return f;
}

test("in-app real agents: independent review (with an unverified handoff, without one), the Implementation Agent's handoff, the fix at Y", async ({ page }) => {
  fs.mkdirSync(OUT, { recursive: true });
  await signIn(page);

  // 1. a handoff that leaves the bypass unverified: the reviewer has to check it itself
  let info = await scenario(page, "fresh=1&handoff=scripted");
  results.repo = info;
  await openPr(page, info.x, info.checkout);
  let r = await agentReview(page, "1-unverified-handoff-X", 0);
  check("the review had the handoff for X", "1-unverified-handoff-X", r.handoff_commit === info.x, r.handoff_commit);
  await checkAtX(page, "1-unverified-handoff-X", r, info, true);

  // 2. no handoff at all
  info = await scenario(page, "fresh=1");
  await openPr(page, info.x, info.checkout);
  r = await agentReview(page, "2-no-handoff-X", 0);
  check("the review had no handoff", "2-no-handoff-X", !r.handoff_commit, r.handoff_commit);
  await checkAtX(page, "2-no-handoff-X", r, info, true);

  // 3. the Implementation Agent writes the handoff in PR Development, then the review at X gets it
  info = await scenario(page, "fresh=1");
  await openPr(page, info.x, info.checkout);
  await page.getByTestId("pr-develop").click();
  await expect(page.getByTestId("dev-source")).toHaveValue(info.checkout, { timeout: 15000 });
  await page.getByTestId("dev-create").click();
  await expect(page.getByTestId("dev-item").first()).toHaveAttribute("data-status", "ready", { timeout: 120_000 });
  await expect(page.getByTestId("dev-agent")).toBeVisible({ timeout: 30000 });
  await page.getByTestId("dev-kind").selectOption("handoff");
  await page.getByTestId("dev-input").fill("Write the implementation handoff for the reviewer for this pull request's head commit.");
  const t0 = Date.now();
  await page.getByTestId("dev-send").click();
  await page.getByTestId("dev-view-all").click(); // no file is open: the task is listed under All
  const reply = page.locator('[data-testid="dev-task"]').last().locator('[data-testid="message-agent"][data-status="completed"]');
  await expect(reply).toBeVisible({ timeout: LONG });
  // the handoff is stored just after the turn ends
  type H = { commit: string; source: string; handoff: Record<string, unknown> };
  let hs: H[] = [];
  await expect.poll(async () => {
    hs = (await (await page.request.get(`${API}/evidence`)).json()).handoffs as H[];
    return hs.some((x) => x.commit === info.x);
  }, { timeout: 120_000 }).toBe(true);
  await expect.soft(reply).toContainText(/Handoff recorded/, { timeout: 60_000 }); // the panel reloads after the turn
  fs.writeFileSync(path.join(OUT, "3-handoff.answer.md"), await reply.innerText().catch(() => ""));
  fs.writeFileSync(path.join(OUT, "3-handoff.json"), JSON.stringify(hs, null, 1));
  const h = hs.find((x) => x.commit === info.x);
  const ho = (h?.handoff ?? {}) as { unverified_scope?: string[]; claims?: { text: string; status: string }[] };
  results["3-handoff"] = { minutes: Math.round((Date.now() - t0) / 6000) / 10, source: h?.source, unverified_scope: ho.unverified_scope,
    claims: (ho.claims ?? []).map((c) => [c.text, c.status]) };
  results["3-handoff-X"] = {};
  check("the Implementation Agent's handoff is recorded for X", "3-handoff-X", !!h && h.source.startsWith("dev:"), h?.source);
  const fastSeen = /fast/i.test(JSON.stringify(ho.unverified_scope ?? [])) || (ho.claims ?? []).some((c) => /fast/i.test(c.text));
  check("it covers the bypass (unverified, or proven)", "3-handoff-X", fastSeen);
  await openPr(page, info.x, info.checkout);
  r = await agentReview(page, "3-review-X", 0);
  check("the review had the Implementation Agent's handoff", "3-review-X", r.handoff_commit === info.x, r.handoff_commit);
  const fx = await checkAtX(page, "3-review-X", r, info, false);

  // 4. the fix at Y: a new round; the bypass finding (same id) is resolved, with evidence at Y
  info = await scenario(page, "head=y");
  await openPr(page, info.y, info.checkout);
  r = await agentReview(page, "4-review-Y", 1);
  check("pinned to Y", "4-review-Y", r.target_commit === info.y, r.target_commit);
  const fy = fx && r.findings.find((f) => f.id === fx.id);
  check("the bypass finding keeps its id", "4-review-Y", !!fy, fx?.id);
  if (fx && fy) {
    check("it is resolved", "4-review-Y", fy.state === "resolved" && (r.changes.resolved ?? []).includes(fx.id), fy.state);
    await page.getByTestId("ev-open").click();
    const card = page.locator(`[data-testid="ev-finding"][data-finding="${fx.id}"]`);
    await expect.soft(card.getByTestId("ev-resolved")).toContainText(`Resolved at ${info.y.slice(0, 12)}`, { timeout: 15000 });
    await page.screenshot({ path: path.join(OUT, "4-review-Y.resolved.png") });
    await page.getByTestId("ev-findings-close").click();
  }

  // the agent sessions the run made (to remove them from opencode afterwards)
  results.sessions = await (await page.request.get("/api/v1/agent-sessions")).json().catch(() => null);
  save();
});
