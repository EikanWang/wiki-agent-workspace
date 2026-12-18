/** The agent picker of discussions and chats: the action chosen in a composer goes with that one message, then the
 * picker shows the preferences again; another document or discussion starts from the preferences too. A new folder
 * chat's first message and its side questions have the picker as well. */
import { Page } from "@playwright/test";
import { expect, OwnDoc, OwnDocs, test } from "./own_docs";

const TOKEN = "test-access-token-0123456789abcdef";

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function chooseCodex(scope: ReturnType<Page["getByTestId"]>, page: Page) {
  await scope.getByTestId("agent-picker-button").click();
  await page.getByTestId("agent-picker-edit-provider").selectOption("codex");
  await page.keyboard.press("Escape");
  await expect(scope.getByTestId("agent-picker-button")).toHaveClass(/overridden/);
}

test.beforeEach(async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await login(page);
});

/** Opens a document of this test (no discussion is restored in it): its ask box is shown. */
async function openOwn(page: Page, ownDocs: OwnDocs, doc: OwnDoc) {
  await ownDocs.open(doc);
  await expect(page.getByTestId("thread-back")).toHaveCount(0);
  await expect(page.getByTestId("ask-document")).toBeVisible();
}

test("whole-document question: the agent chosen is sent once and not kept for another document", async ({ page, ownDocs }) => {
  const sent: any[] = [];
  page.on("request", (q) => { if (/\/documents\/[^/]+\/threads$/.test(q.url()) && q.method() === "POST") sent.push(q.postDataJSON()); });
  const first = await ownDocs.create("Guide");
  const other = await ownDocs.create("Other");
  await openOwn(page, ownDocs, first);
  if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
  const ask = page.getByTestId("ask-document");
  await expect(ask.getByTestId("agent-picker")).toHaveAttribute("data-feature", "discussion");
  await chooseCodex(ask, page);

  // another document: the choice was for the first one's question
  await openOwn(page, ownDocs, other);
  await expect(page.getByTestId("ask-document").getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);

  await openOwn(page, ownDocs, first);
  await expect(page.getByTestId("ask-document").getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
  await chooseCodex(page.getByTestId("ask-document"), page);
  await page.getByTestId("ask-document-input").fill(`Which agent answers? (${first.name})`);
  await page.getByTestId("ask-document-send").click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].agent_config?.provider).toBe("codex");
  await expect(page.locator('[data-testid="message-agent"]').last()).toBeVisible({ timeout: 20000 });
  await page.getByTestId("thread-back").click();
  await expect(page.getByTestId("ask-document").getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
});

test("a new folder chat's first message sends the agent chosen in its picker", async ({ page }) => {
  const sent: any[] = [];
  page.on("request", (q) => { if (/\/documents\/[^/]+\/threads$/.test(q.url()) && q.method() === "POST") sent.push(q.postDataJSON()); });
  await page.getByTestId("view-chats").click();
  if (await page.getByTestId("chats-new").isVisible()) await page.getByTestId("chats-new").click();
  const first = page.getByTestId("chat-new-page");
  await expect(first.getByTestId("agent-picker")).toHaveAttribute("data-feature", "chat");
  await chooseCodex(first, page);
  await page.getByTestId("chat-first").fill("Hello with codex");
  await page.getByTestId("chat-first-send").click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].agent_config?.provider).toBe("codex");
  await expect(page.getByTestId("chats-page").locator('[data-testid="message-agent"]').last()).toBeVisible({ timeout: 20000 });
  // the chat's own composer starts from the preferences
  await expect(page.getByTestId("chats-page").locator(".chat-composer").last().getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
});
