/** Agent learning enforcement: the distiller's suggested kind (lint / test / CI / prompt), your override and
 * acceptance, the read-only enforcement draft, warning-first recording with evidence and false positives, and the
 * handoff of the draft to a PR Development workspace.
 *
 * Most tests sign in with GitHub (the Reviews page needs it) and answer the Agent learning API from a state of their
 * own (page.route, shaped as the backend answers), so the lessons of one test are never seen by another. The
 * integration test drives the real backend with a lesson for a repository of its own (and deletes it); the handoff
 * test makes (and removes) a PR Development workspace with a branch name of its own. */
import { expect, test, type Page, type Route } from "@playwright/test";
import crypto from "crypto";
import fs from "fs";

const E2E_PORT = new URL(process.env.WAW_E2E_URL || "http://127.0.0.1:8799").port || "80";

test.use({ viewport: { width: 1500, height: 1000 } });

// the account's layout (which sidebar list is open, …) is kept on the server for every test signed in as it: these
// tests keep theirs in the page (an empty account layout, changes never sent), so opening Reviews here never folds
// or opens it for a test running beside them on the same server
test.beforeEach(async ({ page }) => {
  await page.route(/\/api\/v1\/ui-state(\?.*)?$/, (r) => r.fulfill({ status: 200, contentType: "application/json",
    body: JSON.stringify(r.request().method() === "GET" ? { state: {} } : { ok: true }) }));
});

