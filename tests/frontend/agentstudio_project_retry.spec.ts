import { expect, test } from "@playwright/test";
import { catalog, login, newStore } from "./agentstudio_helpers";

test("New project blocks repeated submission and retries a lost response without duplicating the root", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `retry-${Date.now().toString(36)}`;
  const { panel, view } = await newStore(page, store);
  const ids: string[] = [];
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**/studio/stores/${store}/projects*`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    ids.push(route.request().postDataJSON().requestId);
    if (ids.length > 1) return route.continue();
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    await pending;
    await route.abort();
  });
  const name = panel.getByTestId("as-new-project"), go = panel.getByTestId("as-new-project-go");
  await panel.getByTestId("as-project-new").click();
  await name.fill("Once");
  await name.press("Enter");
  await expect(go).toBeDisabled();
  await expect(name).toBeDisabled();
  release();
  await expect(panel.getByTestId("as-msg")).toHaveAttribute("data-error", "true");
  await expect(name).toHaveValue("Once");
  await go.click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Once");
  expect(ids).toEqual([expect.any(String), ids[0]]);
  const projects = (await call("GET", `/studio/stores/${store}/projects`)).body.projects;
  expect(projects).toHaveLength(1);
  expect(await catalog(call, store, projects[0].project)).toMatchObject([{ name: "Once", kind: "workflow" }]);
  expect(errs).toEqual([]);
});
