/** The component library (requirements V7, modules/01-Library.md and 03-Skills.md §7.2; LIB-01, LIB-03, LIB-04),
 * against the real backend (backend/app/workflows/library.py). Nothing is mocked.
 *
 * The Skill package draft is made, edited, saved and checked through the API here: the editor itself is exercised by
 * skills.spec.ts and bound.spec.ts. Everything the library adds is done in its UI: find, inspect, publish, the
 * adoption preview and commit, archive, and who sees a caller. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";

const TOKEN = "test-access-token-0123456789abcdef";
const PROBE = "skill-editor-probe", COPY = "probe-b", FORK = "probe-forked", SKILL = "fixture.measure_agent", SITE = "tune/measure";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;

async function open(page: Page): Promise<{ call: Call; errs: string[] }> {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call: Call = (method, url, body) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  for (const id of [PROBE, COPY, FORK]) {
    await call("POST", "/library/visibility?as=reviewer", { workflow: id, visibility: "public" });
    await call("DELETE", `/workflows/${id}`);
    await call("DELETE", `/workflows/${id}/draft`);
  }
  for (const d of (await call("GET", "/skill-packages/drafts")).body.drafts) await call("DELETE", `/skill-packages/drafts/${d.id}`);
  // one Skill in two permitted callers: the shipped probe and the same graph under another id
  const made = await call("POST", `/workflows/templates/${PROBE}`);
  expect(made.status).toBe(201);
  expect((await call("POST", "/workflows/import", { text: JSON.stringify({ ...made.body.definition, id: COPY }) })).status).toBeLessThan(300);
  await openStudio(page, "components");
  await expect(page.getByTestId("lib")).toBeVisible();
  return { call, errs };
}

const binding = async (call: Call, wf: string, revision: number) => (await call("GET", `/skill-packages/bound?host=local&workflow=${wf}&revision=${revision}&path=${SITE}`)).body.binding;
const revision = (page: Page, ref: string) => page.locator(`[data-testid="lib-revision"][data-ref="${ref}"]`);
const callers = (rev: Locator) => rev.locator("tr", { hasText: "Callers" }).first().getByTestId("lib-caller");
/** The workflows of the head callers of a revision (waits until the list is the expected one). Only this spec's
 * workflows count: other specs on the same server leave theirs (native.spec.ts's profile-analysis calls SKILL too). */
const expectCallers = (rev: Locator, workflows: string[]) =>
  expect.poll(() => callers(rev).evaluateAll((els, own) => els.map((e) => (e as HTMLElement).dataset.workflow).filter((w) => own.includes(w ?? "")), [PROBE, COPY, FORK]))
    .toEqual(workflows);
const item = (page: Page, kind: string, id: string) => page.locator(`[data-testid="lib-item"][data-kind="${kind}"][data-id="${id}"]`);

/** A draft forked from the bound Skill of the probe with one more instruction, saved (and checked when asked). */
async function draft(call: Call, line: string, check: boolean): Promise<string> {
  const b = await binding(call, PROBE, 1);
  const d = (await call("POST", "/skill-packages/drafts", { kind: "bound", host: "local", workflow: PROBE, revision: 1, nodePath: SITE.split("/"), digest: b.digest })).body;
  const text = (await call("GET", `/skill-packages/drafts/${d.id}/file?path=SKILL.md`)).body.text as string;
  const saved = await call("POST", `/skill-packages/drafts/${d.id}/save`, { token: d.token, ops: [{ op: "replace", path: "SKILL.md", content: `${text}\n${line}\n` }] });
  expect(saved.status).toBe(200);
  if (check) expect((await call("POST", `/skill-packages/drafts/${d.id}/check`, { snapshot: saved.body.snapshot })).body.ok).toBe(true);
  return d.id;
}

