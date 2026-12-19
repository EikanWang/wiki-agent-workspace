/** Agent Studio data (V13 DAT-01..04, DAT-07, UIX-02, NATIVE/DATA): the Designer's data inspector on the profile
 * sample — value versions edited in WAW's typed value form, an attachment, a literal projection applied to the draft,
 * the preview of the projection site, the impact of a type revision with its adoption (refused at the port when the
 * change is incompatible), and one row of a folded collection exposed through a projection task.
 *
 * Every type, component and workflow is made from a blank project (through the store's API, as a script would: the
 * authoring of each is tested in agentstudio_editors and agentstudio_designer); the data steps are made in the UI.
 * The values come from the V13 profile sample. Each test adds its own store. */
import { expect, test } from "@playwright/test";
import { blankProject, dat, login, op, personalReady, selectData, selectNode, shellMsg } from "./agentstudio_helpers";
import { fixture, graph, launch, outputs, profile, reopen, revisionsOf } from "./agentstudio_profile";

test.use({ viewport: { width: 1680, height: 1300 } });
test.setTimeout(300000);
test.use({ actionTimeout: 15000 });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

test("Agent Studio data: DAT-01, DAT-04 and NATIVE/DATA — a row appended, a map entry, a document and an attachment become new value versions that survive a reload; the preview runs nothing and the Analyst still receives expected A", async ({ page }) => {
  const { call, errs } = await login(page);
  await personalReady(call);
  const store = `da-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const P = await profile(call, store, project, { Analysis: (a) => graph(a) });
  const expA = fixture("expected-A.json");
  await P.freeze("goalUs", "LatencyUs", 70);
  const v1 = await P.freeze("profile", "KernelProfile", P.value("input-initial.json"));
  const wf = await reopen(page, view, store, "Analysis");
  const revs = await revisionsOf(call, store, project);

  // the run input's versions, in WAW's typed value form
  await selectData(wf, "source");
  const vals = wf.getByTestId("as-data-values");
  await expect(vals).toHaveAttribute("data-port", "profile");
  await expect(vals).toHaveAttribute("data-count", "1");
  await expect(vals.getByTestId("as-data-value")).toHaveAttribute("data-version", v1);
  await expect(vals.getByTestId("dat-edit-as_source_counters_row")).toHaveCount(2);
  await expect(vals.getByTestId("as-data-freeze")).toBeDisabled();
  // DAT-01: append the L2 row to the declared collection, freeze it as v2 (based on v1)
  await vals.getByTestId("dat-edit-as_source_counters_append").click();
  await vals.getByTestId("dat-edit-as_source_counters_2_id").fill("l2_hit");
  await vals.getByTestId("dat-edit-as_source_counters_2_value").fill("87");
  await vals.getByTestId("dat-edit-as_source_counters_2_unit").selectOption("%");
  await vals.getByTestId("as-data-freeze").click();
  await expect(wf.getByTestId("as-data-msg")).toContainText("value version 2 of profile frozen (based on v1): no type or workflow revision changed");
  await expect(vals).toHaveAttribute("data-count", "2");
  const listed = (await P.ok("GET", `/projects/${project}/data/values?port=profile`)).values;
  expect(listed.map((v: any) => [v.number, v.baseVersion])).toEqual([[1, null], [2, v1]]);
  expect(listed[1].value.counters.map((c: any) => c.id)).toEqual(["bandwidth", "occupancy", "l2_hit"]);
  expect(await revisionsOf(call, store, project)).toBe(revs);  // no type or graph revision
  const r2 = await launch(wf, { profile: "v2", goalUs: "v1" });
  expect(await outputs(call, store, r2)).toEqual(expA.terminalOutput);

  // NATIVE/DATA and DAT-04: extend the record's map, edit the Markdown document, attach another trace
  await selectData(wf, "source");
  await expect(vals.getByTestId("as-data-value")).toHaveAttribute("data-version", listed[1].inputVersion);
  await vals.getByTestId("dat-edit-as_source_extra_key").fill("dtype");
  await vals.getByTestId("dat-edit-as_source_extra_add").click();
  await vals.getByTestId("dat-edit-as_source_extra_dtype").fill("fp16");
  const note = "# Note\n\n<script>window.__ran = 1</script> `rm -rf /`";
  await vals.getByTestId("dat-edit-as_source_analysis").fill(note);
  await expect(vals.getByTestId("dat-edit-as_source_analysis_media")).toHaveText("text/markdown");
  await vals.getByTestId("as-data-attach-open").click();
  await vals.getByTestId("as-data-attach-text").fill("test-trace-8");
  await vals.getByTestId("as-data-attach-go").click();
  await expect(vals.getByTestId("as-data-attach-msg")).toContainText("attached: trace names it");
  const art = vals.locator('[data-testid="as-data-artifact"][data-field="trace"]');
  await expect(art).toHaveAttribute("data-known", "true");
  await expect(art).toContainText("the bytes are not shown");
  await expect(art).not.toContainText("test-trace-8");
  const ref = (await art.getAttribute("data-ref"))!;
  expect(ref).not.toBe(P.trace.ref);
  // the preview of the projection site on the edited value: expected A's view; nothing runs
  const runsBefore = (await P.ok("GET", `/projects/${project}/runs`)).runs.length;
  await vals.getByTestId("as-data-preview-go").click();
  await expect(vals.getByTestId("as-data-preview-state")).toHaveAttribute("data-ok", "true");
  expect(JSON.parse(await vals.getByTestId("as-data-preview-output").innerText())).toEqual({ view: expA.agentInput.profile });
  expect((await P.ok("GET", `/projects/${project}/runs`)).runs.length).toBe(runsBefore);
  await vals.getByTestId("as-data-freeze").click();
  await expect(wf.getByTestId("as-data-msg")).toContainText("value version 3 of profile frozen (based on v2)");
  expect(await page.evaluate(() => (window as any).__ran)).toBeUndefined();  // the document is text, never rendered

  // reopen: the map, the document and the trace reference are kept; v1 and v2 are as they were
  const again = await reopen(page, view, store, "Analysis");
  await selectData(again, "source");
  const v = again.getByTestId("as-data-values");
  await expect(v).toHaveAttribute("data-count", "3");
  await expect(v.getByTestId("dat-edit-as_source_extra_dtype")).toHaveValue("fp16");
  await expect(v.getByTestId("dat-edit-as_source_extra_shape")).toHaveValue("1024 x 4096");
  await expect(v.getByTestId("dat-edit-as_source_analysis")).toHaveValue(note);
  await expect(v.locator('[data-testid="as-data-artifact"][data-field="trace"]')).toHaveAttribute("data-ref", ref);
  await v.getByTestId("as-data-version").selectOption({ label: "v1" });
  await expect(v.getByTestId("dat-edit-as_source_counters_row")).toHaveCount(2);
  await expect(v.locator('[data-testid="dat-edit-as_source_extra_entry"]')).toHaveCount(1);
  const all = (await P.ok("GET", `/projects/${project}/data/values?port=profile`)).values;
  expect(all[0].value).toEqual(listed[0].value);
  expect(all[2].value).toMatchObject({ extra: { shape: "1024 x 4096", dtype: "fp16" }, analysis: { mediaType: "text/markdown", text: note }, trace: { ref, version: 1 } });
  // the old projection is unchanged: the Analyst still receives expected A from v3 (no map, document or trace)
  const r3 = await launch(again, { profile: "v3", goalUs: "v1" });
  expect(await outputs(call, store, r3)).toEqual(expA.terminalOutput);
  const data = JSON.stringify((await P.ok("GET", `/runs/${r3}/invocations`)));
  expect(data).not.toContain("fp16");
  expect(await revisionsOf(call, store, project)).toBe(revs);
  expect(errs).toEqual([]);
});

test("Agent Studio data: DAT-02, DAT-03 and UIX-02 — a reviewed projection change gives only its binding L2 in selection order; the inspector shows a type's impact, an optional field is adopted, a unit change is blocked at the port and the old run and the other site stay unchanged", async ({ page }) => {
  const { call, errs } = await login(page);
  await personalReady(call);
  const store = `db-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const P = await profile(call, store, project, { Analysis: (a) => graph(a), "Other analysis": (a) => graph(a) });
  const expA = fixture("expected-A.json"), expB = fixture("expected-B.json");
  await P.freeze("goalUs", "LatencyUs", 70);
  await P.freeze("profile", "KernelProfile", P.value("input-initial.json"));
  await P.freeze("profile", "KernelProfile", P.value("input-expanded.json"));
  await P.freeze("profile", "KernelProfile", P.value("input-reordered.json"));
  const wf = await reopen(page, view, store, "Analysis");
  const r1 = await launch(wf, { profile: "v3", goalUs: "v1" });
  expect(await outputs(call, store, r1)).toEqual(expA.terminalOutput);
  const old = (await P.ok("GET", `/runs/${r1}`)).outputs;

  // DAT-02: the literal projection, edited in the typed form, previewed on the reordered sample, applied and frozen
  await selectData(wf, "map");
  const lit = wf.getByTestId("as-data-literal");
  await lit.getByTestId("dat-edit-as_lit_map_requiredIds_append").click();
  await lit.getByTestId("dat-edit-as_lit_map_requiredIds_1").fill("l2_hit");
  await lit.locator('[data-testid="as-data-preview-input"][data-port="profile"]').selectOption({ label: "v3" });
  await lit.getByTestId("as-data-preview-go").click();
  await expect(lit.getByTestId("as-data-preview-state")).toHaveAttribute("data-ok", "true");
  expect(JSON.parse(await lit.getByTestId("as-data-preview-output").innerText())).toEqual({ view: expB.agentInput.profile });
  await lit.locator('[data-testid="as-data-preview-input"][data-port="profile"]').selectOption({ label: "v1" });
  await lit.getByTestId("as-data-preview-go").click();
  await expect(lit.getByTestId("as-data-preview-state")).toHaveAttribute("data-ok", "false");
  await expect(lit.getByTestId("as-data-preview-diag").first()).toHaveAttribute("data-code", "missing_selected_id");
  await lit.getByTestId("as-data-literal-apply").click();
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("unsaved changes");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "2");
  const rb = await launch(wf, { profile: "v3", goalUs: "v1" }, 2);
  const re = await launch(wf, { profile: "v2", goalUs: "v1" }, 2);
  const ra = await launch(wf, { profile: "v3", goalUs: "v1" }, 1);
  expect(await outputs(call, store, rb)).toEqual(expB.terminalOutput);  // by id, in the declared selection order
  expect(await outputs(call, store, re)).toEqual(expB.terminalOutput);
  expect(await outputs(call, store, ra)).toEqual(expA.terminalOutput);  // revision 1 keeps its own binding

  // UIX-02 / DAT-03: select the profile (a record with a document and its metadata); the inspector shows the impact
  await selectData(wf, "source");
  const imp = wf.getByTestId("as-data-impact");
  const site = (name: string) => imp.locator(`[data-testid="as-data-site"][data-name="${name}"]`);
  await expect(imp).toHaveAttribute("data-latest", "1");
  await expect(site("Analysis")).toHaveAttribute("data-current", "true");
  await expect(site("Other analysis")).toHaveAttribute("data-pinned", "1");
  // add an optional field to the type in its own editor (the dock): compatible, nobody is re-pinned
  await wf.locator('[data-testid="ncv-def"][data-kind="type"][data-name="KernelProfile"]').getByTestId("ncv-def-open").click();
  const ted = wf.getByTestId("as-editor");
  await expect(ted).toHaveAttribute("data-kind", "type");
  await ted.getByTestId("as-type-field-name").first().fill("host");
  await ted.getByTestId("as-type-field-add").first().click();
  await ted.locator('[data-testid="as-type-field"][data-field="host"]').getByTestId("as-type-ref").first().selectOption("Text");
  await ted.getByTestId("as-freeze").click();
  await expect(shellMsg(ted)).toHaveText("revision 2 frozen");
  await selectNode(wf, "project");
  await selectData(wf, "source");
  await expect(imp).toHaveAttribute("data-latest", "2");
  await expect(site("Analysis")).toHaveAttribute("data-pinned", "1");
  await expect(site("Analysis")).toHaveAttribute("data-compatible", "true");
  await expect(site("Analysis").getByTestId("as-data-change")).toHaveAttribute("data-change", "field_added");
  await expect(site("Analysis").getByTestId("as-data-change")).toHaveText("host added (optional) · compatible");
  await expect(site("Other analysis").getByTestId("as-data-adopt")).toHaveCount(0);  // only this workflow adopts here
  await site("Analysis").getByTestId("as-data-adopt").click();
  await expect(wf.getByTestId("as-msg").first()).toContainText("Revision 3: KernelProfile r2 adopted (was r1)");
  await expect(wf).toHaveAttribute("data-saved", "3");
  await selectData(wf, "source");
  await expect(site("Analysis")).toHaveAttribute("data-current", "true");
  await expect(site("Other analysis")).toHaveAttribute("data-pinned", "1");

  // change the unit of the selected latency: incompatible; the adoption is blocked at the port that reads the type
  await wf.locator('[data-testid="ncv-def"][data-kind="type"][data-name="KernelProfile"]').getByTestId("ncv-def-open").click();
  await ted.locator('[data-testid="as-type-unit"][data-path="type.fields[0].type"]').fill("ms");
  await ted.getByTestId("as-freeze").click();
  await expect(shellMsg(ted)).toHaveText("revision 3 frozen");
  await selectNode(wf, "project");
  await selectData(wf, "source");
  await expect(imp).toHaveAttribute("data-latest", "3");
  await expect(site("Analysis")).toHaveAttribute("data-compatible", "false");
  const ch = site("Analysis").getByTestId("as-data-change");
  await expect(ch).toHaveAttribute("data-change", "unit");
  await expect(ch).toHaveAttribute("data-path", "latencyUs");
  await expect(ch).toContainText("unit µs → ms (units never convert)");
  await site("Analysis").getByTestId("as-data-adopt").click();
  const at = imp.locator('[data-testid="as-data-blocked-at"][data-node="project"][data-port="source"]');
  await expect(at).toHaveAttribute("data-code", "incompatible_type");
  await expect(at).toHaveAttribute("data-path", "nodes.project.in.source");
  await at.getByTestId("as-data-blocked-go").click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "project");
  await expect(wf).toHaveAttribute("data-saved", "3");  // nothing adopted
  // the old run and the other site are unchanged
  expect((await P.ok("GET", `/runs/${r1}`)).outputs).toEqual(old);
  const other = (await P.ok("GET", `/projects/${project}/data/types/KernelProfile/impact`)).sites.find((s: any) => s.name === "Other analysis");
  expect(other.pinned.number).toBe(1);
  expect(other.number).toBe(1);
  expect(errs).toEqual([]);
});