/** First "Continue with GitHub" on the login page sets it up (app manifest flow against the fake GitHub). */
async function signIn(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-github").click(); // the first time: "Create GitHub App" → "Authorize" → back, signed in
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

type Lesson = Record<string, unknown> & { id: string };
const uid = () => crypto.randomBytes(4).toString("hex");
const lesson = (id: string, over: Record<string, unknown>): Lesson => ({
  id, scope: "e2e-org/enforce", paths: [], text: `Lesson ${id}`, status: "active", source: "distilled", rationale: "", evidence_cases: 0, evidence: "",
  replaces: null, replaces_text: null, used: 0, confirmed: 0, contradicted: 0, flagged: null, created_at: null, updated_at: null,
  kind: "prompt", suggested_kind: null, kind_reviewed: true, enforcement: "prompt", draft: "", false_positives: 0, revision: "r1", ...over,
});

/** The Agent learning API of one test: its lessons, and every change the page asked for. */
function fakeLearning(page: Page, lessons: Lesson[]) {
  const calls: { method: string; url: string; body: any }[] = [];
  let rev = 1;
  const overview = () => ({
    settings: { enabled: true, auto: false, reviewers: false, model: { mode: "agent", provider: null, model: null, variant: null }, max_lessons: 20, max_chars: 4000, examples: 2, min_cases: 2 },
    state: { running: false, error: null, last_run: null, last: null }, pending_cases: 0, lessons,
    proposed: lessons.filter((l) => l.status === "proposed").length, flagged: 0, stats: {}, reasons: {},
  });
  const json = (r: Route, body: unknown, status = 200) => r.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
  const ready = page.route(/\/api\/v1\/review-learning(\/.*)?$/, async (r) => {
    const req = r.request();
    const url = new URL(req.url()).pathname.replace("/api/v1", "");
    const body = req.postData() ? JSON.parse(req.postData()!) : null;
    if (req.method() !== "GET") calls.push({ method: req.method(), url, body });
    if (url === "/review-learning") return json(r, overview());
    if (url === "/review-learning/summary") return json(r, { proposed: overview().proposed, flagged: 0, running: false });
    const m = /^\/review-learning\/lessons\/([^/]+)(\/enforcement)?$/.exec(url);
    const l = m && lessons.find((x) => x.id === m[1]);
    if (!l) return json(r, { error: { code: "not_found", message: "no such lesson" } }, 404);
    if (req.method() === "PATCH" && !m![2]) {
      const { revision, ...change } = body;
      if (revision !== undefined && revision !== l.revision) return json(r, { error: { code: "LESSON_CHANGED", message: "The lesson changed meanwhile." } }, 409);
      if (change.kind && change.kind !== l.kind) l.enforcement = change.kind === "prompt" ? "prompt" : "candidate";
      if (change.kind) Object.assign(l, { suggested_kind: null, kind_reviewed: true });
      if (change.status === "active" && l.status === "proposed") l.kind_reviewed = true;
      Object.assign(l, change);
      l.revision = `r${++rev}`;
      return json(r, l);
    }
    if (req.method() === "POST" && m![2]) {
      if (body.revision !== l.revision) return json(r, { error: { code: "conflict", message: "The lesson changed meanwhile." } }, 409);
      if (body.action === "generate") {
        l.enforcement = "generated";
        l.draft = "## Existing tooling\n\nThe repository lints with `ruff`.\n\n## Proposed rule\n\n```python\ndef check(node): ...\n```\n\n"
          + "## Positive example\n\n`torch.empty(n)`\n\n## Negative example\n\n`torch.zeros(n)`\n\n## Validation\n\nRun `ruff check` on both examples.";
      } else if (body.action === "blocking" && (l.false_positives as number) > 0) {
        return json(r, { error: { code: "FALSE_POSITIVES", message: "the check has false positives" } }, 409);
      } else if (body.action === "warning" || body.action === "blocking") {
        l.enforcement = body.action;
        l.evidence = body.evidence;
      } else if (body.action === "feedback") {
        l.false_positives = body.false_positives;
        if (body.false_positives > 0 && l.enforcement === "blocking") l.enforcement = "warning";
        if (body.evidence) l.evidence = body.evidence;
      } else if (body.action === "reset") {
        Object.assign(l, { enforcement: "candidate", draft: "", evidence: "", false_positives: 0 });
      }
      l.revision = `r${++rev}`;
      return json(r, l);
    }
    return json(r, l);
  });
  return { calls, ready };
}

async function openLearning(page: Page) {
  // the Reviews list may be shown already (the sidebar is remembered for the account): a click would fold it
  const settings = page.getByTestId("reviews-settings");
  await expect(async () => {
    if (!(await settings.isVisible())) await page.getByTestId("activity-reviews").click();
    await expect(settings).toBeVisible({ timeout: 3000 });
  }).toPass({ timeout: 20000 });
  if ((await settings.getAttribute("aria-pressed")) !== "true") await settings.click();
  await page.getByTestId("reviews-settings-learning").click();
  return page.getByTestId("learning-settings");
}

test("agent learning: the suggested enforcement kind can be changed before accepting; undecided kinds (from before kinds, or with a later suggestion) wait for your decision", async ({ page }) => {
  const id = uid();
  const { calls, ready } = fakeLearning(page, [
    lesson(`p-${id}`, { status: "proposed", text: "Never call torch.empty in kernels.", kind: "lint", kind_reviewed: false, enforcement: "candidate", rationale: "Discarded thrice.", revision: "p1" }),
    // stored before enforcement kinds: the backend answers it as an unreviewed prompt lesson
    lesson(`o-${id}`, { text: "Ask why a guard is needed.", kind_reviewed: false, evidence_cases: 0 }),
    // added without a kind (so not decided by you): a later distill suggests a test — it never does for a decided kind
    lesson(`n-${id}`, { text: "Kernels need an XPU test.", source: "manual", kind_reviewed: false, suggested_kind: "test", revision: "n1" }),
  ]);
  await ready;
  await signIn(page);
  const box = await openLearning(page);
  await box.getByTestId("learning-filter-proposed").click();
  const proposed = box.getByTestId("learning-lesson").filter({ hasText: "Never call torch.empty" });
  await expect(proposed.getByTestId("learning-kind-row")).toContainText("Suggested enforcement:");
  await expect(proposed.getByTestId("learning-kind")).toHaveValue("lint");
  await expect(proposed.getByTestId("learning-enforcement")).toHaveCount(0); // not before you accept it
  await proposed.getByTestId("learning-kind").selectOption("test");
  await expect.poll(() => calls.find((c) => c.method === "PATCH" && c.body.kind)?.body).toEqual({ kind: "test", revision: "p1" });
  await expect(proposed).toHaveAttribute("data-kind", "test");
  await expect(proposed.getByTestId("learning-kind-row")).toContainText("Enforce as:"); // your decision now
  await proposed.getByTestId("learning-accept").click();
  expect(calls.at(-1)!.body).toMatchObject({ status: "active", revision: expect.stringMatching(/^r\d+$/) });
  await box.getByTestId("learning-filter-active").click();
  const accepted = box.getByTestId("learning-lesson").filter({ hasText: "Never call torch.empty" });
  await expect(accepted).toHaveAttribute("data-enforcement", "candidate");
  await expect(accepted.getByTestId("learning-enforcement-state")).toHaveText("candidate");
  await expect(accepted.getByTestId("learning-enforcement")).toContainText("still enforced only by the agent's review prompts");
  await expect(accepted.getByTestId("learning-enforcement-note")).toContainText("the app does not run, watch or verify the check");
  // the old lesson: contextual, no enforcement, its kind not yet decided: confirm it as it is
  const old = box.getByTestId("learning-lesson").filter({ hasText: "Ask why a guard is needed." });
  await expect(old).toHaveAttribute("data-kind", "prompt");
  await expect(old.getByTestId("learning-kind-row")).toHaveAttribute("data-reviewed", "false");
  await expect(old.getByTestId("learning-enforcement")).toHaveCount(0);
  await expect(old.getByTestId("learning-evidence")).toHaveCount(0); // no review cases behind it
  await old.getByTestId("learning-kind-confirm").click();
  await expect(old.getByTestId("learning-kind-row")).toHaveAttribute("data-reviewed", "true");
  expect(calls.at(-1)!.body).toEqual({ kind: "prompt", revision: "r1" });
  // a newer suggestion: dismissed keeps the kind; you may still reclassify it yourself
  const later = box.getByTestId("learning-lesson").filter({ hasText: "Kernels need an XPU test." });
  await expect(later.getByTestId("learning-kind-row")).toHaveAttribute("data-reviewed", "false");
  await expect(later.getByTestId("learning-kind-suggestion")).toContainText("Behavioural — a test");
  await expect(later.getByTestId("learning-kind-confirm")).toHaveCount(0); // Keep does that
  await later.getByTestId("learning-kind-dismiss").click();
  await expect(later.getByTestId("learning-kind-suggestion")).toHaveCount(0);
  await expect(later.getByTestId("learning-kind-row")).toHaveAttribute("data-reviewed", "true");
  expect(calls.at(-1)!.body).toEqual({ kind: "prompt", revision: "n1" });
  await expect(later).toHaveAttribute("data-kind", "prompt");
  await later.getByTestId("learning-kind").selectOption("ci");
  await expect(later).toHaveAttribute("data-enforcement", "candidate");
  await expect(later.getByTestId("learning-generate")).toBeVisible();
});

test("agent learning: draft a check read-only, record it as a warning with evidence, block only without false positives, demote and reset", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const id = uid();
  const { calls, ready } = fakeLearning(page, [lesson(`c-${id}`, { text: "Prefer torch.zeros over torch.empty.", kind: "lint", enforcement: "candidate", revision: "r1" })]);
  await ready;
  await signIn(page);
  const box = await openLearning(page);
  const l = box.getByTestId("learning-lesson").filter({ hasText: "Prefer torch.zeros" });
  await expect(l.getByTestId("learning-mark-blocking")).toHaveCount(0); // warning first
  await expect(l.getByTestId("learning-generate")).toContainText("Draft the check");
  await l.getByTestId("learning-generate").click();
  await expect(l.getByTestId("learning-draft")).toContainText("Positive example");
  await expect(l.getByTestId("learning-draft")).toContainText("Negative example");
  await expect(l.getByTestId("learning-draft")).toContainText("Run ruff check on both examples");
  await expect(l.getByTestId("learning-enforcement-state")).toHaveText("draft ready");
  expect(calls.find((c) => c.url.endsWith("/enforcement"))!.body).toEqual({ action: "generate", revision: "r1" });
  await l.getByTestId("learning-draft-copy").click();
  await expect(l.getByTestId("learning-draft-copied")).toHaveText("Copied");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain("Warning first");
  expect(copied).toContain("Do not merge it and do not make the check blocking");
  expect(copied).toContain("Prefer torch.zeros over torch.empty.");
  expect(copied).toContain("## Proposed rule");
  // recorded as a warning: evidence is required
  await l.getByTestId("learning-mark-warning").click();
  await expect(l.getByTestId("learning-enforce-save")).toBeDisabled();
  await l.getByTestId("learning-proof").fill("https://github.com/e2e-org/enforce/pull/7");
  await l.getByTestId("learning-enforce-save").click();
  await expect(l).toHaveAttribute("data-enforcement", "warning");
  await expect(l.getByTestId("learning-enforcement")).toContainText("stays in the agent's review prompts until it blocks");
  await expect(l.getByTestId("learning-enforcement-evidence")).toContainText("pull/7");
  await expect(l.getByTestId("learning-kind")).toBeDisabled();
  await expect(l.getByTestId("learning-off")).toBeDisabled(); // frozen while a verified check enforces it
  await expect(l.getByTestId("learning-delete")).toBeDisabled();
  // false positives: no blocking until they are fixed (recorded as 0)
  await l.getByTestId("learning-feedback").click();
  await l.getByTestId("learning-fp-count").fill("2");
  await l.getByTestId("learning-proof").fill("flags torch.empty_like in tests");
  await l.getByTestId("learning-enforce-save").click();
  await expect(l.getByTestId("learning-false-positives")).toContainText("2 false positive(s) recorded — fix the check");
  expect(calls.filter((c) => c.url.endsWith("/enforcement")).at(-1)!.body).toMatchObject({ action: "feedback", false_positives: 2, evidence: "flags torch.empty_like in tests" });
  await expect(l.getByTestId("learning-mark-blocking")).toBeDisabled();
  await l.getByTestId("learning-feedback").click();
  await l.getByTestId("learning-fp-count").fill("0");
  await l.getByTestId("learning-enforce-save").click();
  await expect(l.getByTestId("learning-mark-blocking")).toBeEnabled();
  await l.getByTestId("learning-mark-blocking").click();
  await expect(l.getByTestId("learning-blocking-note")).toContainText("out of the agent's review prompts");
  await l.getByTestId("learning-proof").fill("https://github.com/e2e-org/enforce/actions/runs/9");
  await l.getByTestId("learning-enforce-save").click();
  await expect(l).toHaveAttribute("data-enforcement", "blocking");
  await expect(l.getByTestId("learning-enforcement")).toContainText("Left out of the agent's review prompts");
  const block = calls.filter((c) => c.url.endsWith("/enforcement")).at(-1)!.body;
  expect(block).toMatchObject({ action: "blocking", evidence: "https://github.com/e2e-org/enforce/actions/runs/9" });
  expect(block.revision).toMatch(/^r\d+$/);
  // a misfire of a blocking check: asked, then back to a warning
  await l.getByTestId("learning-feedback").click();
  await l.getByTestId("learning-fp-count").fill("1");
  await l.getByTestId("learning-enforce-save").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("back to a warning");
  await page.getByTestId("confirm-ok").click();
  await expect(l).toHaveAttribute("data-enforcement", "warning");
  await l.getByTestId("learning-reset").click();
  await expect(l).toHaveAttribute("data-enforcement", "candidate");
  await expect(l.getByTestId("learning-draft")).toHaveCount(0);
  await expect(l.getByTestId("learning-delete")).toBeEnabled();
});

