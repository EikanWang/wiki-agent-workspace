/** Documents of one test alone. Other tests on the same e2e server discuss the shared guide and README, and opening
 * a document restores the discussion that was last open in it: a test that needs the ask box of a document with no
 * discussion makes its own with `ownDocs.create()` and opens it with `ownDocs.open()`.
 *
 * Teardown: their tabs close (a shown document saves its reading position on pagehide), the page's requests about
 * them end and the page leaves the app, every agent job of
 * the documents ends (a running one keeps the history: DOCUMENT_BUSY), then DELETE /documents/{id}/history removes
 * their discussions, jobs and reading state, and the files are removed in any case. (A document's row stays, like that
 * of any deleted file, with nothing in it: only GET /documents lists it, under the test's own path; Recent and Chats
 * leave it out.) */
import { expect, test as base, Request } from "@playwright/test";
import { randomUUID } from "crypto";
import * as fs from "fs";
import * as path from "path";

const ACTIVE_JOB = ["queued", "running", "waiting_provider_permission"];

export interface OwnDoc {
  /** unique in the workspace, e.g. `own-1a2b3c4d` */
  name: string;
  /** workspace-relative path (under docs/) */
  rel: string;
  /** the document's single heading */
  heading: string;
  /** set by its first open */
  id: string | null;
}

export interface OwnDocs {
  /** Writes a new markdown file `docs/<name>.md` whose heading is `<title> <name>` and shows it in the file tree. */
  create(title?: string): Promise<OwnDoc>;
  /** Opens it from the file tree; resolves once its heading is shown and its discussions are loaded. */
  open(doc: OwnDoc): Promise<void>;
}

export const test = base.extend<{ ownDocs: OwnDocs }>({
  ownDocs: async ({ page, baseURL }, use) => {
    const origin = new URL(baseURL!).origin; // (the spec's server: its port names the workspace file it left)
    const port = new URL(origin).port || "80";
    const ws = fs.readFileSync(`/tmp/waw-e2e-workspace-${port}`, "utf-8").trim();
    const docs: OwnDoc[] = [];
    const ids = () => docs.map((d) => d.id).filter((x): x is string => !!x);
    const about = (url: string) => ids().find((id) => url.includes(`/documents/${id}/`));
    // the page's own requests about the documents (e.g. the reading position saved when it is hidden)
    const pending = new Set<Request>();
    const loaded: string[] = []; // ids whose discussions list answered, in order
    const track = (r: Request) => { if (about(r.url())) pending.add(r); };
    const settle = (r: Request) => { pending.delete(r); };
    const ctx = page.context();
    ctx.on("request", track);
    ctx.on("requestfinished", settle);
    ctx.on("requestfailed", settle);
    const onResponse = (r: import("@playwright/test").Response) => {
      const m = /\/api\/v1\/documents\/([^/]+)\/threads$/.exec(new URL(r.url()).pathname);
      if (m && r.request().method() === "GET" && r.ok()) loaded.push(m[1]);
    };
    page.on("response", onResponse);
    // (page.request: works once the page has left the app, and is not routed by the test)
    const api = async (method: string, p: string) => {
      const csrf = (await (await page.request.get("/api/v1/bootstrap")).json()).csrf_token;
      const r = await page.request.fetch(`/api/v1${p}`, { method, headers: { "X-CSRF-Token": csrf, Origin: origin } });
      return { status: r.status(), body: await r.json().catch(() => null) };
    };

    const own: OwnDocs = {
      async create(title = "Guide") {
        const name = `own-${randomUUID().slice(0, 8)}`;
        const doc: OwnDoc = { name, rel: `docs/${name}.md`, heading: `${title} ${name}`, id: null };
        docs.push(doc);
        fs.writeFileSync(path.join(ws, doc.rel), `# ${doc.heading}\n\nAgent preferences are asked about here.\n`);
        await page.getByTestId("tree-refresh").click();
        if (!(await page.getByTestId("tree-file-docs/guide.md").isVisible())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
        await expect(page.getByTestId(`tree-file-${doc.rel}`)).toBeVisible();
        return doc;
      },
      async open(doc) {
        const opened = page.waitForResponse((r) => r.request().method() === "GET" && new URL(r.url()).pathname.endsWith("/documents/open") && new URL(r.url()).searchParams.get("path") === doc.rel);
        const before = loaded.length;
        await page.getByTestId(`tree-file-${doc.rel}`).click();
        const res = await opened;
        expect(res.ok()).toBe(true);
        const id = (await res.json()).document_id as string;
        expect(id).toBeTruthy();
        if (doc.id) expect(id).toBe(doc.id);
        doc.id = id;
        await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText(doc.heading);
        await expect.poll(() => loaded.slice(before).includes(id)).toBe(true);
        await expect(page.getByTestId("discussion-panel")).toBeVisible();
      },
    };

    const errors: unknown[] = [];
    try {
      await use(own);
      if (ids().length) {
        // a shown document saves its reading position when the page is hidden (pagehide): close their tabs first
        // (unmounting saves nothing), let the page's requests about them end, and only then leave the app
        try {
          for (const d of docs) {
            const tab = page.locator(`[data-testid="doc-tab"][data-path="${d.rel}"]`);
            if (await tab.count()) await tab.getByTestId("doc-tab-close").click();
            await expect(tab).toHaveCount(0);
          }
          await expect.poll(() => [...pending].map((r) => `${r.method()} ${r.url()}`)).toEqual([]);
        } catch (e) {
          errors.push(e); // the histories are deleted all the same
        }
        try {
          await page.goto("about:blank");
        } catch (e) {
          errors.push(e);
        }
      }
      for (const id of ids()) {
        try {
          await expect.poll(async () => {
            const threads = (await api("GET", `/documents/${id}/threads`)).body.threads as { messages: { job_id: string | null; renderings?: { job_id: string | null }[] }[] }[];
            const jobs = threads.flatMap((t) => t.messages.flatMap((m) => [m.job_id, ...(m.renderings ?? []).map((x) => x.job_id)])).filter((j): j is string => !!j);
            const states = await Promise.all(jobs.map(async (j) => (await api("GET", `/jobs/${j}`)).body.status as string));
            return states.filter((st) => ACTIVE_JOB.includes(st));
          }, { timeout: 30000 }).toEqual([]);
          const del = await api("DELETE", `/documents/${id}/history`);
          expect(del.status, JSON.stringify(del.body)).toBe(200);
          expect((await api("GET", `/documents/${id}/threads`)).body.threads).toEqual([]);
          const recent = (await api("GET", "/recent?include_hidden=true&all=true&limit=500")).body.items as { document_id: string }[];
          expect(recent.map((x) => x.document_id)).not.toContain(id);
        } catch (e) {
          errors.push(e); // the other documents are cleaned up all the same
        }
      }
    } finally {
      ctx.off("request", track);
      ctx.off("requestfinished", settle);
      ctx.off("requestfailed", settle);
      page.off("response", onResponse);
      for (const d of docs) fs.rmSync(path.join(ws, d.rel), { force: true });
    }
    if (errors.length) throw errors[0];
  },
});

export { expect };