test("Find and inspect: search, kind and status filters, a Skill's identity and callers, an Agent's contract", async ({ page }) => {
  const { errs } = await open(page);
  const kinds = page.getByTestId("lib-group");
  await expect(kinds).toHaveCount(8);
  expect(await kinds.evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.kind).sort())).toEqual(["agent", "example", "model", "skill", "stencil", "tool", "type", "workflow"]);
  await page.getByTestId("lib-search").fill("measure_agent");
  await page.getByTestId("lib-kind").selectOption("skill");
  await expect(page.getByTestId("lib-item")).toHaveCount(1);
  await expect(item(page, "skill", SKILL).getByTestId("lib-item-callers")).toHaveText(/2 callers/);
  await item(page, "skill", SKILL).click();
  const r1 = revision(page, `${SKILL}@1`);
  await expect(r1).toHaveAttribute("data-status", "revision");
  await expect(r1).toContainText("fixture-measure-agent");
  await expect(r1).toContainText("skill-probe@1 (fixture.measure_agent as fixture.analyst)");
  await expectCallers(r1, [COPY, PROBE]);
  // an Agent: role, Skill, model, typed ports and outcomes; filtered by the type it accepts
  await page.getByTestId("lib-search").fill("");
  await page.getByTestId("lib-kind").selectOption("agent");
  await item(page, "agent", "skill-probe@1/fixture.measure_agent").click();
  const fields = page.getByTestId("lib-fields");
  for (const text of ["fixture.analyst", `${SKILL}@1`, "scripted@1", "baseline: LatencyUs", "round: Iteration", "verified: LatencyUs"]) await expect(fields).toContainText(text);
  // a workflow that exists only as a draft is listed as one
  await page.getByTestId("lib-kind").selectOption("workflow");
  await page.getByTestId("lib-status").selectOption("draft");
  await expect(item(page, "workflow", PROBE)).toHaveCount(0);
  await page.getByTestId("lib-status").selectOption("revision");
  await expect(item(page, "workflow", PROBE)).toBeVisible();
  await expect(item(page, "workflow", COPY)).toBeVisible();
  expect(errs).toEqual([]);
});