test("agent learning integration: the real backend classifies, drafts with the model read-only and records warning-first enforcement", async ({ page }) => {
  const repo = `e2e-enforce/repo-${uid()}`;
  await signIn(page);
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method: method as string, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  const made = await call("POST", "/review-learning/lessons", { text: `No print calls in ${repo}.`, scope: repo });
  expect(made.status).toBe(201);
  const lid = (made.body as { id: string }).id;
  try {
    const box = await openLearning(page);
    await box.getByTestId("learning-filter-active").click();
    const l = box.getByTestId("learning-lesson").filter({ hasText: `No print calls in ${repo}.` });
    await expect(l).toHaveAttribute("data-kind", "prompt");
    await expect(l.getByTestId("learning-enforcement")).toHaveCount(0);
    await l.getByTestId("learning-kind").selectOption("lint");
    await expect(l).toHaveAttribute("data-enforcement", "candidate");
    await l.getByTestId("learning-generate").click();
    await expect(l.getByTestId("learning-draft")).toContainText("tools/lint/no_print.py", { timeout: 30000 });
    await expect(l.getByTestId("learning-draft")).toContainText("print('debug')");
    await expect(l.getByTestId("learning-draft")).toContainText("log.info('debug')");
    await expect(l.getByTestId("learning-draft")).toContainText("python -m pytest tools/lint");
    await expect(l.getByTestId("learning-enforcement-state")).toHaveText("draft ready");
    await l.getByTestId("learning-mark-warning").click();
    await l.getByTestId("learning-proof").fill(`https://github.com/${repo}/pull/1`);
    await l.getByTestId("learning-enforce-save").click();
    await expect(l).toHaveAttribute("data-enforcement", "warning");
    await expect(l.getByTestId("learning-enforcement-evidence")).toContainText(`${repo}/pull/1`);
    await l.getByTestId("learning-feedback").click();
    await l.getByTestId("learning-fp-count").fill("1");
    await l.getByTestId("learning-enforce-save").click();
    await expect(l.getByTestId("learning-mark-blocking")).toBeDisabled();
    await l.getByTestId("learning-feedback").click();
    await l.getByTestId("learning-fp-count").fill("0");
    await l.getByTestId("learning-proof").fill("fixed the regex");
    await l.getByTestId("learning-enforce-save").click();
    await l.getByTestId("learning-mark-blocking").click();
    await l.getByTestId("learning-proof").fill(`https://github.com/${repo}/actions/runs/2`);
    await l.getByTestId("learning-enforce-save").click();
    await expect(l).toHaveAttribute("data-enforcement", "blocking");
    const stored = (await call("GET", "/review-learning")).body as { lessons: Record<string, unknown>[] };
    expect(stored.lessons.find((x) => x.id === lid)).toMatchObject({ kind: "lint", kind_reviewed: true, enforcement: "blocking", false_positives: 0, evidence_cases: 0 });
    // a step on a stale view is refused, and the page shows the lesson as it is now
    expect((await call("PATCH", `/review-learning/lessons/${lid}`, { revision: "stale" })).status).toBe(409);
    await l.getByTestId("learning-reset").click();
    await expect(l).toHaveAttribute("data-enforcement", "candidate");
  } finally {
    await call("POST", `/review-learning/lessons/${lid}/enforcement`, { action: "reset", revision: ((await call("GET", "/review-learning")).body as { lessons: { id: string; revision: string }[] }).lessons.find((x) => x.id === lid)?.revision ?? "" });
    await call("DELETE", `/review-learning/lessons/${lid}`);
  }
});

