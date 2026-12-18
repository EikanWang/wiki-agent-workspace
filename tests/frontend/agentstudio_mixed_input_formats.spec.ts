/** Mixed inputs of other plain-text formats (MixedInputs.tsx, backend studio/mixed_inputs.py), in the Designer's
 * discussion: files browsers type as something else (.ts as video/mp2t, .svg as image/svg+xml, a known text extension as application/octet-stream) or as an application/*
 * text type (YAML, shell scripts) are taken as documents, repeated and mixed with pictures in any order, and the
 * server accepts them; what the server would refuse in a document (control characters, XML entity declarations or a
 * non-UTF-8 encoding, JSON nested too deep) is refused when it is added, with the reason. Each test makes its own
 * workspace; the CLIs are the fakes. */
import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import { login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });

const LOADED = 30000;
const block = (x: unknown) => "```json\n" + JSON.stringify(x) + "\n```";
type Item = { name: string; mediaType: string; text?: string; data_url?: string };

async function discussion(page: Page, prefix: string, title: string) {
  const store = `${prefix}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const name = `${title} fakereplies.${store}.`;
  const { errs, call } = await login(page);
  const made = await call("POST", `/studio/stores/${store}/init`, { create: true });
  expect(made.status).toBe(200);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: LOADED });
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  await page.getByTestId("activity-agentstudio").click();
  await expect(panel).toBeVisible({ timeout: LOADED });
  const pick = panel.getByTestId("as-store");
  await expect(pick.locator(`option[value="${store}"]`)).toHaveCount(1, { timeout: LOADED });
  await pick.selectOption(store);
  await expect(view).toHaveAttribute("data-store", store, { timeout: LOADED });
  await expect(panel.getByTestId("as-project-new")).toBeEnabled({ timeout: LOADED });
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill(name);
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText(name, { timeout: LOADED });
  await wf.getByTestId("as-d-discuss").click();
  const dc = wf.getByTestId("as-dc");
  await expect(dc).toHaveAttribute("data-state", "ready", { timeout: LOADED });
  const reply = async (...answers: unknown[]) => {
    const r = await page.request.post(`/e2e/agent-replies?key=${store}`, { data: answers });
    expect(r.ok()).toBe(true);
  };
  return { errs, dc, reply };
}

async function picture(page: Page, type: string): Promise<Buffer> {
  const url = await page.evaluate((t) => {
    const c = document.createElement("canvas");
    c.width = 2; c.height = 2;
    const g = c.getContext("2d")!;
    g.fillStyle = "#3c3"; g.fillRect(0, 0, 2, 2);
    return c.toDataURL(t);
  }, type);
  return Buffer.from(url.split(",")[1], "base64");
}
type F = { name: string; mimeType: string; buffer: Buffer };
const file = (name: string, mimeType: string, buffer: Buffer | string): F => ({ name, mimeType, buffer: typeof buffer === "string" ? Buffer.from(buffer, "utf-8") : buffer });
const choose = (dc: Locator, ...files: F[]) => dc.getByTestId("mixed-choose-input").setInputFiles(files);
const isMessagePost = (r: Request) => r.method() === "POST" && /\/discussions\/threads\/[^/]+\/messages$/.test(new URL(r.url()).pathname);
const kinds = (dc: Locator) => dc.getByTestId("mixed-item").evaluateAll((els) => els.map((e) => [e.getAttribute("data-name"), e.getAttribute("data-media-type"), e.getAttribute("data-kind")]));

test("text files of other formats are documents, repeated and mixed with pictures, and the server takes them", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "mixformats1", "Formats");
  const png = await picture(page, "image/png"), webp = await picture(page, "image/webp");
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"><rect width="2" height="2"/></svg>';
  await choose(dc, file("main.ts", "video/mp2t", "export const x: number = 1;\n"), file("a.png", "image/png", png),
    file("icon.svg", "image/svg+xml", svg), file("cfg.yaml", "application/x-yaml", "a: 1\n"), file("a.png", "image/png", png),
    file("run.sh", "application/x-sh", "#!/bin/sh\necho hi\n"), file("app.toml", "application/octet-stream", "[app]\nname = 'x'\n"),
    file("main.ts", "video/mp2t", "export const x: number = 1;\n"), file("b.webp", "image/webp", webp));
  await expect(dc.getByTestId("mixed-errors")).toHaveCount(0);
  const want = [
    ["main.ts", "text/x-typescript", "text"], ["a.png", "image/png", "image"], ["icon.svg", "application/xml", "text"],
    ["cfg.yaml", "application/x-yaml", "text"], ["a.png", "image/png", "image"], ["run.sh", "application/x-sh", "text"],
    ["app.toml", "text/x-toml", "text"], ["main.ts", "text/x-typescript", "text"], ["b.webp", "image/webp", "image"]];
  await expect.poll(() => kinds(dc)).toEqual(want);
  // written inline as YAML: its name follows the format
  await dc.getByTestId("mixed-write").click();
  const entry = dc.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-format").selectOption({ label: "YAML" });
  await expect(entry.getByTestId("mixed-entry-name")).toHaveValue(/\.yaml$/);
  await entry.getByTestId("mixed-entry-text").fill("k: v\n");
  await entry.getByTestId("mixed-entry-save").click();
  await expect(entry).toHaveCount(0);

  await reply(block({ reply: "Formats read.", questions: [] }));
  const [sent] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  const items = (sent.postDataJSON() as { items: Item[] }).items;
  expect(items.map((i) => [i.name, i.mediaType])).toEqual([...want.map(([n, t]) => [n, t]), [expect.stringMatching(/\.yaml$/), "text/yaml"]]);
  expect(items[2].text).toBe(svg);
  const last = dc.locator('[data-testid="as-dc-msg"][data-role="agent"]').last();
  await expect(last.getByTestId("message-agent")).toContainText("Formats read.", { timeout: 30000 });
  const mine = dc.locator('[data-testid="as-dc-msg"][data-role="author"]').last();
  await expect(mine.getByTestId("as-dc-items")).toHaveAttribute("data-count", "10");
  expect(errs).toEqual([]);
});

test("documents the server would refuse are refused when they are added, with the reason", async ({ page }) => {
  const { errs, dc } = await discussion(page, "mixformats2", "Refused formats");
  const refused = dc.getByTestId("mixed-errors");
  await choose(dc, file("nul.txt", "text/plain", "a\u0000b"),
    file("bomb.xml", "application/xml", '<!DOCTYPE l [<!ENTITY a "aaaa">]><l>&a;</l>'),
    file("latin.xml", "application/xml", "<?xml version='1.0' encoding='ISO-8859-1'?><r/>"),
    file("deep.json", "application/json", "[".repeat(201) + "]".repeat(201)),
    file("tool.exe", "application/octet-stream", "MZ"),
    file("ok.xml", "application/xml", '<!DOCTYPE r [<!ELEMENT r ANY>]><r>&lt;!ENTITY in text&gt;</r>'),
    file("ok.json", "application/json", "[".repeat(200) + "]".repeat(200)));
  await expect(refused).toContainText("nul.txt contains control characters.");
  await expect(refused).toContainText("bomb.xml declares XML entities, which are not accepted.");
  await expect(refused).toContainText("latin.xml declares the encoding iso-8859-1: an XML input is UTF-8.");
  await expect(refused).toContainText("deep.json is not valid JSON (it nests deeper than 200 levels).");
  await expect(refused).toContainText("tool.exe (application/octet-stream) is not");
  await expect.poll(() => kinds(dc)).toEqual([["ok.xml", "application/xml", "text"], ["ok.json", "application/json", "text"]]);
  // written inline too
  await dc.getByTestId("mixed-write").click();
  const entry = dc.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-format").selectOption({ label: "XML" });
  await entry.getByTestId("mixed-entry-text").fill('<!DOCTYPE l [<!ENTITY x SYSTEM "file:///etc/passwd">]><l>&x;</l>');
  await entry.getByTestId("mixed-entry-save").click();
  await expect(entry.getByTestId("mixed-entry-error")).toContainText("declares XML entities");
  await entry.getByTestId("mixed-entry-cancel").click();
  expect(errs).toEqual([]);
});

test("XML entity declarations are found as the parser reads the DTD, not in comments or CDATA", async ({ page }) => {
  const { errs, dc } = await discussion(page, "mixformats3", "XML entities");
  const refused = dc.getByTestId("mixed-errors");
  await choose(dc,
    file("cdata.xml", "application/xml", '<r><![CDATA[<!DOCTYPE x [<!ENTITY a "b">]>]]></r>'),
    file("comment.xml", "application/xml", '<!-- <!DOCTYPE x [<!ENTITY a "b">]> --><r/>'),
    file("subset-comment.xml", "application/xml", '<!DOCTYPE r [<!-- <!ENTITY a "b"> --><!ELEMENT r ANY>]><r/>'),
    file("after-comment.xml", "application/xml", '<!DOCTYPE r [<!-- ]> --><!ENTITY a "x">]><r>&a;</r>'),
    file("after-literal.xml", "application/xml", `<!DOCTYPE r [<!ATTLIST r a CDATA "]>"><!ENTITY b 'y'>]><r/>`));
  await expect(refused.locator("li")).toHaveText([
    "after-comment.xml declares XML entities, which are not accepted.",
    "after-literal.xml declares XML entities, which are not accepted."]);
  await expect.poll(() => kinds(dc)).toEqual([["cdata.xml", "application/xml", "text"], ["comment.xml", "application/xml", "text"],
    ["subset-comment.xml", "application/xml", "text"]]);
  expect(errs).toEqual([]);
});
