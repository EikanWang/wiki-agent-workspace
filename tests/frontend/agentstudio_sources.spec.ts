// Agent Studio Sources: a Source names a folder on this server with include / exclude patterns and a scope; a source
// Tool pins a pinned-scope Source and its isolated test reads a file of that folder live.
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { blankProject, catalog, create, freeze, latest, login } from "./agentstudio_helpers";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

test("Agent Studio sources: a Source points at a local folder, a source Tool pins it and its test reads a file live", async ({ page }) => {
  const dir = mkdtempSync(join(tmpdir(), "as-source-"));
  mkdirSync(join(dir, "guide"));
  writeFileSync(join(dir, "guide", "setup.md"), "# Setup\nRun the installer.\n");
  writeFileSync(join(dir, "build.log"), "noise\n");
  const { call, errs } = await login(page);
  const store = `es-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);

  let ed = await create(view, "source", "Docs");
  const form = ed.getByTestId("as-source-form");
  await expect(form.getByTestId("as-source-include")).toHaveValue("**");
  await expect(form.getByTestId("as-source-exclude")).toHaveValue(".git/**");
  await form.getByTestId("as-source-location").fill("docs");
  await expect(ed.locator('[data-testid="as-field-error"][data-path="location"]')).toHaveAttribute("data-code", "invalid_location");
  await form.getByTestId("as-source-location").fill(dir);
  await expect(ed.locator('[data-testid="as-field-error"][data-path="location"]')).toHaveCount(0);
  await form.getByTestId("as-source-exclude").fill(".git/**\n*.log");
  await form.getByTestId("as-source-scope").selectOption("pinned");
  await form.getByTestId("as-source-description").fill("The setup guide");
  await freeze(ed);
  let items = await catalog(call, store, project);
  const src = latest(items, "Docs");
  expect((await call("GET", `/studio/stores/${store}/revisions/${src}`)).body.body).toEqual(
    { location: dir, include: ["**"], exclude: [".git/**", "*.log"], scope: "pinned", description: "The setup guide" });

  // a Tool on the read operation offers the project's Sources; its test sees the pinned one
  ed = await create(view, "tool", "Read docs");
  await ed.getByTestId("as-tool-capability").selectOption("source.read@1");
  const pins = ed.getByTestId("as-tool-sources");
  await expect(pins).toBeVisible();
  await ed.getByTestId("as-tool-port-name").fill("path");
  await ed.getByTestId("as-tool-port-new-type").selectOption("Text");
  await ed.getByTestId("as-tool-port-add").click();
  const arg = ed.locator('[data-testid="as-tool-arg"][data-port="path"]');
  await arg.fill("Docs/guide/setup.md");
  await ed.getByTestId("as-tool-execute").click();
  await expect(ed.getByTestId("as-tool-run")).toHaveAttribute("data-status", "failed");
  await expect(ed.getByTestId("as-tool-run-status")).toContainText("not a source this tool sees");
  await pins.locator('[data-testid="as-source-pin"][data-label="Docs · r1"]').check();
  await ed.getByTestId("as-tool-execute").click();
  await expect(ed.getByTestId("as-tool-run")).toHaveAttribute("data-status", "ok");
  await expect(ed.getByTestId("as-tool-run-result")).toContainText("Run the installer.");
  await freeze(ed);
  items = await catalog(call, store, project);
  expect((await call("GET", `/studio/stores/${store}/revisions/${latest(items, "Read docs")}`)).body.body).toMatchObject(
    { capability: "source.read@1", scope: "read", inputs: { path: "Text" }, args: { path: "Docs/guide/setup.md" }, sources: [src] });

  // the folder is read live: an excluded file is refused, a changed file shows its new text
  writeFileSync(join(dir, "guide", "setup.md"), "# Setup\nRun the new installer.\n");
  await ed.getByTestId("as-tool-execute").click();
  await expect(ed.getByTestId("as-tool-run-result")).toContainText("Run the new installer.");
  await arg.fill("Docs/build.log");
  await ed.getByTestId("as-tool-execute").click();
  await expect(ed.getByTestId("as-tool-run")).toHaveAttribute("data-status", "failed");
  expect(errs).toEqual([]);
});