test("agent learning: a changed lesson refuses a stale enforcement step, closes the form opened on it, and the next one uses what it is now", async ({ page }) => {
  const id = uid();
  const lessons = [lesson(`s-${id}`, { text: "Check the CI matrix for XPU.", kind: "ci", enforcement: "warning", false_positives: 1, revision: "r1" })];
  const { calls, ready } = fakeLearning(page, lessons);
  await ready;
  await signIn(page);
  const box = await openLearning(page);
  const l = box.getByTestId("learning-lesson").filter({ hasText: "Check the CI matrix" });
  await expect(l).toHaveAttribute("data-enforcement", "warning");
  await l.getByTestId("learning-feedback").click();
  await expect(l.getByTestId("learning-fp-count")).toHaveValue("1");
  Object.assign(lessons[0], { false_positives: 3, evidence: "[2026-12-18 feedback] three more in tests/", revision: "r9" }); // e.g. in another tab
  await l.getByTestId("learning-fp-count").fill("2");
  await l.getByTestId("learning-proof").fill("one fixed");
  await l.getByTestId("learning-enforce-save").click();
  await expect(box.getByRole("alert")).toContainText("changed meanwhile");
  // shown as it is now; the form filled on the old lesson is gone, so nothing stale can be sent again
  await expect(l.getByTestId("learning-false-positives")).toContainText("3 false positive(s)");
  await expect(l.getByTestId("learning-enforcement-evidence")).toContainText("three more in tests/");
  await expect(l.getByTestId("learning-enforce-form")).toHaveCount(0);
  await l.getByTestId("learning-feedback").click();
  await expect(l.getByTestId("learning-fp-count")).toHaveValue("3");
  await expect(l.getByTestId("learning-proof")).toHaveValue("");
  await l.getByTestId("learning-fp-count").fill("0");
  await l.getByTestId("learning-proof").fill("all fixed");
  await l.getByTestId("learning-enforce-save").click();
  await expect(l.getByTestId("learning-false-positives")).toContainText("0 false positive(s)");
  expect(calls.filter((c) => c.url.endsWith("/enforcement")).map((c) => c.body)).toEqual([
    { action: "feedback", revision: "r1", false_positives: 2, evidence: "one fixed" },
    { action: "feedback", revision: "r9", false_positives: 0, evidence: "all fixed" },
  ]);
});