test("LIB-01: a published revision changes no binding; after an explicit adoption only the selected caller binds it", async ({ page }) => {
  const { call, errs } = await open(page);
  const before = { a: await binding(call, PROBE, 1), b: await binding(call, COPY, 1) };
  expect(before.a.digest).toBe(before.b.digest);
  await page.getByTestId("lib-kind").selectOption("skill");
  await item(page, "skill", SKILL).click();
  await expect(page.getByTestId("lib-skill")).toBeVisible();
  // an unchecked draft is not published
  const id = await draft(call, `Report the saved latency first (${Date.now()}).`, false);
  await page.getByTestId("lib-viewer").selectOption("reviewer"); // reload the detail
  await page.getByTestId("lib-viewer").selectOption("author");
  await item(page, "skill", SKILL).click();
  const row = page.locator(`[data-testid="lib-draft"][data-draft="${id}"]`);
  await row.getByTestId("lib-publish").click();
  await expect(page.getByTestId("lib-error")).toContainText("Check the saved version");
  const head = (await call("GET", `/skill-packages/drafts/${id}`)).body.snapshot;
  expect((await call("POST", `/skill-packages/drafts/${id}/check`, { snapshot: head })).body.ok).toBe(true);
  await row.getByTestId("lib-publish").click();
  const message = page.getByTestId("lib-message");
  await expect(message).toContainText(`Published ${SKILL}@`);
  await expect(message).toContainText("No workflow changed");
  const ref = ((await message.textContent()) ?? "").match(/Published (\S+@\d+)/)![1];
  const release = ((await message.textContent()) ?? "").match(/; (\S+@\d+) permits it/)![1];
  // neither binding, neither workflow changed
  expect(await binding(call, PROBE, 1)).toEqual(before.a);
  expect(await binding(call, COPY, 1)).toEqual(before.b);
  for (const wf of [PROBE, COPY]) expect((await call("GET", `/workflows/${wf}`)).body.revisions.map((r: any) => r.revision)).toEqual([1]);
  const fresh = revision(page, ref);
  await expect(fresh).toHaveAttribute("data-status", "unused");
  await expect(callers(revision(page, `${SKILL}@1`))).toHaveCount(2);
  // publishing the same bytes again makes nothing new
  await row.getByTestId("lib-publish").click();
  await expect(message).toContainText("Nothing new");

  // adopt at one caller: nothing is selected for the author; the preview is the reviewed difference
  await fresh.getByTestId("lib-adopt-open").click();
  const adopt = fresh.getByTestId("lib-adopt");
  await adopt.getByTestId("lib-adopt-workflow").selectOption(PROBE);
  await expect(adopt.getByTestId("lib-adopt-preview")).toBeDisabled();
  await adopt.locator(`[data-testid="lib-adopt-site"][data-site="${SITE}"]`).check();
  await adopt.getByTestId("lib-adopt-preview").click();
  const pv = adopt.getByTestId("lib-preview");
  await expect(pv).toHaveAttribute("data-runnable", "true");
  const rows = pv.getByTestId("lib-preview-diff").locator("tbody tr");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toHaveText(new RegExp(`/nodes/tune/nodes/measure/skill.*${SKILL}@1.*${ref.replace(".", "\\.")}`));
  await expect(rows.nth(1)).toHaveText(new RegExp(`/registry.*skill-probe@1.*${release}`));
  await expect(pv.getByTestId("lib-preview-site")).toHaveCount(1);
  await expect(pv.getByTestId("lib-preview-site")).toContainText("inputs unchanged");
  await expect(pv.getByTestId("lib-preview-site")).not.toContainText("CHANGED");
  expect((await call("GET", `/workflows/${PROBE}`)).body.revisions).toHaveLength(1); // a preview stores nothing
  await adopt.getByTestId("lib-adopt-commit").click();
  await expect(adopt.getByTestId("lib-receipt")).toHaveAttribute("data-revision", "2");
  await expect(adopt.getByTestId("lib-adopt-commit")).toBeDisabled();
  // only the selected caller's resolved digest changed
  const after = await binding(call, PROBE, 2);
  expect([after.skillRef, after.registry]).toEqual([ref, release]);
  expect(after.digest).not.toBe(before.a.digest);
  expect(await binding(call, COPY, 1)).toEqual(before.b);
  expect((await call("GET", `/workflows/${COPY}`)).body.revisions).toHaveLength(1);
  await expectCallers(revision(page, ref), [PROBE]);
  await expectCallers(revision(page, `${SKILL}@1`), [COPY]);
  // the new run of the adopting caller loads the published bytes; the other caller its own
  const runA = (await call("POST", `/workflows/${PROBE}/runs?wait=true`, {})).body;
  const runB = (await call("POST", `/workflows/${COPY}/runs?wait=true`, { inputs: { startUs: 100, goalUs: 70 } })).body;
  expect([runA.status, runA.exitReason, runB.status, runB.exitReason]).toEqual(["completed", "target_met", "completed", "target_met"]);
  const loaded = async (rid: string) => [...new Set((await call("GET", `/workflows/runs/${rid}`)).body.invocations.map((i: any) => `${i.skill} ${i.loader.digest}`))];
  expect(await loaded(runA.id)).toEqual([`${ref} ${after.digest}`]);
  expect(await loaded(runB.id)).toEqual([`${SKILL}@1 ${before.b.digest}`]);

  // LIB-03 (first half): an archived revision is not offered for new use and still resolves where it is pinned
  await revision(page, ref).getByTestId("lib-archive").click();
  await expect(revision(page, ref)).toHaveAttribute("data-status", "archived");
  await expect(revision(page, ref).getByTestId("lib-adopt-open")).toBeDisabled();
  expect((await binding(call, PROBE, 2)).digest).toBe(after.digest);
  const refused = await call("POST", `/library/workflows/${COPY}/adoptions/preview`, { sites: [SITE.split("/")], skill: ref });
  expect(refused.body.diagnostics.map((d: any) => d.code)).toEqual(["archived"]);
  await revision(page, ref).getByTestId("lib-archive").click();
  await expect(revision(page, ref)).toHaveAttribute("data-status", "revision");
  expect(errs).toEqual([]);
});

