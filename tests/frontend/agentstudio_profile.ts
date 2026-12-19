/** The V13 profile sample for the Agent Studio specs (agentstudio_data, agentstudio_catalog): its types, the Analyst and
 * its workflows made from a blank project through the store's API (as a script would; the authoring of each kind is
 * tested in agentstudio_editors and agentstudio_designer), and the reopen / launch / outputs steps of the Designer. */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, type Locator, type Page } from "@playwright/test";
import { type Call, components } from "./agentstudio_helpers";

const FIX = resolve(__dirname, "../../requirements/20261215/Agent_Studio_V15_4/reference/baseline/V13/fixtures/profile");
export const fixture = (name: string) => JSON.parse(readFileSync(`${FIX}/${name}`, "utf8"));
const F = (id: string, type: unknown, required = true, visibility = "public") => ({ id, type, required, nullable: false, visibility });
const S = (base: string, unit?: string) => ({ kind: "scalar", base, ...(unit ? { unit } : {}) });
export const MAP_A = { include: ["latencyUs", "counters"], requiredIds: ["bandwidth"], itemFields: ["id", "value", "unit"] };
const ANALYST = "---\nname: analyst\ndescription: Compare the measured latency with the goal.\n---\n# Analyst\n\nReturn the latency minus the goal and the ids of the rows received, in order.\n";

export function graph(agent: string, extra: (g: any) => void = () => undefined) {
  const g: any = {
    schemaVersion: 4, registry: "studio@1", entry: "project", returns: ["completed"],
    data: { source: { type: "KernelProfile", input: "profile" }, goal: { type: "LatencyUs", input: "goalUs" }, map: { type: "ProjectionMap", literal: MAP_A },
      visible: { type: "AnalystView" }, comment: { type: "Analysis" }, result: { type: "Analysis" } },
    nodes: {
      project: { kind: "task", handler: "profile.project@1", in: { source: "source", map: "map" }, out: { view: "visible" }, next: { done: { node: "analyze" } } },
      analyze: { kind: "agent", handler: `agent.${agent}`, in: { profile: "visible", goalUs: "goal" }, out: { analysis: "comment" }, next: { done: { node: "finish" } } },
      finish: { kind: "end", handler: "core.project@1", in: { analysis: "comment" }, out: { analysis: "result" } },
    },
  };
  extra(g);
  return g;
}