test("agent learning: hand the draft to PR Development as a new workspace task; the folded agent panel opens; unsent text is kept, added to or replaced only when you say", async ({ page }) => {
  const id = uid();
  const repo = `e2e-org/enforce-${id}`;
  const { ready } = fakeLearning(page, [lesson(`h-${id}`, { scope: repo, text: "Every kernel needs an XPU test.", kind: "test", enforcement: "generated",
    draft: "## Proposed test\n\n`test_kernel_xpu`\n\n## Validation\n\nRun pytest." })]);
  await ready;
  await signIn(page);
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method: method as string, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  const made = await call("POST", "/dev/workspaces", { host: "local", source_repo: src, mode: "branch", branch: `enforce/${id}`, github_repo: repo, name: `enforce-${id}`, settings: { editor: "web" } }); // the web editor: its files can go with a task
  expect(made.status).toBe(201);
  const dev = made.body as { id: string };
  try {
    // the workspace already has a task: the handoff must not continue it
    expect((await call("POST", `/dev/workspaces/${dev.id}/ask`, { text: `An earlier task ${id}`, kind: "ask" })).status).toBe(201);
    const conversation = async () => ((await call("GET", `/dev/workspaces/${dev.id}/conversation`)).body as { threads: unknown[] }).threads.length;
    await expect.poll(conversation).toBe(1);
    const handOff = async () => {
      const box = await openLearning(page);
      const l = box.getByTestId("learning-lesson").filter({ hasText: "Every kernel needs an XPU test." });
      await expect(l.getByTestId("learning-draft")).toContainText("Proposed test");
      await l.getByTestId("learning-handoff").click();
      await expect(l.getByTestId("learning-handoff-dev")).toHaveValue(dev.id); // the workspace of the lesson's repository
      await l.getByTestId("learning-handoff-open").click();
    };
    await handOff();
    const composer = page.locator(".dev-composer textarea");
    await expect(composer).toBeVisible({ timeout: 15000 });
    await expect(composer).toHaveValue(/^Add enforcement for this review lesson/);
    await expect(composer).toHaveValue(/Every kernel needs an XPU test\./);
    await expect(composer).toHaveValue(/Open a pull request for human review/);
    await expect(composer).toHaveValue(/## Proposed test/);
    const task = await composer.inputValue();
    await expect(page.getByTestId("dev-kind")).toHaveValue("implement");
    await expect(page.getByTestId("dev-target")).toHaveValue("__new__"); // not the latest task
    await expect(page.getByTestId("dev-scope")).toHaveValue("none"); // no editor files
    await expect(page.getByTestId("dev-send")).toBeEnabled(); // yours to send: no turn started
    expect(await conversation()).toBe(1);
    // the new-task, no-files choice stays with the text: folding the panel, reopening the workspace, a reload
    const stillHandedOff = async () => {
      await expect(composer).toHaveValue(task, { timeout: 15000 });
      await expect(page.getByTestId("dev-target")).toHaveValue("__new__");
      await expect(page.getByTestId("dev-scope")).toHaveValue("none");
      await expect(page.getByTestId("dev-kind")).toHaveValue("implement");
    };
    await page.getByTestId("dev-view").getByRole("button", { name: "Agent", exact: true }).click();
    await page.getByTestId("dev-agent-strip").click();
    await stillHandedOff();
    await page.evaluate((d) => window.dispatchEvent(new CustomEvent("waw:open-dev", { detail: { id: d } })), dev.id); // reopened, no new task
    await stillHandedOff();
    await page.reload();
    await expect(page.getByTestId("dev-view")).toBeVisible({ timeout: 15000 });
    await stillHandedOff();
    // pictures alone are unsent content: cancel keeps them, dropping them clears them, keeping them keeps them
    const paste = (name: string) => composer.evaluate((el, n) => {
      const b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
      const dt = new DataTransfer();
      dt.items.add(new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], n, { type: "image/png" }));
      el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
    }, name);
    const pictures = page.locator(".dev-composer").getByTestId("composer-picture");
    await composer.fill("");
    await paste("one.png");
    await expect(pictures).toHaveCount(1);
    await handOff();
    await expect(page.getByTestId("confirm-dialog")).toContainText("1 picture(s) you have not sent");
    await page.getByTestId("confirm-cancel").click();
    await expect(pictures).toHaveCount(1);
    await expect(composer).toHaveValue("");
    await handOff();
    await page.getByTestId("confirm-keep").click();
    await expect(composer).toHaveValue(task);
    await expect(pictures).toHaveCount(1);
    await composer.fill("");
    await handOff();
    await page.getByTestId("confirm-replace").click();
    await expect(composer).toHaveValue(task);
    await expect(pictures).toHaveCount(0);
    // text and pictures: add below and keep them, add below and drop them, or replace it all
    await composer.fill(`Note with a picture ${id}`);
    await paste("two.png");
    await handOff();
    await expect(page.getByTestId("confirm-dialog")).toContainText("text and 1 picture(s)");
    await page.getByTestId("confirm-append").click();
    await expect(composer).toHaveValue(`Note with a picture ${id}\n\n${task}`);
    await expect(pictures).toHaveCount(1);
    await composer.fill(`Note again ${id}`);
    await handOff();
    await page.getByTestId("confirm-append-text").click();
    await expect(composer).toHaveValue(`Note again ${id}\n\n${task}`);
    await expect(pictures).toHaveCount(0);
    await composer.fill(`Last note ${id}`);
    await paste("three.png");
    await handOff();
    await page.getByTestId("confirm-replace").click();
    await expect(composer).toHaveValue(task);
    await expect(pictures).toHaveCount(0);
    // text of your own, not sent, to continue the latest task with the open files; the agent panel folded
    await composer.fill(`My own note ${id}`);
    await page.getByTestId("dev-target").selectOption("__last__");
    await page.getByTestId("dev-scope").selectOption("open");
    await page.getByTestId("dev-kind").selectOption("ask");
    await page.getByTestId("dev-view").getByRole("button", { name: "Agent", exact: true }).click();
    await expect(page.getByTestId("dev-agent-strip")).toBeVisible();
    // cancel: the panel is shown again, your text stays
    await handOff();
    await expect(page.getByTestId("confirm-dialog")).toContainText("text you have not sent");
    await expect(page.getByTestId("dev-agent-strip")).toHaveCount(0);
    await page.getByTestId("confirm-cancel").click();
    await expect(composer).toHaveValue(`My own note ${id}`);
    await expect(page.getByTestId("dev-target")).toHaveValue("__last__"); // cancelled: nothing changed
    await expect(page.getByTestId("dev-scope")).toHaveValue("open");
    // add below it
    await handOff();
    await page.getByTestId("confirm-append").click();
    await expect(composer).toHaveValue(`My own note ${id}\n\n${task}`);
    await expect(page.getByTestId("dev-target")).toHaveValue("__new__");
    await expect(page.getByTestId("dev-scope")).toHaveValue("none");
    await expect(page.getByTestId("dev-kind")).toHaveValue("implement");
    // replace it
    await composer.fill(`Another note ${id}`);
    await handOff();
    await page.getByTestId("confirm-replace").click();
    await expect(composer).toHaveValue(task);
    await expect(page.getByTestId("dev-target")).toHaveValue("__new__");
    expect(await conversation()).toBe(1);
  } finally {
    await call("DELETE", `/dev/workspaces/${dev.id}?purge=true`);
  }
});