test("LIB-04: a caller the principal may not see is absent from the Skill's callers, its count and the lists", async ({ page }) => {
  const { call, errs } = await open(page);
  await page.getByTestId("lib-kind").selectOption("workflow");
  await item(page, "workflow", COPY).click();
  await page.getByTestId("lib-visibility").selectOption("reviewer");
  await expect(item(page, "workflow", COPY)).toHaveCount(0); // gone for the author
  await page.getByTestId("lib-kind").selectOption("skill");
  await expect(item(page, "skill", SKILL).getByTestId("lib-item-callers")).toHaveText(/1 caller$/);
  await item(page, "skill", SKILL).click();
  const r1 = revision(page, `${SKILL}@1`);
  await expectCallers(r1, [PROBE]);
  await expect(page.getByTestId("lib")).not.toContainText(COPY);
  await openStudio(page, "workflows");
  await expect(page.locator(`[data-testid="wf-item"][data-wf="${PROBE}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="wf-item"][data-wf="${COPY}"]`)).toHaveCount(0);
  await openStudio(page, "components");
  await page.getByTestId("lib-kind").selectOption("skill");
  expect((await call("GET", `/workflows/${COPY}`)).status).toBe(404);
  expect((await call("GET", `/workflows/${COPY}/export`)).status).toBe(404);
  // the reviewer principal sees it
  await page.getByTestId("lib-viewer").selectOption("reviewer");
  await item(page, "skill", SKILL).click();
  await expectCallers(revision(page, `${SKILL}@1`), [COPY, PROBE]);
  await page.getByTestId("lib-kind").selectOption("workflow");
  await item(page, "workflow", COPY).click();
  await page.getByTestId("lib-visibility").selectOption("public");
  await page.getByTestId("lib-viewer").selectOption("author");
  await expect(item(page, "workflow", COPY)).toBeVisible();
  expect(errs).toEqual([]);
});

