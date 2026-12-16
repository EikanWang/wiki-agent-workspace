/** Agent Studio component editors (handoff Component_Editors.md §1): one form per kind, never a JSON body. A Model
 * pins the adapter's settings and is tested in isolation; a Tool pins a registered operation and is previewed and
 * tested against the isolated sink under a Policy; a Policy shows each rule beside its effective result; a Type is one
 * draft in a form, a table and a raw view, with a typed sample; an Agent binds its ports, outcomes, Skill, Model, Role
 * and Policy. Every component is made in a blank project through the UI and confirmed through the API.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, freeze, latest, login, shellMsg, skill } from "./agentstudio_helpers";

const SKILL_TEXT = `---
name: take-width
description: Take up to width from remaining.
parameters: [remaining, width]
requires:
  nonnegative: "remaining >= 0"
  positive: "width > 0"
outputs:
  taken: "min(remaining, width)"
  left: "remaining - min(remaining, width)"
---
# Take width

Return \`taken = min(remaining, width)\` and \`left = remaining - taken\`.
`;
const IFACE = { inputs: { remaining: "Integer", width: "Integer" }, outputs: { left: "Integer", taken: "Integer" }, outcomes: { done: ["left", "taken"] } };

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const runsOf = async (call: Call, store: string, project: string) => (await call("GET", `/studio/stores/${store}/projects/${project}/runs`)).body.runs as unknown[];
const revisionBody = async (call: Call, store: string, rev: string) => (await call("GET", `/studio/stores/${store}/revisions/${rev}`)).body;
const setting = (ed: Locator, name: string) => ed.locator(`[data-testid="as-model-setting"][data-name="${name}"]`);

test("Agent Studio editors: a Model pins the adapter's settings, an unsupported option is refused at its field, and the isolated prompt test calls the adapter once and records nothing", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `em-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await skill(view, "Take skill", "take-width", SKILL_TEXT);

  const ed = await create(view, "model", "Local");
  // straight after Create, before any adapter: every pinned field is there, disabled, saying why
  const hint = "choose an adapter: its declared capabilities set what is allowed";
  await expect(ed.getByTestId("as-model-caps-hint")).toHaveText(hint);
  const adapter = ed.getByLabel("Adapter", { exact: true }), modelId = ed.getByLabel("Model identifier", { exact: true });
  await expect(adapter).toHaveAttribute("data-testid", "as-model-provider");
  await expect(adapter).toBeEnabled();
  await expect(modelId).toHaveAttribute("data-testid", "as-model-identifier-select");
  await expect(ed.getByTestId("as-model-adapter-field")).toContainText("adapter");
  await expect(ed.getByTestId("as-model-adapter-field").getByRole("combobox")).toHaveCount(1);
  await expect(ed.getByTestId("as-model-identifier-field")).toContainText("model identifier");
  await expect(ed.getByTestId("as-model-identifier-field").getByRole("combobox")).toHaveCount(1);
  await expect(ed.getByTestId("model-choice-model")).toHaveCount(0);
  const blankFields = [modelId, ...["input", "output"].flatMap((side) => ["text", "image", "audio", "file"].map((m) => ed.getByLabel(`${side} ${m}`, { exact: true }))),
    ed.getByLabel("Structured output"), ed.getByLabel("Tool support"), ed.getByLabel("output limit (tokens)"), ed.getByLabel("time limit (ms)"), ed.getByLabel("Connection reference")];
  for (const f of blankFields) {
    await expect(f).toBeVisible();
    await expect(f).toBeDisabled();
    await expect(f).toHaveAccessibleDescription(hint);
  }
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  // chosen, the fields take the adapter's declaration and are enabled; the hint is gone
  await expect(ed.getByTestId("as-model-caps-hint")).toHaveCount(0);
  for (const f of blankFields) await expect(f).toBeEnabled();
  await expect(ed.getByTestId("as-model-id")).toContainText("provider.expr@1");
  await expect(ed.getByTestId("as-model-declared")).toHaveAttribute("data-capabilities", "structured,text,tools");
  // the pinned fields start from what the adapter declares, each filled through the form
  const mod = (side: string, m: string) => ed.locator(`[data-testid="as-model-modalities"][data-side="${side}"] [data-modality="${m}"]`);
  const limit = (k: string) => ed.locator(`[data-testid="as-model-limit"][data-name="${k}"]`);
  await modelId.selectOption("expr-local");
  await expect(ed.getByTestId("as-model-identifier")).toHaveText("expr-local");
  for (const side of ["input", "output"]) await expect(mod(side, "text")).toBeChecked();
  await expect(ed.getByTestId("as-model-structured")).toBeChecked();
  await expect(ed.getByTestId("as-model-tools")).toBeChecked();
  await ed.getByTestId("as-model-tools").uncheck();
  await expect(ed.getByTestId("as-model-tools")).not.toBeChecked();
  await ed.getByTestId("as-model-connection").selectOption("");
  await expect(ed.getByTestId("as-model-connection").locator("option")).toHaveCount(1);
  // a modality and a limit beyond the adapter's declaration are refused at their own fields
  await mod("output", "image").check();
  await expect(ed.locator('[data-testid="as-model-modalities"][data-side="output"] [data-testid="as-field-error"]')).toHaveAttribute("data-code", "unsupported_modality");
  await mod("output", "image").uncheck();
  await expect(ed.locator('[data-testid="as-model-modalities"][data-side="output"] [data-testid="as-field-error"]')).toHaveCount(0);
  await limit("outputTokens").getByTestId("as-model-limit-value").fill("70000");
  await expect(limit("outputTokens").getByTestId("as-field-error")).toHaveAttribute("data-code", "limit_exceeded");
  await expect(limit("outputTokens").getByTestId("as-field-error")).toHaveAttribute("data-path", "limits.outputTokens");
  await ed.getByTestId("as-freeze").click();
  await expect(shellMsg(ed)).toHaveAttribute("data-error", "true");
  expect((await catalog(call, store, project)).find((i) => i.name === "Local")!.revisions).toEqual([]);
  await limit("outputTokens").getByTestId("as-model-limit-value").fill("4000");
  await expect(limit("outputTokens").getByTestId("as-field-error")).toHaveCount(0);
  await limit("timeMs").getByTestId("as-model-limit-value").fill("30000");
  // the settings are the adapter's own, each typed; none set yet
  for (const k of ["seed", "transientFailures", "permanentFailure"]) await expect(setting(ed, k)).toHaveAttribute("data-state", "absent");
  await setting(ed, "seed").getByTestId("as-model-setting-value").fill("7");
  await expect(setting(ed, "seed")).toHaveAttribute("data-state", "set");
  // an option the adapter does not declare is refused at its own field
  await ed.getByTestId("as-model-option-name").fill("temperature");
  await ed.getByTestId("as-model-option-value").fill("1");
  await ed.getByTestId("as-model-option-add").click();
  const temp = setting(ed, "temperature");
  await expect(temp).toHaveAttribute("data-state", "unsupported");
  await expect(temp.getByTestId("as-field-error")).toHaveAttribute("data-code", "unsupported_setting");
  await expect(temp.getByTestId("as-field-error")).toHaveAttribute("data-path", "settings.temperature");
  await ed.getByTestId("as-freeze").click();
  await expect(shellMsg(ed)).toHaveAttribute("data-error", "true");
  let items = await catalog(call, store, project);
  expect(items.find((i) => i.name === "Local")!.revisions).toEqual([]);
  // the isolated test refuses it as well, before any call
  await ed.getByTestId("as-model-test-skill").selectOption({ label: "Take skill · r1" });
  await ed.getByTestId("as-model-test-go").click();
  await expect(ed.getByTestId("as-model-test-out")).toHaveAttribute("data-ran", "false");
  await expect(ed.getByTestId("as-model-test-out")).toHaveAttribute("data-calls", "0");
  await expect(ed.getByTestId("as-model-test-diags").locator('[data-code="unsupported_setting"]')).toHaveAttribute("data-path", "settings.temperature");

  // removed, the Model freezes with its pinned settings
  await temp.getByTestId("as-model-setting-clear").click();
  await expect(temp).toHaveCount(0);
  await freeze(ed);
  items = await catalog(call, store, project);
  const pinned = { provider: "provider.expr@1", settings: { seed: 7 }, model: "expr-local", modalities: { input: ["text"], output: ["text"] },
    structuredOutput: true, toolSupport: false, limits: { outputTokens: 4000, timeMs: 30000 } };
  expect((await revisionBody(call, store, latest(items, "Local"))).body).toEqual(pinned);
  // reopened, the form shows the same pinned fields
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="model"][data-name="Local"]').click();
  await expect(ed.getByTestId("as-title")).toHaveText("Local");
  await expect(ed.getByTestId("as-model-identifier")).toHaveText("expr-local");
  await expect(ed.getByTestId("as-model-identifier-select")).toHaveValue("expr-local");
  await expect(mod("output", "text")).toBeChecked();
  await expect(mod("output", "image")).not.toBeChecked();
  await expect(ed.getByTestId("as-model-structured")).toBeChecked();
  await expect(ed.getByTestId("as-model-tools")).not.toBeChecked();
  await expect(limit("outputTokens").getByTestId("as-model-limit-value")).toHaveValue("4000");
  await expect(limit("timeMs").getByTestId("as-model-limit-value")).toHaveValue("30000");
  await expect(setting(ed, "seed").getByTestId("as-model-setting-value")).toHaveValue("7");
  await ed.getByTestId("as-model-test-skill").selectOption({ label: "Take skill · r1" });

  // the permitted isolated check: one adapter call, requested vs declared vs observed, nothing recorded
  for (const [k, v] of [["remaining", "5"], ["width", "3"]]) {
    await ed.getByTestId("as-model-test-input-add").click();
    await ed.getByTestId("as-model-test-input-name").last().fill(k);
    await ed.getByTestId("as-model-test-input-value").last().fill(v);
  }
  await ed.getByTestId("as-model-test-go").click();
  const out = ed.getByTestId("as-model-test-out");
  await expect(out).toHaveAttribute("data-ran", "true");
  await expect(out).toHaveAttribute("data-calls", "1");
  await expect(out).toHaveAttribute("data-recorded", "false");
  await expect(out.getByTestId("as-model-test-declared")).toHaveText("structured, text, tools");
  await expect(out.getByTestId("as-model-test-observed")).toHaveText("structured");
  // each capability in its own row: requested, declared and observed apart, a mismatch flagged
  const capRow = (k: string) => out.locator(`[data-testid="as-model-test-cap"][data-capability="${k}"]`);
  await expect(out.getByTestId("as-model-test-cap")).toHaveCount(6);
  await expect(out.getByTestId("as-model-test-identity-requested")).toHaveText("expr-local");
  await expect(out.getByTestId("as-model-test-identity-observed")).toHaveText("expr-local");
  await expect(capRow("model")).toHaveAttribute("data-state", "match");
  await expect(capRow("structuredOutput").getByTestId("as-model-test-cap-declared")).toHaveText("yes");
  await expect(capRow("structuredOutput").getByTestId("as-model-test-cap-observed")).toHaveText("yes");
  await expect(capRow("toolSupport").getByTestId("as-model-test-cap-declared")).toHaveText("yes");
  await expect(capRow("toolSupport").getByTestId("as-model-test-cap-observed")).toHaveText("yes");
  await expect(capRow("limits.outputTokens").getByTestId("as-model-test-cap-observed")).toHaveText("5");
  await expect(capRow("limits.outputTokens")).toHaveAttribute("data-state", "match");
  await expect(out.getByTestId("as-model-test-result")).toContainText('outcome done · {"taken":3,"left":2}');
  await expect(out.getByTestId("as-model-test-result")).toContainText("nothing recorded");
  // a precondition of the Skill is the adapter's own error
  await ed.getByTestId("as-model-test-input-value").last().fill("0");
  await ed.getByTestId("as-model-test-go").click();
  await expect(out.getByTestId("as-model-test-result")).toContainText("failed: precondition_failed");
  expect(await runsOf(call, store, project)).toEqual([]);
  expect(errs).toEqual([]);
});

test("Agent Studio editors: a Tool pins a registered operation with typed ports, a denied write dispatches nothing, a permitted test reaches only the isolated sink; a Policy shows each rule beside its effective result", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `et-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);

  // a Tool on the isolated-sink operation: the operation pins effect, grants and retry; the Tool sets the rest
  let ed = await create(view, "tool", "Record note");
  await ed.getByTestId("as-tool-capability").selectOption("tool.isolated-sink@1");
  const contract = ed.getByTestId("as-tool-contract");
  await expect(contract).toHaveAttribute("data-effect", "write");
  await expect(contract).toHaveAttribute("data-types-from", "tool");
  await expect(ed.getByTestId("as-tool-effect")).toHaveText("write (isolated sink)");
  await expect(ed.getByTestId("as-tool-retry")).toContainText("keyed");
  // the grants follow the scope the Tool asks for
  await expect(ed.getByTestId("as-tool-grants")).toHaveText("read");
  await ed.getByTestId("as-tool-scope").selectOption("write");
  await expect(ed.getByTestId("as-tool-grants")).toHaveText("write");
  for (const [k, t] of [["note", "Text"], ["count", "Integer"]]) {
    await ed.getByTestId("as-tool-port-name").fill(k);
    await ed.getByTestId("as-tool-port-new-type").selectOption(t);
    await ed.getByTestId("as-tool-port-add").click();
    await expect(ed.locator(`[data-testid="as-tool-port"][data-name="${k}"]`)).toBeVisible();
  }
  // a timeout out of range is refused at its field
  await ed.getByTestId("as-tool-timeout").fill("0");
  await expect(ed.locator('[data-testid="as-field-error"][data-path="timeoutMs"]')).toHaveAttribute("data-code", "invalid_timeout");
  await ed.getByTestId("as-tool-timeout").fill("5000");
  await expect(ed.locator('[data-testid="as-field-error"][data-path="timeoutMs"]')).toHaveCount(0);
  await ed.locator('[data-testid="as-tool-arg"][data-port="count"]').fill("1");
  await freeze(ed);
  let items = await catalog(call, store, project);
  expect((await revisionBody(call, store, latest(items, "Record note"))).body).toEqual(
    { capability: "tool.isolated-sink@1", scope: "write", inputs: { note: "Text", count: "Integer" }, timeoutMs: 5000, args: { count: 1 } });
  // a read Tool on the echo operation
  ed = await create(view, "tool", "Echo");
  await ed.getByTestId("as-tool-capability").selectOption("tool.read-echo@1");
  await expect(ed.getByTestId("as-tool-contract")).toHaveAttribute("data-effect", "read");
  await ed.getByTestId("as-tool-port-name").fill("q");
  await ed.getByTestId("as-tool-port-new-type").selectOption("Text");
  await ed.getByTestId("as-tool-port-add").click();
  await freeze(ed);

  // a Policy: each requested rule beside its effective result and the reason for a denial; no provider call
  ed = await create(view, "policy", "Read only");
  const grant = (g: string) => ed.locator(`[data-testid="as-policy-grant"][data-grant="${g}"]`);
  await expect(grant("read")).toBeChecked();
  await grant("network").check();
  const rule = (r: string) => ed.locator(`[data-testid="as-policy-rule"][data-rule="${r}"]`);
  await expect(rule("allow network")).toHaveAttribute("data-denied", "true");
  await expect(rule("allow network")).toContainText("never granted");
  await expect(rule("allow read")).toHaveAttribute("data-denied", "false");
  await expect(rule("allow read").getByTestId("as-policy-effective")).toHaveText("read");
  await ed.getByTestId("as-policy-budget").fill("9");
  await expect(rule("budget").getByTestId("as-policy-effective")).toHaveText("9");
  await ed.locator('[data-testid="as-policy-ask"][data-label="Echo · r1"]').check();
  await ed.locator('[data-testid="as-policy-ask"][data-label="Record note · r1"]').check();
  const asked = ed.getByTestId("as-policy-request");
  await expect(asked).toHaveCount(2);
  await expect(asked.nth(0)).toHaveAttribute("data-decision", "permit");
  await expect(asked.nth(1)).toHaveAttribute("data-decision", "deny");
  await expect(asked.nth(1)).toContainText("does not grant write");
  await expect(ed.getByTestId("as-policy-calls")).toHaveAttribute("data-calls", "0");
  await expect(ed.getByTestId("as-policy-calls")).toHaveAttribute("data-dispatches", "0");
  // network is never granted on this host: the Policy is frozen without it
  await grant("network").uncheck();
  await freeze(ed);
  ed = await create(view, "policy", "Test sink");
  await ed.locator('[data-testid="as-policy-grant"][data-grant="write"]').check();
  await freeze(ed);
  expect(await runsOf(call, store, project)).toEqual([]);

  // back to the write Tool: the preview checks the arguments and the decision, and executes nothing
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="tool"][data-name="Record note"]').click();
  ed = view.getByTestId("as-editor");
  await expect(ed.getByTestId("as-title")).toHaveText("Record note");
  await ed.locator('[data-testid="as-tool-arg"][data-port="note"]').fill("hello");
  await ed.locator('[data-testid="as-tool-arg"][data-port="count"]').fill("2");
  await ed.getByTestId("as-tool-policy").selectOption({ label: "Read only · r1" });
  const decision = ed.getByTestId("as-tool-decision");
  await expect(decision).toHaveAttribute("data-decision", "deny");
  await expect(decision).toContainText("does not grant write");
  await expect(ed.getByTestId("as-tool-preview-args")).toHaveText('{"count":2,"note":"hello"}');
  // a denied write: an audit record, nothing in the sink
  await ed.getByTestId("as-tool-execute").click();
  const run = ed.getByTestId("as-tool-run");
  await expect(run).toHaveAttribute("data-status", "denied");
  await expect(run).toHaveAttribute("data-sink", "0");
  await expect(run.getByTestId("as-tool-run-sink")).toContainText("no write");
  // permitted: one write, in the isolated sink only
  await ed.getByTestId("as-tool-policy").selectOption({ label: "Test sink · r1" });
  await expect(decision).toHaveAttribute("data-decision", "permit");
  await ed.getByTestId("as-tool-execute").click();
  await expect(run).toHaveAttribute("data-status", "ok");
  await expect(run).toHaveAttribute("data-sink", "1");
  await expect(run.getByTestId("as-tool-sink-row")).toContainText('{"count":2,"note":"hello"}');
  // the read Tool on fixture arguments: its result, no write
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="tool"][data-name="Echo"]').click();
  await expect(ed.getByTestId("as-title")).toHaveText("Echo");
  await ed.locator('[data-testid="as-tool-arg"][data-port="q"]').fill("fixture");
  await ed.getByTestId("as-tool-policy").selectOption({ label: "Read only · r1" });
  await expect(decision).toHaveAttribute("data-decision", "permit");
  await ed.getByTestId("as-tool-execute").click();
  await expect(run).toHaveAttribute("data-status", "ok");
  await expect(run).toHaveAttribute("data-sink", "0");
  await expect(run.getByTestId("as-tool-run-result")).toContainText('"q": "fixture"');
  // no run was started for any of it
  expect(await runsOf(call, store, project)).toEqual([]);
  items = await catalog(call, store, project);
  expect(items.find((i) => i.name === "Record note")!.revisions).toHaveLength(1);
  expect(errs).toEqual([]);
});

test("Agent Studio editors: a Policy rule is built from the server's vocabulary (role, operation, resource selector, effect ceiling, projection), shows its effective result and denial reason, and previews a permitted and a denied request after reopening", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ep-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  // a read Tool with a record result, a write Tool and a Role, all through their forms
  let ed = await create(view, "tool", "Lookup");
  await ed.getByTestId("as-tool-capability").selectOption("tool.read-echo@1");
  await ed.getByTestId("as-tool-port-name").fill("query");
  await ed.getByTestId("as-tool-port-new-type").selectOption("Text");
  await ed.getByTestId("as-tool-port-add").click();
  await ed.getByTestId("as-tool-result").selectOption("EchoReply");
  await freeze(ed);
  ed = await create(view, "tool", "Sink");
  await ed.getByTestId("as-tool-capability").selectOption("tool.isolated-sink@1");
  await ed.getByTestId("as-tool-scope").selectOption("write");
  await ed.getByTestId("as-tool-port-name").fill("text");
  await ed.getByTestId("as-tool-port-new-type").selectOption("Text");
  await ed.getByTestId("as-tool-port-add").click();
  await freeze(ed);
  ed = await create(view, "role", "Reader");
  await ed.getByTestId("as-role-title").fill("Reader");
  await freeze(ed);

  ed = await create(view, "policy", "Wiki reader");
  // the grant checkboxes are the host's registry; a grant the host never gives is marked
  const grant = (g: string) => ed.locator(`[data-testid="as-policy-grant"][data-grant="${g}"]`);
  await expect(grant("read")).toBeChecked();
  await expect(grant("sink_write")).toBeVisible();
  await expect(grant("gpu").locator("xpath=..")).toHaveText("gpu (never on this host)");
  await expect(ed.getByTestId("as-policy-rules-none")).toBeVisible();
  // rule 1: Reader may call the echo operation on Lookup for wiki/* queries, effect ≤ read, projecting `ok`
  await ed.getByTestId("as-policy-rule-add").click();
  let card = ed.locator('[data-testid="as-policy-rule-card"][data-index="0"]');
  await card.getByTestId("as-policy-rule-role").selectOption({ label: "Reader · r1" });
  await card.getByTestId("as-policy-rule-tool").selectOption({ label: "Lookup · r1 — tool.read-echo@1 (read)" });
  await card.getByTestId("as-policy-rule-ops-all").uncheck();
  await expect(card.getByTestId("as-policy-rule-reason")).toContainText("denied: the rule allows no operation");
  await card.locator('[data-testid="as-policy-rule-op"][data-op="tool.read-echo@1"]').check();
  await card.locator('[data-testid="as-policy-rule-res-on"][data-port="query"]').check();
  await card.locator('[data-testid="as-policy-rule-res"][data-port="query"]').fill("wiki/*");
  await card.getByTestId("as-policy-rule-effect").selectOption("read");
  await card.getByTestId("as-policy-rule-fields-all").uncheck();
  await card.locator('[data-testid="as-policy-rule-field"][data-field="ok"]').check();
  await card.getByTestId("as-policy-rule-maxcalls").fill("5");
  const result = (n: number) => ed.locator(`[data-testid="as-policy-rule"][data-rule="rule ${n}"]`);
  await expect(result(1)).toHaveAttribute("data-denied", "false");
  await expect(result(1).getByTestId("as-policy-effective")).toHaveText(
    "Reader · r1 may call tool.read-echo@1 on Lookup · r1 (query ∈ {wiki/*}) with effect ≤ read, projecting ok, at most 5 calls");
  await expect(result(1).getByTestId("as-policy-rule-reason")).toHaveText("no denial");
  // a malformed limit is refused at its field
  await card.getByTestId("as-policy-rule-maxcalls").fill("99");
  await expect(card.locator('[data-testid="as-field-error"][data-path="rules[0].limits.maxCalls"]')).toHaveAttribute("data-code", "invalid_limits");
  await card.getByTestId("as-policy-rule-maxcalls").fill("5");
  await expect(card.getByTestId("as-field-error")).toHaveCount(0);
  // rule 2: the write Tool under a read ceiling is denied, with the reason beside it
  await ed.getByTestId("as-policy-rule-add").click();
  card = ed.locator('[data-testid="as-policy-rule-card"][data-index="1"]');
  await card.getByTestId("as-policy-rule-tool").selectOption({ label: "Sink · r1 — tool.isolated-sink@1 (write)" });
  await card.getByTestId("as-policy-rule-effect").selectOption("read");
  await expect(result(2)).toHaveAttribute("data-denied", "true");
  await expect(result(2).getByTestId("as-policy-rule-reason")).toHaveText("denied: the rule's effect ceiling is read: the Tool writes");
  await expect(result(2).getByTestId("as-policy-rule-inherits")).toContainText("role: every role");
  // made required, it contradicts its own ceiling: refused at the field
  await card.getByTestId("as-policy-rule-required").check();
  await expect(card.locator('[data-testid="as-field-error"][data-path="rules[1].required"]')).toHaveAttribute("data-code", "contradictory_binding");
  await card.getByTestId("as-policy-rule-required").uncheck();
  await expect(card.getByTestId("as-field-error")).toHaveCount(0);
  await freeze(ed);
  const items = await catalog(call, store, project);
  const frozen = (await call("GET", `/studio/stores/${store}/revisions/${latest(items, "Wiki reader")}`)).body.body;
  expect(frozen.rules).toEqual([
    { role: latest(items, "Reader"), tool: latest(items, "Lookup"), operations: ["tool.read-echo@1"], resources: { query: ["wiki/*"] }, effect: "read", fields: ["ok"], limits: { maxCalls: 5 } },
    { tool: latest(items, "Sink"), effect: "read" }]);

  // reopened, the form shows the same rules; the preview permits and denies without a provider call
  await view.locator('[data-testid="as-item"][data-kind="tool"][data-name="Lookup"]').click();
  await expect(ed.getByTestId("as-title")).toHaveText("Lookup");
  await view.locator('[data-testid="as-item"][data-kind="policy"][data-name="Wiki reader"]').click();
  await expect(ed.getByTestId("as-title")).toHaveText("Wiki reader");
  card = ed.locator('[data-testid="as-policy-rule-card"][data-index="0"]');
  await expect(card.getByTestId("as-policy-rule-role").locator("option:checked")).toHaveText("Reader · r1");
  await expect(card.locator('[data-testid="as-policy-rule-res"][data-port="query"]')).toHaveValue("wiki/*");
  await expect(card.locator('[data-testid="as-policy-rule-field"][data-field="ok"]')).toBeChecked();
  await expect(card.locator('[data-testid="as-policy-rule-field"][data-field="echo"]')).not.toBeChecked();
  await expect(result(1).getByTestId("as-policy-rule-reason")).toHaveText("no denial");
  await expect(result(2)).toHaveAttribute("data-denied", "true");
  const req = ed.getByTestId("as-policy-req");
  const ask = async (role: string | null, query: string) => {
    await req.getByTestId("as-policy-req-tool").selectOption({ label: "Lookup · r1" });
    await req.getByTestId("as-policy-req-role").selectOption(role ? { label: `as ${role}` } : { label: "no role" });
    await req.locator('[data-testid="as-policy-req-arg"][data-port="query"]').fill(query);
    await req.getByTestId("as-policy-req-add").click();
  };
  await ask("Reader · r1", "wiki/home");
  await ask("Reader · r1", "etc/passwd");
  await ask(null, "wiki/home");
  const asked = ed.getByTestId("as-policy-request");
  await expect(asked).toHaveCount(3);
  await expect(asked.nth(0)).toHaveAttribute("data-decision", "permit");
  await expect(asked.nth(0)).toContainText("rule 1 permits it");
  await expect(asked.nth(1)).toHaveAttribute("data-decision", "deny");
  await expect(asked.nth(1)).toContainText("query 'etc/passwd' is outside the rule's selector");
  await expect(asked.nth(2)).toHaveAttribute("data-decision", "deny");
  await expect(asked.nth(2)).toContainText("no rule of the policy covers Lookup");
  await expect(ed.getByTestId("as-policy-calls")).toHaveAttribute("data-calls", "0");
  await expect(ed.getByTestId("as-policy-calls")).toHaveAttribute("data-dispatches", "0");
  expect(await runsOf(call, store, project)).toEqual([]);
  expect(errs).toEqual([]);
});

test("Agent Studio editors: a Type is one draft in form, table and raw views; its sample keeps zero and false, and null, absence and duplicate keys get distinct diagnostics", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ey-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const ed = await create(view, "type", "Counts");
  await expect(ed.getByTestId("as-type-kind").first()).toHaveValue("record");
  const field = (f: string) => ed.locator(`[data-testid="as-type-field"][data-field="${f}"]`);
  for (const [f, t, required] of [["count", "Integer", true], ["flag", "Boolean", true], ["note", "Text", false], ["rows", "collection", false]] as const) {
    await ed.getByTestId("as-type-field-name").first().fill(f);
    await ed.getByTestId("as-type-field-add").first().click();
    await expect(field(f)).toBeVisible();
    if (t === "collection") await field(f).getByTestId("as-type-kind").first().selectOption("collection");
    else await field(f).getByTestId("as-type-ref").first().selectOption(t);
    if (required) await field(f).getByTestId("as-type-required").check();
  }
  // the table is the same draft
  await ed.getByTestId("as-type-view-table").click();
  await expect(ed.getByTestId("as-type-row")).toHaveCount(4);
  await expect(ed.locator('[data-testid="as-type-row"][data-field="flag"] [data-testid="as-type-row-required"]')).toBeChecked();
  await ed.locator('[data-testid="as-type-row"][data-field="note"] [data-testid="as-type-row-nullable"]').check();
  await ed.locator('[data-testid="as-type-row"][data-field="note"] [data-testid="as-type-row-nullable"]').uncheck();
  // and so is the raw view
  await ed.getByTestId("as-type-view-raw").click();
  const raw = JSON.parse(await ed.getByTestId("as-type-raw").inputValue());
  expect(raw.fields.map((f: { id: string }) => f.id)).toEqual(["count", "flag", "note", "rows"]);
  expect(raw.fields[3].type).toMatchObject({ kind: "collection", key: "id" });
  await ed.getByTestId("as-type-view-form").click();

  // a sample in WAW's value form: zero and false are values, kept as they are
  await ed.getByTestId("as-type-sample-add").click();
  await ed.getByTestId("dat-edit-sample_count").fill("0");
  await ed.getByTestId("dat-edit-sample_flag").selectOption("false");
  await expect(ed.getByTestId("as-type-sample-json")).toHaveText('{"count":0,"flag":false}');
  await expect(ed.getByTestId("as-type-sample-check")).toHaveAttribute("data-valid", "true");
  // two rows with the same key are marked in the form and refused by the store
  await ed.getByTestId("dat-edit-sample_rows_add").click();
  for (let i = 0; i < 2; i++) {
    await ed.getByTestId("dat-edit-sample_rows_append").click();
    await ed.getByTestId(`dat-edit-sample_rows_${i}_id`).fill("a");
  }
  await expect(ed.getByTestId("dat-edit-sample_rows_1_invalid")).toContainText("already used by row 1");
  await expect(ed.getByTestId("as-type-sample-check")).toHaveAttribute("data-valid", "false");
  await expect(ed.getByTestId("as-type-sample-diags").locator('[data-code="duplicate_key"]')).toHaveAttribute("data-path", "rows[id=a]");
  await ed.getByTestId("dat-edit-sample_rows_1_id").fill("b");
  await expect(ed.getByTestId("as-type-sample-check")).toHaveAttribute("data-valid", "true");
  await freeze(ed);
  const items = await catalog(call, store, project);
  const body = (await revisionBody(call, store, latest(items, "Counts"))).body;
  expect(body.sample).toEqual({ count: 0, flag: false, rows: [{ id: "a" }, { id: "b" }] });
  expect(body.type.fields.map((f: { id: string; required: boolean; nullable: boolean }) => [f.id, f.required, f.nullable]))
    .toEqual([["count", true, false], ["flag", true, false], ["note", false, false], ["rows", false, false]]);

  // pasted text: null on a non-nullable field, a missing required field and a duplicate key are three diagnostics
  const text = ed.getByTestId("as-type-text"), result = ed.getByTestId("as-type-text-result");
  await text.fill('{"flag": false, "note": null, "rows": [{"id": "a"}, {"id": "a"}]}');
  await ed.getByTestId("as-type-text-check").click();
  await expect(result).toHaveAttribute("data-valid", "false");
  const codes = result.getByTestId("as-type-text-diags").locator("li");
  await expect(codes).toHaveCount(3);
  expect((await codes.evaluateAll((ls) => ls.map((l) => `${l.getAttribute("data-path")} ${l.getAttribute("data-code")}`))).sort())
    .toEqual(["count missing_required", "note null_not_allowed", "rows[id=a] duplicate_key"]);
  // a key written twice in one object is its own diagnostic (no last-one-wins)
  await text.fill('{"count": 0, "count": 1, "flag": false}');
  await ed.getByTestId("as-type-text-check").click();
  await expect(result).toHaveAttribute("data-valid", "false");
  await expect(result.getByTestId("as-type-text-diags").locator("li")).toHaveCount(1);
  await expect(result.getByTestId("as-type-text-diags").locator("li")).toHaveAttribute("data-code", "duplicate_member");
  await text.fill('{"count": 0, "flag": false}');
  await ed.getByTestId("as-type-text-check").click();
  await expect(result).toHaveAttribute("data-valid", "true");
  await expect(result).toContainText('valid: {"count":0,"flag":false}');
  expect(errs).toEqual([]);
});

test("Agent Studio editors: an Agent binds its typed ports, an outcome, a new Skill, Model, Role and Policy in its own form; a missing outcome blocks the freeze", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ea-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await skill(view, "Take skill", "take-width", SKILL_TEXT);
  let ed = await create(view, "model", "Take model");
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  await freeze(ed);
  ed = await create(view, "role", "Taker");
  await ed.getByTestId("as-role-title").fill("Taker");
  await freeze(ed);
  ed = await create(view, "policy", "Local");
  await freeze(ed);

  ed = await create(view, "agent", "Take");
  for (const [side, ports] of [["inputs", IFACE.inputs], ["outputs", IFACE.outputs]] as const) {
    for (const [p, t] of Object.entries(ports)) {
      await ed.getByTestId(`as-agent-${side}-name`).fill(p);
      await ed.getByTestId(`as-agent-${side}-type`).selectOption(t);
      await ed.getByTestId(`as-agent-${side}-add`).click();
      await expect(ed.locator(`[data-testid="as-agent-port"][data-side="${side}"][data-name="${p}"]`)).toBeVisible();
    }
  }
  await ed.getByTestId("as-agent-instructions").fill("Take.");
  await ed.getByTestId("as-agent-model").selectOption({ label: "Take model · r1" });
  await ed.getByTestId("as-agent-skill").selectOption({ label: "Take skill · r1" });
  await ed.getByTestId("as-agent-role").selectOption({ label: "Taker · r1" });
  await ed.getByTestId("as-agent-policy").selectOption({ label: "Local · r1" });
  // no outcome yet: the diagnostic is at the outcomes, and the freeze is refused
  await expect(ed.locator('[data-testid="as-field-error"][data-path="interface.outcomes"]')).toHaveAttribute("data-code", "missing_outcomes");
  await ed.getByTestId("as-freeze").click();
  await expect(shellMsg(ed)).toHaveAttribute("data-error", "true");
  await ed.getByTestId("as-agent-outcome-name").fill("done");
  await ed.getByTestId("as-agent-outcome-add").click();
  await expect(ed.locator('[data-testid="as-agent-outcome"][data-name="done"] [data-testid="as-agent-outcome-port"]:checked')).toHaveCount(2);
  await expect(ed.locator('[data-testid="as-field-error"][data-path="interface.outcomes"]')).toHaveCount(0);
  await freeze(ed);
  const items = await catalog(call, store, project);
  const rev = latest(items, "Take");
  const agent = await revisionBody(call, store, rev);
  expect(agent.body).toMatchObject({ interface: IFACE, instructions: "Take.", model: latest(items, "Take model"), skill: latest(items, "Take skill"),
    role: latest(items, "Taker"), policy: latest(items, "Local"), tools: [] });
  const pins = Object.fromEntries((agent.pins as { site: string; revision: string }[]).map((p) => [p.site, p.revision]));
  expect(pins).toMatchObject({ model: latest(items, "Take model"), skill: latest(items, "Take skill"), role: latest(items, "Taker"), policy: latest(items, "Local") });
  // reopened, the form shows the same bindings
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="agent"][data-name="Take"]').click();
  await expect(ed.getByTestId("as-title")).toHaveText("Take");
  await expect(ed.getByTestId("as-agent-role")).toHaveValue(latest(items, "Taker"));
  await expect(ed.getByTestId("as-agent-skill")).toHaveValue(latest(items, "Take skill"));
  await expect(ed.locator('[data-testid="as-agent-port"]')).toHaveCount(4);
  expect(errs).toEqual([]);
});