test("agent learning: a discussion opened from the editor's margin before a handoff does not take the handed-over task when the agent panel is folded and shown again", async ({ page }) => {
  const id = uid();
  const repo = `e2e-org/enforce-${id}`;
  const { ready } = fakeLearning(page, [lesson(`f-${id}`, { scope: repo, text: "Every op needs a margin test.", kind: "test", enforcement: "generated",
    draft: "## Proposed test\n\n`test_op_margin`" })]);
  await ready;
  await signIn(page);
  const src = fs.readFileSync(`/tmp/waw-e2e-devsrc-${E2E_PORT}`, "utf-8").trim();
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method: method as string, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  const made = await call("POST", "/dev/workspaces", { host: "local", source_repo: src, mode: "branch", branch: `enforce-focus/${id}`, github_repo: repo, name: `enforce-focus-${id}`, settings: { editor: "web" } });
  expect(made.status).toBe(201);
  const dev = made.body as { id: string };
  const openDev = () => page.evaluate((d) => window.dispatchEvent(new CustomEvent("waw:open-dev", { detail: { id: d } })), dev.id);
  try {
    // a discussion of lib.py, marked in the editor's margin
    await openDev();
    await expect(page.getByTestId("webide")).toBeVisible({ timeout: 20000 });
    await page.locator('[data-testid="webide-tree-item"][data-path="lib.py"] .webide-name').click();
    await page.locator(".monaco-editor .view-lines").click();
    await page.keyboard.press("Control+Home");
    await page.keyboard.press("Shift+ArrowDown");
    await page.keyboard.press("Shift+End");
    await page.getByTestId("webide-discuss-btn").click();
    await page.getByTestId("webide-discuss-input").fill(`About add ${id}`);
    await page.getByTestId("webide-discuss-input").press("Enter");
    const task = page.locator('[data-testid="dev-task"]').last();
    await expect(task.locator('[data-testid="message-agent"][data-status="completed"]')).toContainText(`echo: About add ${id}`, { timeout: 20000 });
    const thread = (await task.getAttribute("data-thread"))!;
    const glyph = page.locator(".webide-thread-glyph");
    await expect(glyph).toHaveCount(1);
    const target = page.getByTestId("dev-target");
    // opened from the margin: the agent panel continues it
    await page.getByTestId("dev-target").selectOption("__new__");
    await glyph.click();
    await expect(target).toHaveValue(thread);
    // the handoff takes over: a new task, kept when the panel is folded and shown again (it remounts) or the workspace reopened
    const box = await openLearning(page);
    const l = box.getByTestId("learning-lesson").filter({ hasText: "Every op needs a margin test." });
    await l.getByTestId("learning-handoff").click();
    await expect(l.getByTestId("learning-handoff-dev")).toHaveValue(dev.id);
    await l.getByTestId("learning-handoff-open").click();
    const composer = page.locator(".dev-composer textarea");
    await expect(composer).toHaveValue(/Every op needs a margin test\./, { timeout: 15000 });
    await expect(target).toHaveValue("__new__");
    await page.getByTestId("dev-view").getByRole("button", { name: "Agent", exact: true }).click();
    await page.getByTestId("dev-agent-strip").click();
    await expect(composer).toHaveValue(/Every op needs a margin test\./);
    await expect(target).toHaveValue("__new__");
    await expect(page.getByTestId("dev-scope")).toHaveValue("none");
    await openDev();
    await expect(target).toHaveValue("__new__");
    // opening the discussion from the margin again is your choice: it continues it
    await glyph.click();
    await expect(target).toHaveValue(thread);
  } finally {
    await call("DELETE", `/dev/workspaces/${dev.id}?purge=true`);
  }
});