test("ADP-02: a model revision that lacks a required capability is marked in the preview and cannot be activated; a compatible one is adopted at one caller", async ({ page }) => {
  const { call, errs } = await open(page);
  const pinned = async (run: string) => (await call("GET", `/workflows/runs/${run}`)).body.resolved._nodes[SITE];
  const first = (await call("POST", `/workflows/${PROBE}/runs?wait=true`, {})).body;
  const before = await pinned(first.id);
  expect([before.model, before.modelSettings.structuredOutput, before.modelSettings.maxOutputTokens]).toEqual(["scripted@1", true, 4096]);

  // inspect: the shipped profile is labelled scripted, with its capabilities and both callers
  await page.getByTestId("lib-kind").selectOption("model");
  await item(page, "model", "scripted").click();
  const model = page.getByTestId("lib-model");
  const r1 = revision(page, "scripted@1");
  await expect(r1).toContainText("scripted · offline");
  await expect(r1.getByTestId("lib-model-capabilities")).toHaveText(/structuredOutput: yes · toolCalls: no · inputModalities: text/);
  await expectCallers(r1, [COPY, PROBE]);
  const setting = (k: string) => model.locator(`[data-testid="lib-setting"][data-setting="${k}"]`);
  const created = async () => {
    await expect(model.getByTestId("lib-message")).toHaveText(/(Created|already) scripted@\d+/);
    return ((await model.getByTestId("lib-message").textContent()) ?? "").match(/scripted@\d+/)![0];
  };

  // the form is the adapter's option contract; a value it does not accept is marked at its field and stores nothing
  const count = await model.getByTestId("lib-revision").count();
  await model.getByTestId("lib-model-new-open").click();
  await expect(model.getByTestId("lib-setting")).toHaveCount(5);
  await setting("maxOutputTokens").locator("input").fill("0");
  await model.getByTestId("lib-model-save").click();
  await expect(setting("maxOutputTokens").getByTestId("lib-setting-error")).toHaveText(/whole number from 1 to 65536/);
  await expect(setting("maxOutputTokens")).toHaveAttribute("data-invalid", "true");
  await expect(model.getByTestId("lib-setting-error")).toHaveCount(1);
  await expect(model.getByTestId("lib-revision")).toHaveCount(count);

  // a revision without structured output, which every Agent leaf requires of its model
  await setting("maxOutputTokens").locator("input").fill("4096");
  await setting("structuredOutput").locator("input").uncheck();
  await model.getByTestId("lib-model-save").click();
  const weak = await created();
  const rw = revision(page, weak);
  await expect(rw).toHaveAttribute("data-status", "unused");
  await rw.getByTestId("lib-adopt-open").click();
  await rw.getByTestId("lib-adopt-workflow").selectOption(PROBE);
  await rw.locator(`[data-testid="lib-adopt-site"][data-site="${SITE}"]`).check();
  await rw.getByTestId("lib-adopt-preview").click();
  await expect(rw.getByTestId("lib-preview")).toHaveAttribute("data-runnable", "false");
  const compat = rw.getByTestId("lib-preview-compat");
  await expect(compat).toHaveAttribute("data-compatible", "false");
  await expect(compat).toContainText(`scripted@1 → ${weak}`);
  await expect(compat).toContainText("incompatible");
  await expect(rw.getByTestId("lib-preview-site")).toContainText("missing structuredOutput");
  await expect(rw.locator('[data-testid="lib-diags"] [data-code="missing_capability"]')).toHaveCount(1);
  await expect(rw.getByTestId("lib-adopt-commit")).toBeDisabled();
  await expect(rw.getByTestId("lib-approve-model")).toHaveCount(0);
  // nothing was activated: no revision, no release approval, and the existing revision runs on its own profile
  expect((await call("POST", "/library/models/approve", { ref: weak, release: "skill-probe@1", handler: "fixture.measure_agent" })).body.error.code).toBe("INCOMPATIBLE_MODEL");
  expect((await call("GET", `/workflows/${PROBE}`)).body.revisions.map((r: { revision: number }) => r.revision)).toEqual([1]);
  const still = (await call("POST", `/workflows/${PROBE}/runs?wait=true`, {})).body;
  expect([still.status, still.exitReason]).toEqual(["completed", "target_met"]);
  expect(await pinned(still.id)).toEqual(before);

  // a compatible revision with another limit: approved for the role, then adopted at the selected caller only
  await model.getByTestId("lib-model-new-open").click();
  await setting("structuredOutput").locator("input").check();
  await setting("maxOutputTokens").locator("input").fill("512");
  await model.getByTestId("lib-model-save").click();
  await expect(model.getByTestId("lib-message")).not.toContainText(weak);
  const ok = await created();
  expect(ok).not.toBe(weak);
  const ro = revision(page, ok);
  await ro.getByTestId("lib-adopt-open").click();
  await ro.getByTestId("lib-adopt-workflow").selectOption(PROBE);
  await ro.locator(`[data-testid="lib-adopt-site"][data-site="${SITE}"]`).check();
  await ro.getByTestId("lib-adopt-preview").click();
  await expect(ro.getByTestId("lib-preview-compat")).toHaveAttribute("data-compatible", "true");
  await expect(ro.locator('[data-testid="lib-diags"] [data-code="no_release"]')).toHaveCount(1);
  await expect(ro.getByTestId("lib-adopt-commit")).toBeDisabled();
  await ro.getByTestId("lib-approve-model").click();
  await expect(ro.getByTestId("lib-preview")).toHaveAttribute("data-runnable", "true");
  await expect(ro.getByTestId("lib-preview-diff").locator("tbody tr")).toHaveCount(1);
  await expect(ro.getByTestId("lib-preview-diff")).toContainText(/\/registry\s*skill-probe@1\s*skill-probe@\d+/);
  await expect(ro.getByTestId("lib-preview-site")).toContainText("model CHANGED");
  await ro.getByTestId("lib-adopt-commit").click();
  await expect(ro.getByTestId("lib-receipt")).toHaveAttribute("data-revision", "2");
  await expect(ro.getByTestId("lib-receipt")).toContainText(`binds ${ok}`);
  await expectCallers(ro, [PROBE]);
  await expectCallers(r1, [COPY]);

  const next = (await call("POST", `/workflows/${PROBE}/runs?wait=true`, {})).body;
  const other = (await call("POST", `/workflows/${COPY}/runs?wait=true`, { inputs: { startUs: 100, goalUs: 70 } })).body;
  expect([next.status, next.exitReason, other.status, other.exitReason]).toEqual(["completed", "target_met", "completed", "target_met"]);
  const after = await pinned(next.id);
  expect([after.model, after.modelSettings.maxOutputTokens, after.skill]).toEqual([ok, 512, before.skill]);
  expect(await pinned(other.id)).toEqual(before);  // the caller that did not adopt
  expect(await pinned(first.id)).toEqual(before);  // the earlier run keeps its own settings
  expect(errs).toEqual([]);
});