test("Agent Studio data: DAT-07 — one collection of 100 rows stays one data node on one port; pinning a row is layout only; exposing it adds one typed projection task as a new revision and the run reads that row", async ({ page }) => {
  const { call, errs } = await login(page);
  await personalReady(call);
  const store = `dc-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const P = await profile(call, store, project, {});
  const sk = await P.component("skill", "Checker skill", { root: "checker", files: { "SKILL.md": { text: "---\nname: checker\ndescription: Name the counter.\nparameters: [counter, goalUs]\noutputs:\n  seen: \"counter.id\"\n---\n# Checker\n" } } });
  const mo = await P.component("model", "Checker model", { provider: "provider.expr@1", settings: {} });
  const checker = await P.component("agent", "Checker", { interface: { inputs: { counter: { type: "Counter", required: false }, goalUs: "LatencyUs" }, outputs: { seen: "Text" }, outcomes: { done: ["seen"] } },
    instructions: "You are Checker.", model: mo.revision, skill: sk.revision, tools: [], policy: null });
  await P.component("workflow", "Fold", graph(P.agent.revision, (g) => {
    g.data.seen = { type: "Text" };
    g.nodes.analyze.next = { done: { node: "check" } };
    g.nodes.check = { kind: "agent", handler: `agent.${checker.revision}`, in: { goalUs: "goal" }, out: { seen: "seen" }, next: { done: { node: "finish" } } };
  }));
  const rows = Array.from({ length: 100 }, (_, i) => ({ id: `c${String(i).padStart(3, "0")}`, value: i, unit: "%" }));
  rows[0] = { id: "bandwidth", value: 315, unit: "GB/s" };
  await P.freeze("profile", "KernelProfile", { latencyUs: 76, counters: rows });
  await P.freeze("goalUs", "LatencyUs", 70);
  const wf = await reopen(page, view, store, "Fold");
  const revs = await revisionsOf(call, store, project);

  await selectData(wf, "source");
  const panel = wf.getByTestId("ncv-rows");
  await expect(panel.getByTestId("ncv-rows-count")).toHaveText("100 rows keyed by id (fixture profile v1)");
  await panel.getByTestId("ncv-rows-filter").fill("c042");
  await expect(panel.getByTestId("ncv-row")).toHaveCount(1);
  await panel.locator('[data-testid="ncv-row"][data-row="c042"]').getByTestId("ncv-row-pin").click();
  await expect(panel.getByTestId("ncv-pinned")).toContainText("c042");
  expect(await revisionsOf(call, store, project)).toBe(revs);  // pinning is layout only
  await expect(wf).toHaveAttribute("data-saved", "1");
  // the collection is one data node; no port per row
  await expect(dat(wf, "source")).toHaveCount(1);
  const ex = panel.getByTestId("ncv-expose");
  await ex.getByTestId("ncv-expose-consumer").selectOption("check.counter");
  await ex.getByTestId("ncv-expose-preview").click();
  await expect(ex.getByTestId("ncv-expose-result")).toContainText("No port per row is created");
  expect(await revisionsOf(call, store, project)).toBe(revs);
  await ex.getByTestId("ncv-expose-commit").click();
  await expect(wf).toHaveAttribute("data-saved", "2");
  const def = (await P.ok("GET", `/definitions/${await wf.getAttribute("data-definition")}`)).body;
  const added = Object.keys(def.nodes).filter((n) => !["project", "analyze", "check", "finish"].includes(n));
  expect(added).toHaveLength(1);
  const pick = def.nodes[added[0]];
  expect(pick).toMatchObject({ kind: "task", handler: "profile.row@1", in: { source: "source" } });
  expect(def.data[pick.in.pick]).toEqual({ type: "RowPick", literal: { field: "counters", key: "id", id: "c042" } });
  expect(def.data[pick.out.row]).toEqual({ type: "Counter" });
  expect(def.nodes.check.in.counter).toBe(pick.out.row);
  expect(def.data.source).toEqual({ type: "KernelProfile", input: "profile" });
  await expect(op(wf, added[0])).toBeVisible();
  const rid = await launch(wf, { profile: "v1", goalUs: "v1" }, 2);
  expect(await outputs(call, store, rid)).toMatchObject({ analysis: { gapUs: 6, usedIds: ["bandwidth"] } });
  // the type and access are checked first: a port already bound is refused, nothing is written
  await selectData(wf, "source");
  await panel.locator('[data-testid="ncv-row"][data-row="c042"]').waitFor({ state: "detached" }).catch(() => undefined);
  const r = await call("POST", `/studio/stores/${store}/projects/${project}/data/expose`, { revision: def.revision ?? (await P.ok("GET", `/definitions/${await wf.getAttribute("data-definition")}`)).revision, source: "source", field: "trace", row: "x", consumer: "check.goalUs", dryRun: true });
  expect([r.status, r.body.code ?? r.body.error?.code]).toEqual([403, "restricted_transfer"]);
  expect(errs).toEqual([]);
});
