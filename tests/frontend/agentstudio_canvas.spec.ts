import { expect, test } from "@playwright/test";
import { blankProject, create, login, op, place } from "./agentstudio_helpers";

test("A component stays under the pointer beyond the graph edges during a drag", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await page.setViewportSize({ width: 1920, height: 1200 });
  await login(page);
  const { view } = await blankProject(page, `drag-${Date.now().toString(36)}`, "Orders");
  const wf = await create(view, "workflow", "Order total");
  await place(page, wf, "core.value-end@1", "End");
  const node = op(wf, "End");
  const graph = (await wf.getByTestId("dat-graph").boundingBox())!;
  const box = (await node.boundingBox())!;
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (const point of [{ x: graph.x + graph.width + 30, y }, { x, y: graph.y + graph.height + 30 }]) {
    await page.mouse.move(point.x, point.y, { steps: 5 });
    // Bounding boxes include clipped SVG content. Hit-test the painted node before releasing.
    await expect.poll(() => node.evaluate((el, p) => el.contains(document.elementFromPoint(p.x, p.y)), point)).toBe(true);
  }
  await page.mouse.up();
  await expect(node).toBeInViewport();
});
