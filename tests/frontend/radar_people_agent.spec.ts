/** AI Radar · People: a private discussion is answered by a single agent, so its agent picker offers no agent system
 * (team) or Studio workflow, while a Wiki chat's picker does. The owner signs in with the e2e host's local GitHub;
 * the person is made for this test and deleted after it. */
import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";

// Keep layout writes local to this page: the radar's tab and the open person are not left for other tests.
test.beforeEach(async ({ page }) => {
  const state = {};
  await page.route("**/api/v1/ui-state**", route => {
    if (route.request().method() === "PUT") Object.assign(state, route.request().postDataJSON().state);
    return route.fulfill({ json: { state } });
  });
});

test("AI Radar · People: the agent of a private discussion is one agent, never a team or a workflow", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("account-menu")).toBeVisible({ timeout: 15000 });
  const { csrf_token } = await (await page.request.get("/api/v1/bootstrap")).json();
  const headers = { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin };
  const name = `Single Agent ${randomUUID().slice(0, 8)}`;
  const made = await page.request.post("/api/v1/radar/people", { headers, data: { name, profiles: [{ kind: "github", handle: "ada" }] } });
  expect(made.ok(), await made.text()).toBeTruthy();
  const { id } = await made.json();
  try {
    // a Wiki chat's picker: an agent system can be chosen
    await page.getByTestId("view-chats").click();
    if (await page.getByTestId("chats-new").isVisible()) await page.getByTestId("chats-new").click();
    const chat = page.getByTestId("chat-new-page").getByTestId("agent-picker");
    await expect(chat).toHaveAttribute("data-feature", "chat");
    await chat.getByTestId("agent-picker-button").click();
    const pop = page.getByTestId("agent-picker-popover");
    await expect(pop.getByTestId("agent-picker-edit-system_id")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(pop).toHaveCount(0);
    // the person's summary: the same Wiki chat preferences, without the agent system
    await page.getByTestId("activity-radar").click();
    await page.getByTestId("radar-nav-people").click();
    await page.locator(`[data-testid="radar-person"][data-id="${id}"]`).click();
    const picker = page.getByTestId("radar-person-view").filter({ hasText: name }).getByTestId("agent-picker").first();
    await expect(picker).toHaveAttribute("data-single", "1");
    await expect(picker.getByTestId("agent-picker-button")).toBeEnabled();
    await picker.getByTestId("agent-picker-button").click();
    await expect(pop.getByTestId("agent-picker-edit-provider")).toBeVisible();
    await expect(pop.getByTestId("agent-picker-edit-system_id")).toHaveCount(0);
    await page.keyboard.press("Escape");
  } finally {
    const gone = await page.request.delete(`/api/v1/radar/people/${id}`, { headers });
    expect(gone.ok(), await gone.text()).toBeTruthy();
  }
});