test("Fork: a saved workflow is copied into a draft under a new id that keeps its origin; the origin does not change", async ({ page }) => {
  const { call, errs } = await open(page);
  await page.getByTestId("lib-kind").selectOption("workflow");
  await item(page, "workflow", PROBE).click();
  await page.getByTestId("lib-fork-id").fill(COPY);
  await page.getByTestId("lib-fork-go").click();
  await expect(page.getByTestId("lib-fork-error")).toHaveText(/ID_TAKEN/);
  await page.getByTestId("lib-fork-id").fill(FORK);
  await page.getByTestId("lib-fork-go").click();
  // the fork opens as a draft-only workflow in the editor
  await expect(page.locator('[data-testid="wf-view"][data-draft="true"]')).toBeVisible();
  const got = (await call("GET", `/workflows/${FORK}`)).body;
  expect([got.definition, got.draft.definition.id, got.draft.valid]).toEqual([null, FORK, true]);
  expect((await call("GET", `/workflows/${PROBE}`)).body.revisions.map((r: { revision: number }) => r.revision)).toEqual([1]);
  expect((await call("POST", `/workflows/${FORK}/runs?wait=true`, {})).body.error.code).toBe("DRAFT_ONLY");
  // the library lists it as a draft with what it was forked from
  await openStudio(page, "components");
  await page.getByTestId("lib-kind").selectOption("workflow");
  await expect(item(page, "workflow", FORK)).toContainText("draft");
  await item(page, "workflow", FORK).click();
  await expect(page.getByTestId("lib-origin")).toContainText(`Forked from ${PROBE} revision 1`);
  await expect(page.getByTestId("lib-fork")).toHaveCount(0); // only a saved revision is forked
  expect(errs).toEqual([]);
});

test("ADP-01 (live adapter): a profile on the host's agent CLI is made from the form and checked in isolation; requested and observed identity are shown", async ({ page }) => {
  const { call, errs } = await open(page);
  await page.getByTestId("lib-kind").selectOption("model");
  await item(page, "model", "scripted").click();
  const model = page.getByTestId("lib-model");
  // the scripted profile's check is offline and labelled synthetic
  const r1 = revision(page, "scripted@1");
  await r1.getByTestId("lib-model-check").click();
  await expect(r1.getByTestId("lib-check").first()).toHaveAttribute("data-mode", "scripted");
  await expect(r1.getByTestId("lib-check").first()).toContainText("scripted · synthetic");
  await expect(r1.getByTestId("lib-check").first()).toContainText("Reproducible");

  // a new profile on the agent-cli adapter: its own option contract; toolCalls is fixed by the adapter
  await model.getByTestId("lib-model-new-open").click();
  await model.getByTestId("lib-model-name").fill("e2e-host");
  await model.getByTestId("lib-model-adapter").selectOption("agent-cli");
  const setting = (k: string) => model.locator(`[data-testid="lib-setting"][data-setting="${k}"]`);
  await expect(setting("toolCalls").locator("input")).toBeDisabled();
  await setting("provider").locator("select").selectOption("opencode");
  await setting("model").locator("input").fill("bad model");
  await model.getByTestId("lib-model-save").click();
  await expect(setting("model").getByTestId("lib-setting-error")).toBeVisible();
  await setting("model").locator("input").fill("fake/alpha");
  await model.getByTestId("lib-model-save").click();
  await expect(model.getByTestId("lib-message")).toHaveText(/(Created|already) e2e-host@\d+/);
  const ref = ((await model.getByTestId("lib-message").textContent()) ?? "").match(/e2e-host@\d+/)![0];

  await item(page, "model", "e2e-host").click();
  const rh = revision(page, ref);
  await expect(rh).toContainText("live · opencode / fake/alpha");
  await expect(rh).toContainText("no secret is stored in the profile");
  await rh.getByTestId("lib-model-check").click();
  const report = rh.getByTestId("lib-check").first();
  await expect(report).toHaveAttribute("data-mode", "live");
  await expect(report).toHaveAttribute("data-ok", "true");
  await expect(report.getByTestId("lib-check-observed")).toHaveText("opencode / fake/alpha");
  await expect(report).toContainText("Not reproducible");
  // the check is kept apart from every run
  const checks = (await call("GET", "/library/models/e2e-host/checks")).body.checks;
  expect(checks[checks.length - 1].mode).toBe("live");
  expect(errs).toEqual([]);
});