/** The profile project, from a blank project: the pack, five types, the Analyst and the workflow(s). */
export async function profile(call: Call, store: string, project: string, flows: Record<string, (agent: string) => unknown>) {
  if (!existsSync(FIX)) throw new Error(`Missing V13 profile sample: ${FIX}`);
  const ok = async (method: string, url: string, body?: unknown) => {
    const r = await call(method, `/studio/stores/${store}${url}`, body);
    expect(r.status, `${method} ${url}: ${JSON.stringify(r.body)}`).toBeLessThan(300);
    return r.body;
  };
  let n = 0;
  const component = async (kind: string, name: string, body: unknown) => {
    const d = await ok("POST", "/drafts", { project, kind, name, body, layout: {}, requestId: `c-${++n}-${Date.now()}` });
    const r = await ok("POST", `/drafts/${d.draft}/freeze`, { generation: d.generation, requestId: `f-${n}-${Date.now()}` });
    if (kind === "workflow") await ok("DELETE", `/drafts/${d.draft}`);  // as the canvas's Publish: the revision is the content
    return r;
  };
  await ok("POST", "/packs", { packs: ["profile"] });
  await component("type", "Counter", { type: { kind: "record", fields: [F("id", S("string")), F("value", S("finiteNumber")), F("unit", { kind: "enum", values: ["GB/s", "%"] })] } });
  await component("type", "LatencyUs", { type: S("positiveInteger", "µs") });
  await component("type", "KernelProfile", { type: { kind: "record", fields: [
    F("latencyUs", S("positiveInteger", "µs")), F("counters", { kind: "collection", item: { ref: "Counter" }, key: "id" }),
    F("extra", { kind: "map", value: S("string") }, false), F("analysis", { kind: "document", mediaType: "text/markdown" }, false),
    F("trace", { kind: "artifact" }, false, "reviewer")] } });
  await component("type", "AnalystView", { type: { kind: "record", fields: [F("latencyUs", S("positiveInteger", "µs")), F("counters", { kind: "collection", item: { ref: "Counter" }, key: "id" })] } });
  await component("type", "Analysis", { type: { kind: "record", fields: [F("gapUs", S("integer", "µs")), F("usedIds", { kind: "list", item: S("string") })] } });
  const sk = await component("skill", "Analyst skill", { root: "analyst", files: { "SKILL.md": { text: ANALYST } } });
  const mo = await component("model", "Analyst model", { provider: "provider.profile-scripted@1", settings: {} });
  const agent = await component("agent", "Analyst", { interface: { inputs: { profile: "AnalystView", goalUs: "LatencyUs" }, outputs: { analysis: "Analysis" }, outcomes: { done: ["analysis"] } },
    instructions: "Compare.", model: mo.revision, skill: sk.revision, tools: [], policy: null });
  const trace = await ok("POST", `/projects/${project}/data/attachments`, { mediaType: "text/plain", text: "test-trace-7" });
  const made: Record<string, { revision: string; definition: string }> = {};
  for (const [name, g] of Object.entries(flows)) made[name] = await component("workflow", name, g(agent.revision));
  const value = (name: string) => ({ ...fixture(name).profile, trace: { ref: trace.ref, version: 1 } });
  const freeze = async (port: string, type: string, v: unknown, base?: string) =>
    (await ok("POST", "/inputs", { project, port, type, value: v, ...(base ? { baseVersion: base } : {}), requestId: `i-${++n}-${Date.now()}` })).inputVersion as string;
  return { ok, component, agent, skill: sk, model: mo, trace, made, value, freeze };
}

export async function reopen(page: Page, view: Locator, store: string, name: string) {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText(name);
  return wf;
}
export const outputs = async (call: Call, store: string, rid: string) => {
  let r: any;
  await expect.poll(async () => (r = (await call("GET", `/studio/stores/${store}/runs/${rid}`)).body).status, { timeout: 20000 }).toMatch(/completed|failed/);
  return r.outputs?.outputs ?? r.outputs;
};
/** Launch the shown revision from the dock on frozen value versions (port → version label "vN"). */
export async function launch(wf: Locator, versions: Record<string, string>, revision?: number): Promise<string> {
  if (await wf.getByTestId("as-r-design").isVisible()) await wf.getByTestId("as-r-design").click();  // a run shown: back to the design
  const before = (await wf.getByTestId("as-run").count()) ? await wf.getByTestId("as-run").getAttribute("data-run") : null;
  await wf.getByTestId("as-d-run").click();
  if (revision) await wf.getByTestId("as-run-revision").selectOption(String(revision));
  for (const [port, label] of Object.entries(versions)) await wf.locator(`[data-testid="as-run-version"][data-port="${port}"]`).selectOption({ label });
  await wf.getByTestId("as-launch-go").click();
  await expect(wf.getByTestId("as-launch-dialog")).toHaveCount(0);
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
  const run = wf.getByTestId("as-run");
  if (before) await expect(run).not.toHaveAttribute("data-run", before, { timeout: 20000 });
  await expect(run).toHaveAttribute("data-status", /completed|failed/, { timeout: 20000 });
  const rid = (await run.getAttribute("data-run"))!;
  if (await wf.getByTestId("as-r-design").isVisible()) await wf.getByTestId("as-r-design").click();
  return rid;
}
export const revisionsOf = async (call: Call, store: string, project: string) =>
  ((await call("GET", `/studio/stores/${store}/projects/${project}/catalog`)).body.definitions as { revisions: unknown[] }[]).reduce((a, d) => a + d.revisions.length, 0);
