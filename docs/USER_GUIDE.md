# User guide

Read wikis, ask agents questions and review changes in your browser. Build workflows in [Agent Studio](#agent-studio-design-run-and-debug-typed-agent-workflows).

**First task: read a file and clarify a sentence**

1. [Sign in](#signing-in) and [open a folder](#folders-multi-root) with **＋ → Add folder**.
2. [Open a Markdown file](#reading-documents) from the file tree. Choose a heading in the outline to jump to that section. You can stop here: reading needs neither Git nor an agent.
3. With a configured agent, switch to **Discuss**, select a sentence and [ask](#asking-about-a-passage) “What does this mean?” Press Enter.
4. To try an edit, use a Git folder with no pending changes and an agent that supports previews. Choose [Preview change](#editing-through-the-agent), quote the sentence and ask for a simpler version. Select **Generate preview**. Choose **Apply** only if the meaning is intact.
5. After applying, open [Diff](#diff-review) against **HEAD** (the commit you currently have checked out). Verify that only the intended sentence changed. Your edit is saved but still uncommitted.

**Browse by task**

- **Manage a repository backlog:** [Engineering](#engineering) · [Task Forces](#task-forces)

- **Set up your workspace:** [Sign in](#signing-in) · [Folders](#folders-multi-root) · [Search](#searching) · [Upload](#uploading-from-your-computer) · [Local files](#local-files) · [Layout](#window-layout) · [Keyboard](#keyboard) · [Mobile](#mobile)
- **Read and ask:** [Documents](#reading-documents) · [Ask about a passage](#asking-about-a-passage) · [Discussions](#discussions-panel) · [Chats](#chats-talk-with-a-project-directly) · [Recent sessions](#agent-sessions-recent-conversations) · [Sessions and models](#agent-sessions-and-models) · [Agent preferences](#agent-preferences)
- **Edit and review documents:** [Edit yourself](#editing-a-file-yourself) · [Preview agent edits](#editing-through-the-agent) · [Locks](#locks) · [Diff review](#diff-review) · [Document reviews](#reviews-stash-then-submit) · [Commit and push](#committing-pushing-pull-requests)
- **Track work and review code:** [Recent work](#recent-work) · [After a reload](#after-a-reload-or-closing-the-browser) · [To-do list](#to-do-list) · [GitHub reviews](#reviews-github) · [PR Development](#pr-development) · [Repo Insights](#repo-insights)
- **Run tools and automate tasks:** [Terminal](#terminal) · [Machines](#machines) · [Monitor agents](#agents-monitor) · [Agent Studio](#agent-studio-design-run-and-debug-typed-agent-workflows) · [Teams](#agent-systems-teams-of-agents) · [Shared workflows](#workflows-versioned-durable-agent-workflows) · [AI Radar](#ai-radar)

[Installation](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Backup and restore](OPERATIONS.md#backup) · [Troubleshooting](OPERATIONS.md)

For individual feature pages, open the [HTML guide](guide/index.html) in your browser.

## Signing in

Connect to your server and open your workspace with an access token or a configured sign-in provider.

> **Example: Open your wiki on a second computer.** Visit the address your installer supplied. Enter your access token in the sign-in form and submit it. Your workspace opens. Reload the tab to check that the browser remembers your session.

![Sign-in options and the empty access token field](guide/images/sign-in.png)

**Continue with GitHub** works out of the box when the server's `gh` CLI is logged in (its account is the
server's owner): the first click takes you to GitHub's **Create GitHub App** page (one click, filled in), then to
GitHub's sign-in/authorize page, then into the app. Only the owner's GitHub account can complete that first setup
and sign in. (Signed in with the token, the account menu has the same **Set up “Continue with GitHub”…**.)

Open the app and click **Continue with Google** or **Continue with GitHub** (shown when the server has them set
up, see CONFIGURATION.md `[auth.google]` / `[auth.github]`), or enter the access token. Only the accounts the owner
listed are let in (Google: verified email addresses). A login lasts 30 days; **Sign out** (top right; it shows your
GitHub name or email) ends it. Pushes and pull requests always use the server's own
Git/GitHub credentials, whoever is signed in.

**Every login is the owner.** The app runs as your Linux account on the server, and every login (the access token
and each GitHub or Google account you allow) can do all that account can: open terminals (a shell as that account),
read and change its files in Local files, run the agents, and use the server's Git and GitHub credentials. Allow
only accounts you would give a shell on the server. What the app keeps to one login (pull requests and **Reviews**
to the owner's GitHub sign-in, a Control Center chat to the login that started it, AI Radar's **People** to the
owner) is a filter of what the app shows, not a protection: another login reaches the same data from a terminal.

## Window layout

Arrange the file tree, document outline, reader and discussion panel to fit your screen.

> **Example: Give a wide table more room.** Fold the file tree and the discussions panel using the arrows on their dividers. Read across the table, then reopen the discussions panel to ask a question without leaving the document.

![The file tree, document outline, reader and discussions panel side by side](guide/images/reader.png)

```
┌ top bar: Sidebar · ← → · ▣ workspace ▾ · folder · document session · Lock · Document | Terminal | Chats | Diff · Recent · Aa ┐
├ file tree (all folders) ┬ document / diff / terminal ───────────────────────┬ discussions panel ┤
│ ＋ add folder  ↻ refresh │ tabs: guide.md × │ README.md × │ notes.md ×       │ Individual | Flat  │
│ search: Names|Contents  │                                                    │                    │
│                         │ header: path · format · branch · git status ·      │                    │
│ ▾ wiki-a  (main)  ±     │ Read | Discuss · Ask about selection              │                    │
│   ▸ docs                │ outline (foldable) │ rendered content              │                    │
│ ▾ wiki-b  (dev)   ± ✕   │                                                    │                    │
└─────────────────────────┴────────────────────────────────────────────────────┴────────────────────┘
```

- The **activity bar** at the left edge switches the sidebar: **Wiki** (the file tree of the wiki folders),
  [**Local files**](#local-files), [**Reviews**](#reviews-github) (GitHub, when signed in as the server's owner),
  [**PR Development**](#pr-development), [**Agents**](#agents-monitor), **Terminal**, [**Repo
  Insights**](#repo-insights), [**AI Radar**](#ai-radar), [**Machines**](#machines) and [**Agent
  Studio**](#agent-studio-design-run-and-debug-typed-agent-workflows). Drag an icon to reorder
  them, or right-click one for **Move up**, **Move down** and **Reset to the default order**; the order is kept.
- **Terminal** is the wiki's Terminal view on its own: the server's terminals are listed in the sidebar (**+** opens
  one in your home folder, **+ New terminal in a folder…** one where you choose, **+ New terminal on a machine…** an
  ssh login on a machine; × closes one) and the page shows them as tabs, exactly like the wiki's Terminal (copy,
  keys, full screen, tmux history).
- **Document / Terminal / Chats / Diff** are in the top bar on every page (Agents, Repo Insights, Machines …): a
  click goes back to that view of the wiki.
- Clicking the current icon again (or **«** at the bottom of the activity bar) folds the list next to it — folders,
  projects, pull requests… — and leaves only the activity bar; the current icon again (or **»**) brings it back,
  another icon opens its own list. **Sidebar** (top left) hides both. A folded list or panel leaves a thin strip
  with its name; click it to show it again.
- Drag the edge of the list to resize it. The discussion panel folds with `›` and is resizable too; the outline
  folds with `▾ Outline`. The document always grows into the freed space.
- **← →** (top bar, or `Alt+←` / `Alt+→`) go back to where you were before following a link, and forward again.
- **Aa** — document font (sans/serif/mono), size, optional content-width cap (default: fill), terminal font size,
  and the **Link highlight** (the colour and how many seconds the place a link points at is marked).
- The layout is remembered for your account, on the server: which panels and lists are folded (or unfolded again),
  their sizes and the **Aa** settings come back after a refresh or a server restart, in another browser and under
  another address of the server (e.g. its IP instead of its name). With several tabs open, each one saves only what
  you change in it, so a list folded in one tab is not unfolded again by a change in another. Each sign-in (the access token, each GitHub or
  Google account) has its own layout; the first time, an account takes the layout of the browser you sign in with.

## Folders (multi-root)

Open several projects side by side, search their files and save a set of folders as a workspace.

> **Example: Compare two documentation sets.** Open your product wiki, then use **＋ → Add folder** to add the server folder containing support notes. Expand both roots. You can now open their respective `README.md` files in separate tabs.

![The folder picker lists directories on the server](guide/images/folder.png)

One window can hold several wiki folders side by side, like VS Code's "Add folder to workspace". Each folder is an
independent root: its own documents, discussions, agent sessions, locks, reviews, *Viewed* marks and Git
state. Nothing is shared between folders except your login, terminals and preferences.

- **Add a folder**: `＋` in the file-tree header opens a folder picker that browses the **server's** file system
  (where your wikis and agents live). Pick a folder (Git repositories are marked), optionally give it a display name,
  **Add folder**. It persists across restarts. **＋ New folder** in the picker creates a folder in the one shown
  (with **git init** ticked it becomes a Git repository, with a `.gitignore` for the app's temporary files) — handy
  for starting a new wiki. **Clone from URL** (tab in the same dialog) clones a Git repository —
  `https://github.com/owner/repo.git` or `git@github.com:owner/repo.git` — into the folder shown (name editable;
  *latest commit only* for big repositories), with progress, using the server's Git credentials, then opens it.
- **Switch folder**: click any file in another folder's tree, use the folder selector in the top bar, or open an
  entry from *Recent*. The header, Diff, Commit, Review and the discussion panel always follow the active folder; the
  last document of each folder is remembered.
- **Browsing the server's folders** (Add folder, New workspace, **Browse…** for reference folders and a
  repository's local checkout): quick places (*~ home*, `/`, the folders open in this window and where they
  live), a path box (Enter opens it), clickable breadcrumbs, a filter for long folder lists, *hidden* to show dot
  folders, and a *git* badge on Git checkouts; click a folder to enter it, then choose the one shown.
- **Close a folder**: hover its header row in the tree and click `✕`, then **Close folder** in the confirmation
  (Cancel has the focus, so Enter or a stray click does nothing; Esc cancels). It does not show again — also after a
  restart, also for folders defined in `config.toml`. Its data is kept: add the same folder again with `＋` and
  everything is back. The window needs at least one folder.
- A folder that disappeared from disk is shown as *missing*; restore it or remove it.
- Folders can also be preconfigured: see `[[workspaces]]` in [CONFIGURATION.md](CONFIGURATION.md).

### Workspaces (named sets of folders)

> **Example: Separate release work from research.** Choose **New workspace…**, name it `Release`, and pick the release notes folder. Open a checklist, switch to **Default**, then return to **Release**. The checklist tab belongs to that workspace.

![The workspace menu shows the current workspace and New workspace](guide/images/workspace.png)

Like VS Code windows: a **workspace** is a named set of folders with its own **document tabs** and **terminals**.
The **▣ name ▾** menu in the top bar lists them:

- **＋ New workspace…** asks for a name and its first folder (browse, or create one with **＋ New folder**);
  *include this window's folders* starts from the current folders instead. The window switches to it.
- Click a workspace to **switch**: the file tree, tabs and terminals change to that workspace's. Terminals of the
  other workspaces keep running in tmux and are back when you switch back.
- **✎** renames, **🗑** deletes a workspace (not the current one or *Default*). Deleting never touches folders or
  their data; its terminal tabs move to *Default*.
- Folders added (`＋`) or removed (`✕`) change the current workspace only.
- *Default* holds the folders you had before workspaces existed and always contains the folders of `config.toml`;
  in other workspaces those can be removed like any other folder.
- A folder's discussions, sessions, history and Recent entries belong to the folder, so they are the same in every
  workspace that shows it.
- The current workspace is the server's: switching in one tab switches your other open tabs and browsers too (they
  reload with a notice).

### Chats: talk with a project directly

> **Example: Get oriented in a project.** Click the chat icon beside the project folder. Ask “Which documents explain checkout? Give me a reading order with file paths.” Follow a suggested link and check the section it points to.

**Send several inputs together.** In a chat, wiki discussion, Development task, diff or PR question, you can
combine notes, pictures and documents in one message. For example, add a screenshot of the old checkout page,
write a note explaining a change, then add a second screenshot and two CSV snapshots. Ask “Which totals changed?”
You can repeat any supported type, send a single item, or leave out the question if an item already explains the task.

1. Choose **Add files…**, drop files or paste a screenshot. Use **Write input…** to type a separate note or paste
   structured data such as JSON or XML. Give each item a name you can refer to in your question.
2. Use **↑** and **↓** to put the items in reading order. Edit a text item with **✎** or remove an item with **×**.
3. Check the list before sending. The agent receives the contents of the documents, so remove private data first.
   For pictures, choose a model that can read images.

You can add up to 32 items (16 MiB total). Each PNG, JPEG or WebP picture can be up to 5 MiB. Each UTF-8
document, including a note you type, can be up to 128 KiB. **Retry** includes the original inputs. Later questions
list earlier inputs by name and type; attach the files again if a different agent needs their contents.
In Diff, use **Ask now** for messages with inputs. **Add to review** collects text-only comments. If you use
OpenCode in server mode, send documents only or switch to a provider that accepts pictures.
Unsent inputs stay with their chat or discussion while the page is open. Reloading clears them, even if the
draft text is restored. In the transcript, click a document name to read it as text or a thumbnail to see a picture.

**Chats** (top bar, next to Terminal; or the **chat** icon on a project's row in the file tree) opens a page of its
own: a bar with the **Project** (any folder of the window) and the **Chat** menu (*＋ New chat* or one of the
project's earlier chats), and the conversation below. To start, pick the project and just type — the first
message starts a chat (titled after it). It is an open conversation with the agent
about the whole project, not about one document: the agent searches and reads the files to answer and cites the
ones it used. Reference folders (**⧉** on the folder; **Reference folders** in the chat's header for this chat
only) and locks apply as for documents. When the conversation is worth
keeping, under **Turn into wiki content**:
- **Distill into a new page** — give the page path (`folder/page.md`, suggested from the title) and an optional
  focus; the agent writes a standalone article from the conversation, linking the pages it came from, and touches
  no other file. **MD | HTML** chooses the page's form (it starts as the chat's answer form): a Markdown page
  (`.md`) or one self-contained HTML page (`.html`, no network, in the look of [HTML answers](#html-answers-the-md--html-switches)).
  **📁** browses for the page's folder: in this project or in any other wiki folder open in the window. In another
  folder the agent (same agent and model, in a session of that folder) writes there, cites the chat's pages by
  their path, and that folder's locks apply; the chat itself goes on in its own session;
- **Update the pages it came from** — when the content mostly came from existing pages, the agent folds the
  conclusions and corrections back into those pages in place (optional note: which pages, what to leave alone).

Both are ordinary changes in the project: **Review changes** opens the Diff view to keep, edit or revert them
before committing (after a distill into another folder, *review the changes* opens that folder's Diff view). **✎** renames a chat; **☆** stars it — starred chats are listed apart, first, under **★ Starred**
in the **Chat** menu. **Archive** (confirmed) removes a chat from the list; its conversation is kept. Chats are
stored by the app, never as files in the project; opening one from *Recent* goes to the Chats page, which also
comes back after a reload. Change summaries of a GitHub repository (⎇ in a PR tab) open here too.

#### Opt-in Control Center scope

New chats default to **Wiki**, and existing chats keep their Wiki behavior. To start a separate application-wide
conversation, choose **Control Center** before sending the first message and select **Reviews**, **Insights**,
and/or **Agent jobs** as sources. The scope and source choices are fixed for that conversation and survive reloads;
**New chat** returns to Wiki. Chats about a particular wiki file or sub-folder remain Wiki-only.

Each turn with **Reviews** selected waits for a GitHub refresh of the real Reviews queue and includes every returned
PR, including watched and deferred groups, with authors, CI/review status, labels, and priority fields. There is no
25-PR chat cutoff. Saved repository/approval preferences match Reviews; browser-local display filters are not applied,
so you can ask for authors or repositories directly in chat without opening the Reviews view. The existing queue limits
(500 PRs per requested/mentioned search and 40 per watched repository), hidden records, and source problems remain
explicit. A failed refresh reports Reviews unavailable instead of using stale results. Refreshing a large queue can
take longer and uses GitHub API quota. Queue metadata alone does not prove a PR is functionally required or safe to merge.

Insights summaries/report metadata and recent agent job status remain bounded saved/local evidence for the selected
project. The integration does not run jobs, edit plans, or perform application write actions. Fetch times, missing sources,
and truncation are included in the evidence; an empty or unavailable source is not proof that work is complete.
Reviews still require the server owner's GitHub login. Saved Control Center chat history is shown only to the login
that created it; Wiki histories retain their existing visibility. Both only filter what the app shows: every login
has a terminal on the server (see [Signing in](#signing-in)). Control Center sessions cannot be reused by Wiki chats.

Distill, Update, and Review changes remain available in Wiki chats only. Control Center is a read-only application
integration, **not an operating-system sandbox**: the selected agent CLI still runs with its configured host
permissions. No scheduler, milestone tracking, or confirmed write actions are enabled by this initial scope.

### Searching

> **Example: Trace a checkout rule.** Press **Ctrl+Shift+F** (Mac: **⌘⇧F**) and enter `checkout`. Choose the hit under `architecture.md` to jump to the passage, then use **Ctrl+F** (Mac: **⌘F**) to find other mentions in that file.

![Contents search for checkout with matching lines in the sidebar](guide/images/search.png)

- **Search above the Wiki tree** looks through every open folder: **Names** (file and folder names; `*.docx`
  works) or **Contents** (the text in Markdown, text, Word, PowerPoint, Visio and PDF files; at least 2
  characters). **Aa** matches case, **ab** whole words only. Hover a folder (or a root folder) and click its search icon
  to search only there (× on the *in …* chip searches everything again). Click a name to open it or show the folder;
  click a hit to open the file at that line, page or slide. Word / PowerPoint / PDF files still being read are
  counted and searched next time; linked folders are not searched (open them as folders of their own).
- `Ctrl+Shift+F` (⌘⇧F) jumps to the search in **Contents** mode from anywhere except a terminal or code editor.
- **Find in document**: `Ctrl+F` (⌘F) in the reader opens a find bar for the open document (also PDFs and the
  Layout view of Office files): **Aa**, **ab**, Enter / Shift+Enter (or ↓ / ↑) for the next / previous match, Esc
  closes it. A second `Ctrl+F` while in the bar gives the browser's own find.

### Creating files and folders

> **Example: Start a release log.** Hover over your wiki root, choose **New file**, and enter `releases/april/checklist.md`. Press Enter. The tree gains the missing folders and the new checklist opens for editing.

![A nested path entered in the new file field in the wiki tree](guide/images/new-file.png)

Hover a folder (or a root folder) in the tree: **＋🗎** creates a file, **＋🗀** a folder, with a name box right
in the tree (Enter creates, Esc cancels). A path such as `notes/2026/today.md` creates the folders on the way. A new
Markdown or text file opens in the editor (a Markdown file starts with a heading from its name). Existing names,
locked folders and paths through links that leave the folder are refused, with the reason under the name box.

### Uploading from your computer

> **Example: Attach a design brief.** Hover over `releases/april`, choose **↥ → Upload files…** and select `brief.pdf` on your laptop. When the upload finishes, open the PDF from that folder to check the first page.

Files on the computer you browse from can be uploaded into a folder of the wiki tree, of **Local files** (also a
folder on a machine) and of a **PR Development** worktree (its explorer):

* **↥** on a folder (hover it; in PR Development also at the top of the explorer) → **Upload files…** (several at
  once) or **Upload folder…** (everything in it, sub-folders kept).
* Or drag files and folders from your desktop onto a folder or a root folder (dropped on a file's row, they go into
  its folder).
* If names already exist there, you're asked once for the batch: **Skip them**, **Keep both** (the upload gets
  " (1)" in its name) or **Replace**.
* A bar at the bottom right shows which file of how many and its progress (**Cancel** stops it, the file being sent included); then what was uploaded, skipped or failed and why. Nothing half-written is left: each file is written
  next to its target and moved into place.
* Limits: 4 GiB per file to this server, 512 MiB to a machine (sent over ssh). Names with `..`, `.git` (and `.waw…`
  in the wiki) are refused, as are locked wiki folders.

## Local files

Browse and edit files on the server outside your open wiki folders.

> **Example: Read a build log outside the wiki.** Open **Local files**, browse to your project's build directory on the server and open `build.log`. Use **Chat with the agent** on the file and ask “Which error appears first? Quote the line.” Compare the quote with the log.

**Local files** (the folder icon of the activity bar) browses and edits any folder or file on the server, like a file
manager — no wiki features (discussions, locks, versions), just the files. **📂** (**Open a folder…**) adds a folder
to the list, the box below opens a file by its path; open folders stay there for every browser; ✕ closes one
(nothing is deleted); `.*` shows hidden files. Hover a folder for
**New file** / **New folder**, a file or folder for **Rename / move** and **Delete**. Files open in tabs in VS Code's
editor (Monaco): syntax highlighting, find / replace, outline (`Ctrl+Shift+O`), `Ctrl/⌘+S` saves — a file that
changed on disk in the meantime is never overwritten silently, and clean tabs follow changes on disk. Markdown has
a preview. **HTML files** (`.html`, `.htm`) open rendered (**Preview**), in the same sandbox as HTML answers: the
page's own styles and scripts run, but it cannot reach this app, your login, your other files or the network, and
pictures, stylesheets or scripts it loads from elsewhere are not shown. **Source** shows the HTML in the editor to
change and save; the preview shows the saved file (after a save it shows your edits). A closed HTML file opens in
**Preview** again (a Markdown file keeps your last choice). A web link in the page is shown above it for you to open;
a link to a file in the page's folder (or below) is shown as *File link in the page* — click it to open that file in
a tab (`sub/../other.html` is `other.html` of the page's folder). Links above the page's folder are ignored. Images are shown, Excel workbooks (`.xlsx`, `.xlsm`) are shown as tables — one tab per sheet, a row
filter, the first 2000 rows × 200 columns, values only (no formulas or formatting) — and other binary files can be
downloaded. **Blame:** when the file is in a Git repository, **Blame** in the status bar (or `Ctrl+Alt+B`, or
right-click → *Git: Blame Current Line*) shows who last changed the cursor's line, when and in which commit — at the
end of the line and in the status bar; hover the line for the commit's whole message. Unsaved edits are taken into
account (lines you changed show *Not committed yet*); the note goes away when the cursor leaves the line. It works
for folders on a machine too (git runs there). **Direct links:** `http://<server>:<port>/<absolute path>`, e.g.
`http://10.112.100.55:8765/hw-documents/xe-has/HashingTraining/Specs/CRI/CRI_SOC_HASH.xlsx`, opens that file here
(after logging in if needed).

**Folders on a machine:** **🖥** in the header picks a machine of the [Machines](#machines) view and opens one of its
folders over ssh (a file path can be typed as `machine:/path`). It works like a folder of the server: browse, edit
(a save is refused when the file changed there meanwhile), create, rename / move, delete, upload, images,
workbooks and downloads, and open tabs follow changes. A machine that cannot be reached is shown as such and does
not hold up the rest.

**Chat with the agent** about any folder or file, like a wiki folder chat: hover it and click **💬** (or **💬 Chat
about this file** above an open file). The chat opens to the right of the editor (drag the bar to resize, × closes
it). The agent works in the opened folder that holds the path (a path outside every opened folder: in that folder, or
the file's folder), reads the files to answer and links them, and edits them only when you ask — open tabs follow
the changes. Side questions on a selected part of an answer, models, pictures and reference folders work as in wiki
chats; there is nothing to distill into the wiki. The picker at the top lists the earlier chats about the same path;
local chats are not listed in **Chats**.

- **Ask about a part of a file:** select text in the editor or the Markdown preview and click **💬 Ask about the
  selection**; the quote, with its lines, goes with the chat's next (or first) message (× drops it).
- **Continue an existing session:** **Continue a session…** next to a new chat's **Send** picks an agent session —
  of this app, or a linked provider session such as a conversation you had in a terminal — and the chat continues
  it, with what was discussed there. In an open chat, **🔗** does the same for the next message.

**Reference wiki:** the 📖 menu in the chat's bar picks a wiki folder of this window (or *No reference wiki*). The
agent then searches and reads that wiki along with the files — as in PR Development — cites the pages it relies
on, points out where the files and the wiki disagree, and never edits the wiki. Pick it before the first message or
change it at any time in an open chat (the next message uses it); a new chat starts with your last choice.

**On a machine:** chats about a folder or file on a machine (a folder opened with **🖥**) work the same way, and the
agent runs **on that machine**: its own opencode / Codex (installed by **Machines → Set up**, with the variables of its
**Environment**), over ssh, in the folder there — so it can build, run and test things on that machine and report the
results. The chat's bar shows *on &lt;machine&gt;*. A reference wiki is copied there read-only
(`<work folder>/wiki/<folder id>`, refreshed when older than 10 minutes), as are the skills of this window's folders.
The agent's sessions live on the machine, so **Continue a session…** / **🔗** are not offered; OpenCode must run in CLI mode
(`agents.opencode.mode = "cli"`), as for PR Development on a machine.

## Reviews (GitHub)

Find pull requests that need your attention, inspect changes and submit feedback on GitHub.

> **Example: Resolve a question before reviewing a PR.** Open a pull request from **Review queue**. On a thread about a missing test choose **Ask agent…** and ask “Which changed lines would the suggested test exercise?” Check the answer against the diff before replying on GitHub.

When you sign in with **Continue with GitHub** as the account the server's `gh` CLI is logged in as (the server's
owner), the activity bar gets **Reviews** (a pull-request icon with the number of PRs the list shows with your
filters — drafts hidden, approved ones left out, PRs waiting for their author (Copilot) … are not counted). Token logins and other GitHub accounts never see
it — the queue can include private repositories. The sidebar has two views: **Review queue** (below) and
[**Monitors**](#monitors-saved-github-searches).

**Reviews** lists open pull requests that request your review or mention you, across every repository your GitHub account
can see, grouped by repository (most PRs first). Inside each repository the PRs are in three sections by where you
stand (their order and names are yours to change, ⚙ → Priority → Categories); inside each section the **most urgent
priority level first**, then your sort:
1. **Not reviewed yet** (*top*) — you have not reviewed or commented on it;
2. **New activity since your comments** (*high*) — since your latest review, review comment, reply or comment,
   something for you happened: new commits were pushed, your review was requested again, or someone **addressed you**
   — replied in a review thread you wrote in, @mentioned you (not just quoting a line that mentions you), or quoted
   your text ("> …"). Bots and GitHub Actions do not count. The row says what (↻ replies to you, mentions you, quotes
   you, new commits, review requested again; *new comments* when GitHub could not be asked whether the new comments
   are for you — then the PR is shown here to be safe);
3. **Commented, nothing new** (*medium*) — ✓ commented, and nothing for you since: other people's reviews and
   comments that do not reply to, mention or quote you keep a PR here.

**The review workspace.** With a pull request open, the right end of the tab row has three layout buttons: **☰
Queue** shows or folds the review queue, **💬 Discussion (n)** shows or folds the agent discussion of this PR (its
panel names the PR: *Agent discussion · #123 owner/repo*; the button is greyed out until you choose the agent's wiki
in the PR), and **⤢ Focus** folds both so the PR takes the whole width — **Exit focus** (or `Esc`, or `Alt+Shift+F`
which also starts it) shows your layout again, exactly as it was: focus mode only covers it, it changes no setting.
Focus mode (and its shortcut) is for a PR in front only: a document or another tab shows your normal layout, and the
PR comes back in focus while you have not ended it (also after a reload). In focus mode **☰ Queue**, **💬
Discussion**, **Sidebar** and the panels' own buttons still show or fold a panel (☰ Queue also shows the sidebar
when you had hidden it), or fold the PR behind the discussion — all for this focus only: ending it gives back the
sidebar, list and panels exactly as you had them. Only going to another list (Wiki, To-do…) opens that list for good.
In a laptop window the queue and the discussion panel give way when the PR would get too narrow (the panel first,
down to their least widths), so the PR, its buttons and the panels' fold buttons stay on screen; the widths you
set are kept and come back in a wider window (a drag starts from the width shown). Each panel still folds on its own (its edge, `›`, the
thin strip) and is resizable; everything is remembered. Next to a PR the discussion panel has its own setting: until
you choose, it stays folded while the PR has no discussion (a thin *Discussions* strip) and shows once it has one;
after you show or fold it yourself, your choice is kept and nothing opens or folds it for you. On narrow windows
the buttons show only their icons; on a phone the bottom tabs read **Reviews · PR #123 · Discussion (n)** (a window
resized across the phone width switches at once, no reload needed). Until the PR has an agent wiki (or while its
discussion loads), the phone's **Discussion** tab says so and its **Go to PR #123** button leads to the wiki choice.

**Waiting for the author (Copilot).** When GitHub Copilot's code review left a **must-fix** comment that is not
resolved yet — a review thread Copilot started whose comment begins with `[P0]` or `[P1]`, or says `Must fix:` (its
`[P2]` and other suggestions do not count) — the author has to fix it first. Such a PR is in none of the three
sections: each repository lists them in a folded **Waiting for the author (Copilot)** section at its end (click to
unfold; remembered), with **🤖 n must-fix** on the row (hover it for the comments' first lines), and they are not
counted in the badge. A thread counts until it is **resolved** (one on code that changed since — outdated — still
counts). Once all are resolved the PR is back in its section by itself (at the next refresh, or at once when you open
its tab). The PR's tab says **Waiting for the author: n Copilot must-fix comments unresolved**, with links to the
threads. In watched repositories the rows keep the badge and stay listed.

#### Prioritize and defer pull requests

**Priority levels.** Every row ends with its level badge (*P0 Urgent*, *P1 High*, *P2 Normal*, *P3 Low* by default; a
pale badge is the default level, ✎ set by hand, 🤖 decided by the agent). Hover it for why; click it to **set the
level by hand**, go **back to rules / agent**, or **ask the agent again**. A PR's level is:
1. the one you set by hand; otherwise
2. the **more urgent** of the **hard rules'** level and the **agent's** level (hard rules *or* agent); otherwise
3. the default level.

**⚙ → Priority** edits it all (Save to apply; **Reset to defaults** undoes everything):
- **Levels** — add, remove, rename, recolour, reorder (most urgent first), pick the default; each level has any
  number of **descriptions in plain language** ("Fixes a crash or memory error in the XPU runtime", "Docs-only
  changes"…) that the agent judges PRs against.
- **Hard rules** — *if* conditions (all must match) *then* a level: review asked by, asked by a **core maintainer**
  of the repository, asked by a **maintainer or code owner**, asked by someone at Meta (the GitHub profile's company),
  author is a maintainer, author, repository, label, title contains, size, days since opened / last updated, CI (failing,
  passing, running, none), draft, review decision, your activity (todo / news / quiet — the three sections above), waiting
  for the author (Copilot's must-fix comments), and **@mentioned you** (any of these people @-mentioned you in the
  description, a comment or a review; bots' cc lines and quoted lines do not count). Logins are typed comma-separated
  (`alice, @bob`). When several match, the most urgent wins; for "P1 when one of these people asks for my review *or*
  @-mentions me", add two rules with the same logins: *review asked by* and *@mentioned you*. (The older "PyTorch Meta maintainers" / priority people became such rules, ★ / un-★ became
  levels set by hand.)
- **Defer a review** — ⏰ on a PR (at the right of its row in the list, under the level, or **⏰ Defer review** in the PR tab's buttons, where a deferred PR says until when, with **Back now**): in 3 hours, tomorrow
  09:00, next Monday 09:00, in a week, in a month, a date and time you pick, or *until there is new activity*; with
  *back earlier when there is new activity* (on by default) it also returns when someone reviews, comments, pushes
  commits or asks for your review again (bots and you do not count). An optional note says why. Deferred PRs leave
  the list and its badge for the folded **⏰ Deferred** section at the bottom (with when they come back and the note);
  **Back now** returns one at once; a PR that came back shows **⏰ back**. Deferrals are kept with your Reviews
  settings (on the server, for every browser).
- **Maintainers** — who maintains a repository comes from what the repository publishes, read once a day: its
  governance page (`docs/source/community/persons_of_interest.md`: lead / core maintainers, module maintainers;
  emeritus and sunsetted modules do not count) and `CODEOWNERS` (users, not teams), plus the logins you add in
  ⚙ → Repositories → *Also core maintainers*. The list shows "asked by alice · core maintainer"; the item's tooltip and
  the agent's prompt say exactly what (e.g. "core maintainer; module maintainer: TorchInductor") and the GitHub
  profile's company. ⚙ → Repositories shows what each repository published.
- **The agent** (off by default) — when on, it decides the level of new and changed PRs in the background
  ("🤖 deciding levels of N PRs…" above the list). It reads the PR's details, description, changed files and diff:
  a small diff (≤ 12k characters) in full; a larger one is first **summarized file by file** (one turn per ~25k
  characters, a bigger file in parts, the 60 biggest files; lock / vendored / generated / binary files only named),
  then it decides from the summaries. Summaries are kept until a file's change changes, or the summaries' agent,
  model, level or instructions change; editing your descriptions re-runs only the decisions, and a change of either
  agent decides the levels again. Pick the agent and model for the **summaries** and for the **decision** separately
  (e.g. a cheaper model for summaries); both start from your *Background tasks* preferences. Its turns only read (Codex: read-only sandbox; Antigravity: plan mode) and its sessions are hidden
  from the session pickers. **Re-classify all** asks it again for every PR. In a PR tab, **🤖 Agent's view of the
  changes** shows its reason and the summary of each file, with what decided (*Decided by*) and what summarized the
  files (*Files summarized by*, also when every summary came from the cache).
- **Categories** — the order and names of the three sections.
The level filter next to the sort (*only P0*, *P0–P1*…) shows only the more urgent PRs.
#### Refresh the list and automate reviews

**Opening a PR quickly (⚙ → Cache).** PR Review keeps a local copy of each pull request — details, files and diffs,
viewed marks, checks, review threads, conversation, contributors, and the files you expand — in a folder
(`<state_dir>/github-cache` by default; private: mode 0700/0600). A PR's tab opens at once from it, shows **cached ·
checking…** next to ↻, and GitHub is checked right away: **up to date**, or the tab **updates itself** (**updated**).
While you are writing a comment it does not reload: a note offers **Reload** (your text stays). Everything else works
exactly as before — ↻, auto-refresh, the reloads after your actions, your drafts and the agent's suggestions always
come from GitHub / the app; your actions mark the cached copy stale. With **prefetch** on (default) the PRs of your
review list that are new or changed are fetched in the background after each refresh of the list (2 at a time,
pausing when fewer than 1000 GitHub requests remain), so most open from the cache. ⚙ → Cache shows its size, moves it
to another folder (**Move here**; not inside a wiki), sets the size limit (2048 MB by default: the PRs opened longest
ago go first; closed and merged ones after a week), turns prefetch off and **clears** it.

**Issues** (a `#123` link that is not a pull request) are cached the same way, in the same folder: an issue you opened
before shows at once from its local copy (**from the local copy · checking GitHub…**) and updates itself when GitHub has
something newer; commenting, closing or reopening marks the copy stale, so the next open comes from GitHub. Closed issues
are removed after a week like closed PRs; ⚙ → Cache counts them separately.

**auto-refresh** (in the summary line above the list) sets how often the list and its badge refresh from GitHub on their
own: off (only ↻), 1, 2, 5 (default), 10, 15, 30 minutes, or 1, 2, 4, 8 hours; ↻ refreshes now at any time. An open pull request has its own **auto-refresh**
next to ↻ in its toolbar (off by default) — the same setting refreshes PR Development's checks in its Pull request
tab. Refreshes run only while the page is visible (coming back to the page after the interval refreshes at once);
the choice is kept per browser.
**🤖 agent reviewed (N)** shows only the PRs the agent reviewed whose suggested comments wait for you to apply or
discard (drafts included); such rows say "🤖 N suggestions to confirm" (or "🤖 reviewing…" while it runs), and the
count follows as you decide in the PR tab. The
summary line above the list says how many PRs are shown; its **Details** add how many are requested and how many drafts are hidden.
**Agent review of several PRs at once**: tick the box at the left of a PR (it shows on hover, and on every row
once something is selected; the row does not open), Shift-click another box to select the rows in between, or tick
a repository's box to select all of its PRs shown (again to unselect them), or a category's box (left of *Not
reviewed yet*, *New activity since your comments* or *Commented, nothing new* inside a repository) to select just
the PRs of that category in that repository. A bar above the list says how many are
selected: **🤖 Agent review N** starts the review of each — the same review as its tab's **Agent review** button,
with the prefilled question and what the agent learned — and **Clear** unselects. **Agent** in the bar chooses the
agent (or agent system), model, level or instructions for these reviews only; it shows this wiki's *Pull request
reviews* preferences, and a PR whose repository has its own agent wiki runs there, with that wiki's preferences
under your choice (the notice after starting says how many). The choice goes back to your preferences after the
reviews start, and each review records what it ran with. Two run at a time; the others
show "🤖 queued (k)" and start in order ("🤖 starting review…", then "🤖 reviewing…"; **cancel waiting** in the
bar takes those not started off the queue). A PR already being reviewed or queued is skipped (the bar says so). A
repository without an agent wiki gets the wiki you are in, as if you chose it in one of its PR tabs. When a review
is done the row says "🤖 N suggestions to confirm": open the PR and decide them in **Files** as usual. A PR whose
review could not start or failed shows "🤖 review failed" (hover for why); select it again to retry. The queue is
kept while the server runs: after a restart, PRs that had not started yet are no longer queued.
**Automatic agent reviews** (⚙ → **Auto review**, on by default): after each refresh of the list (also the first one
after a restart, and right after you change the setting) the agent reviews by itself — the same review as above —
the PRs of your list you **have not reviewed or commented on yet** that it never reviewed, and the PRs you reviewed
or commented on that got **new commits** since, at a commit it has not reviewed yet (it is asked to focus on what
changed since the commit it reviewed last). Each commit of a PR is reviewed once; a review that fails is not tried
again for that commit (select the PR to retry). Watched repositories, cc'd-by-bot, hidden, deferred, closed and your
own PRs are left alone, as are PRs being reviewed or queued. They share the two places of the queue above (rows say
"🤖 auto review queued" / "🤖 auto review: reviewing…", then "🤖 N suggestions to confirm"; **🤖 agent reviewed**
lists them). Switches: **Review new and changed PRs automatically** (on), **Draft PRs too** (on), **PRs waiting for the
author (Copilot's must-fix comments) too** (off), and **at most N reviews per hour** (6; the most urgent level first,
the others at a later refresh). A line under them says what the last check did ("queued #123 · skipped 2 draft(s)…")
and what was reviewed recently, and **Runs with** what automatic reviews use: your *Pull request reviews*
preferences of the wiki each review runs in (one line per wiki when your repositories' wikis differ). A repository
without an agent wiki uses the wiki most of your repositories use (else the first open one). Every review, automatic
or not, runs in a session of its own, so a one-off agent or model never carries over to the next review of the PR.

#### Investigate issues and RFCs

**Issues and RFCs** (below the pull requests; ⚙ → **Issues**): Reviews also lists open GitHub issues to look at,
searched in the **issue repositories** (pytorch/pytorch and intel/torch-xpu-ops by default) in the background, at most
every 10 minutes (↻ searches again when the last search is over a minute old), without slowing down the PR list:
- **XPU issues**, always listed: labelled `module: xpu` (the **XPU labels**), any issue of an **XPU repository**
  (intel/torch-xpu-ops), or with an **XPU keyword** ("xpu") as a word of the title or description (torch.xpu and
  XPUs count; "cpuxpu" does not). A description is matched without the environment report of PyTorch's bug template
  — its Versions / Environment section, collect_env output in code blocks or `<details>`, and lines such as
  `Is XPU available: False`, `[pip3] pytorch-triton-xpu…` — which names XPU in almost every bug report.
- **RFCs and related issues**: RFCs ("RFC" in the title, or an **RFC label**) and issues assigned to you or mentioning
  you, listed only when they are about XPU: an XPU keyword, or a **related keyword** (Intel GPU, SYCL, oneAPI, Level
  Zero) in the title or description.

Each row shows RFC / issue, the repository, author, last update, comment count, an **XPU** or **related: …** badge
(hover for why it is listed), assigned / @mentioned, labels and the agent's analysis. Issues get the review list's
**levels**: an XPU issue one level more urgent than the default level (P1 with P0–P3 and P2 the default), an XPU RFC
or an issue of yours the default level, an RFC that is only related one level less urgent; set a level by hand, or
use hard rules with the fields **kind** (pr, issue, rfc), **an XPU issue / RFC** and **issue assigned to you** (with
label, repository, title…). ⊘ hides an issue (the "hidden" line under the list shows it again); the text filter and
the level filter apply too. Click a row to open the issue in a tab.

**Root-cause analysis**: 🤖 on a row, or **Analyze root cause** in the issue's tab, has the agent look into the issue
and the code (for an RFC: assess it for XPU) in a read-only discussion of the issue's copy
(`.waw-github/<owner>/<repo>/issue-<n>.md` in the repository's wiki, which you choose in the tab when it has none).
Nothing is posted to GitHub; the answer is in the discussion panel, where you can reply to continue. With **Analyse the
root cause of new XPU issues automatically** (on) every XPU issue (not RFCs) updated in the last 30 days that was never
analysed gets one by itself, at most 4 per hour, the most urgent first (the others at a later search); a failed one
is not tried again (use 🤖 to retry). The rows say "🤖 analysis queued / agent analysing… / analysed / analysis
failed"; analyses share the queue of agent reviews. They use your *Root cause analysis* preferences of the wiki the
analysis runs in (the repository's, else the one chosen in the tab): **Analysis agent (🤖)** above the issue list, and
**Agent** beside **Analyze root cause** in the tab, change them for the next analysis only. The analysis and the Issues
status line (*Runs with*, per wiki when they differ) say what it ran with. Under ⚙ → Issues you can also turn the list off, match keywords
in titles only, and edit each list of repositories, labels and keywords (**Save and search again**).
#### Filter and search GitHub pull requests

- Each PR is a compact row: the CI dot and the title (up to two lines), then one line with the status (Draft /
  Merged / Closed), #number, author, last update and size (+/−), then — on a line of its own, never cut off —
  what waits for you: the agent's *🤖 N suggestions to confirm* (or *reviewing…*, *queued*, *review failed*),
  Copilot's *must-fix*, a deferral; then one line of the other badges (source, labels…). The right edge of the row
  holds the level badge and, under it, **⏰ defer** and **⊘ hide**: always there (dimmed until you hover or Tab to
  the row; full size on touch screens), in a column of their own so they cover no text; `Enter` or `Space` uses
  them from the keyboard (also **Back now** of a deferred PR), `Esc` closes the defer and level menus. In a narrow
  list or on a row near the bottom these menus open where they fit in the window (above the row if needed).
  A very narrow queue leaves things out whole rather than cutting them: rows keep *#number · age* (author and
  size are in the row's tooltip), badges are shortened (*requested*), categories lose their caps and level badge
  (the colour bar still shows it), repositories their owner, and the filter box gets a row of its own. Hover a row for all the details. The PR open in front is highlighted in the list (a coloured bar,
  its title in bold) and comes into view when you open it from somewhere else;
- the **filter box** at the top filters by repository, title, author, requester or label (Esc clears it); 🔍 next
  to it searches GitHub beyond the queue. **Filters ▾** unfolds the rest: **Source**, **Sort** (*recently
  updated*, *waiting longest*, *smallest first*), **Levels** and the **Drafts**, **Approved**, **cc'd by bot** and
  **🤖 Agent reviewed** boxes, with **Reset filters**. The button counts the options that differ from the defaults;
  while it is folded they show as chips under the filter box — click a chip to clear that option. Whether
  Filters is unfolded is remembered. Click a repository to fold it; closed or merged PRs are dropped even while
  GitHub's search still lists them;
- long warnings (e.g. PRs hidden by **SAML single sign-on**) are one line: hover it for the whole text or click
  **Details**. The line above the list says how many PRs are shown, when the list was updated and the
  **auto-refresh**; its **Details** unfolds the counts (requested, code-owned, deferred, hidden, drafts…);
- **Review source** filters by **Review requested**, **Mentioned**, or **Requested and mentioned**; **All sources**
  also includes watched and code-owned PRs. The choice is kept per browser. Badges show each PR's source; a PR
  matching multiple searches appears once. Mentions combine GitHub's `mentions:@me` search with an explicit
  `"@username" in:comments` search, including the PR description and discussion, not just formal review requests.
  Existing draft, approved and deferred settings
  still apply. GitHub's search indexing may delay newly added mentions.
- **cc'd by bot**: a PR that mentions you only in a bot's cc line (e.g. pytorch-bot cc-ing a label's subscribers),
  with no review request and no person @-mentioning you, is kept apart and hidden by default; tick **cc'd by bot
  (n)** to list them. A person's @mention is told apart from a bot's cc in the description's edit history,
  comments and reviews.
- **⊘ Hide this PR** (at the right of its row): it leaves the list and the badge until your review is requested or someone
  @-mentions you directly (bot cc lines do not count). **⚙ → Repositories → Hidden PRs** shows them again.
- **PRs you approved with nothing new since are left out**: no commits after the commit you approved, no review
  or comment from a person since (bots such as pytorchmergebot, pytorch-bot, facebook-github-bot, EasyCLA and
  GitHub Actions do not count, nor do your own comments), and your review was not requested again. A note says how
  many; tick **approved (n)** to list them too. Your standing verdict is the latest approve / request changes (a
  later plain comment or a draft review on github.com does not change it); a PR row shows *✓ approved* — with what
  happened since (*new commits*, *new comments*, *review requested again*) when there is news — or *changes requested*.
- Each PR shows its status on its second line: **Draft**, and for search results **Merged** or **Closed**; an
  open PR that is ready for review (the usual case) shows no chip, screen readers still hear **Ready**.
- the **level badge** at the end of a row (see *Priority levels* above); the PR tab's toolbar has the same menu.
- **🔍 Search pull requests and issues on GitHub…**: GitHub's search syntax (`xpu repo:pytorch/pytorch`,
  `author:…`, `label:…`), `owner/repo#123`, or a PR or issue link. Pull requests and issues are both found — choose
  **Pull requests** or **Issues** for one kind only (`is:pr` / `is:issue` in the text decides instead); **Open**
  ones by default — merged and closed ones only with *Closed / merged* (or *All*). An issue's row shows *issue* or
  *RFC*, its author, comments and labels, and **XPU** when it is an XPU issue. Click a result to open it as a tab.
  Esc closes the search. The same search is in the [PR Development](#creating-one) sidebar.
- each PR shows who *asked* you for the review;
- **⚙ → Repositories**: **watch** a repository (`owner/name`) to also list all its open PRs (newest 40,
  in a *Watched repositories* section), stop watching it, and **show again** a
  hidden repository. Hover a repository and click **×** to **hide** it (after a confirmation; stopping watching
  a repository is confirmed too). Kept on the server (`kv_settings`);

#### Check the conversation, reviewers and CI status

- Clicking a PR opens it as a **tab** next to your documents (remembered like them):
  - The header shows **Ready for review** or **Draft — not ready for review** next to the state, and acts on
    GitHub at once: **Ready for review** / **Convert to draft**, **Close PR** (confirmed), **Reopen**.
  - An **issue** link (`#123` that is not a PR) opens the issue: description, comments (add one), assignees, and
    **Close as completed** / **Close as not planned** (confirmed) or **Reopen**.
  - **Overview** reads like GitHub's **Conversation** tab. The header says who *wants to merge N commits into*
    the base branch *from* the PR's branch, with the state (Open / Draft / Merged / Closed). The main column is
    one **timeline**, oldest first, with avatars on the left: the **description** as the first comment, then
    **comments** (with *Author*, *Member*, *Contributor*… and *bot* labels), **reviews** (*approved these
    changes*, *requested changes*, *reviewed*) with their summary and their **line comments** — the file (click:
    it opens in **Files**), the last lines of code they are about, the whole thread with its replies, **Reply…**
    and **Resolve conversation** / **Unresolve** on GitHub at once (resolved threads start folded: **Show
    resolved**; *Outdated* when the code changed since) — and the events as one-line items: *added N commits*
    (each with its check status and short SHA), *force-pushed*, labels added / removed, review requests,
    dismissed reviews, assignments, *mentioned this pull request in…*, title changes, draft / ready, merged,
    closed / reopened, base branch changes. Times read "3 days ago" (the exact time on hover). A long timeline
    shows its first 30 and last 60 items with **N hidden items · Load more…** between them (60 more per click).
    **Ask agent…** on the description, any comment, review or thread asks the agent about it — the comment (with
    its code and replies for a line comment) goes with your question, e.g. "Is the reviewer right?"; the answer
    is in the discussions panel (the box has the **MD | HTML** switch for that answer, as do the other *Ask agent*
    boxes of a PR: lines and files in **Files**, threads, the agent's suggested comments, failing checks, findings).
    Threads in **Files** have the same button. Or **select any part of the
    Overview** — a sentence of a comment, a line of code in a thread, a check, a label — and **Ask about this**:
    the selected text, and where it is (e.g. *a line-comment thread on c10/xpu/stub.cpp*), go with your question
    to a new discussion; the box has the **MD | HTML** switch for its answer. `#123`, `owner/repo#123` and links
    to pull requests in the description and comments **open as PR tabs here** (Ctrl/⌘-click: on GitHub; an
    issue number shows a note with a link to GitHub).
  - Below the timeline: the agent review's pending **general comments** (not on GitHub yet), then the **merge
    box** like GitHub's, top to bottom:
    - the review status (*Review required*, *Changes reviewed*, *Changes requested*, *Changes approved*), with
      *N approvals* / *N change requests* rows that unfold to show who;
    - *N workflows awaiting approval* when GitHub holds the PR's workflow runs for a maintainer (e.g. a first-time
      contributor's fork), with **Approve workflows to run**;
    - the checks (*All checks have passed* / *Some checks were not successful* / *Some checks haven't completed
      yet*, with *N failing, N skipped, and N successful checks*). The chevron lists them in a scrolling list,
      grouped as GitHub groups them (*failing*, *pending*, *in progress*, *successful*, *skipped*; each group
      folds). Each row shows *workflow / job (event)* and its status (*Failing after 3m*, *Queued…*), with
      **Details**;
    - whether the branch merges (*no conflicts*, *conflicts that must be resolved*, *out-of-date*). A draft shows
      *This pull request is still a work in progress* with **Ready for review**;
    - the merge button: the repository's default method (**Merge pull request**, **Squash and merge** or **Rebase
      and merge**), with **▾** to choose another. It is disabled while GitHub blocks merging (a draft, required
      reviews or checks, conflicts). A click asks for the commit title and message, and **Confirm** merges on
      GitHub, at the head commit shown. **View command line instructions** shows the `gh` commands.

    Last comes **Add a comment** with **Write** / **Preview** (rendered like the comments) and @-mention
    suggestions; **Comment** posts it on GitHub.
  - The Overview's right column, in GitHub's order: **Reviewers** (each with ✓ approved, changes requested,
    commented, or a dot while the request is pending), **Assignees**, **Labels** (in their colours),
    **Milestone**, **Development** (the issues this PR closes when merged), **participants**; then the app's
    **Contributors**.
  - **Reviewers**: the reviews given and the pending requests. **＋ Request a review…** — type a name or login;
    GitHub's *suggested* reviewers (who changed these files) come first, then the repository's users; ↑/↓ and
    Enter (or a click) request the review on GitHub at once. **×** on a pending request cancels it (confirmed).
    **↻** next to someone who already reviewed **re-requests** their review (as on GitHub, e.g. after you addressed
    their comments); they show *re-requested* until they review again, with **×** to cancel.
  - **Assignees** and **Labels** have GitHub's **⚙** next to their heading: it opens a menu with a filter box and
    a check list — who is assigned (and you) and the repository's users who can be assigned, or the repository's
    labels with their colours and descriptions. A click (or ↑/↓ and Enter) assigns / unassigns, or adds / removes
    the label, on GitHub at once; Escape or a click elsewhere closes the menu. Only existing labels can be added,
    and GitHub decides who may be assigned: when it refuses someone, the error says so.
  - **GitHub logins open the account's page** (new tab), as on github.com: authors, reviewers, commenters,
    contributors, *asked by* in Reviews, and `@mentions` in descriptions and comments (apps such as
    `pytorch-bot[bot]` open their app page).
  - **Checks** (in the merge box) → **▶ Run CI…** triggers CI on GitHub: the PR's workflow runs (newest attempt each) with **re-run
    failed**, **re-run all** or **cancel** (confirmed); the repository's **`ciflow/*` labels** as checkboxes
    (adding one makes PyTorch start those workflows, e.g. `ciflow/trunk`, `ciflow/xpu`; unticking removes the
    label); and **Start a workflow by hand** on the PR's branch (workflows with a manual trigger; not possible for
    a PR from a fork). All as the server's `gh` account.
  - **Checks** (in the merge box) → **Ask agent about the failures…** (or **Ask** next to one failing check): the server downloads
    the failing GitHub Actions jobs' logs (up to 8; external CI is listed with its link) into its state folder and
    gives the agent the log paths and an excerpt — the output leading up to GitHub's `##[error]` marks. The agent
    reads the logs, finds the root cause of each failure and says whether it comes from the PR (pointing at the
    change), is flaky or known, or is an infrastructure problem, and suggests a fix or a re-run. Optional: what to
    focus on. Logs GitHub no longer keeps (older runs) are reported as gone.
  - **Contributors** (Overview, right): the author, commit authors and co-authors with their commit count and a
    guessed affiliation (Intel, Meta, NVIDIA, … from company, emails and organizations). Click a person for
    details: commit emails, company, organizations, location, website, bio, joined; tick **details** to also load
    each public email (one GitHub request per person).

#### Inspect changed files and comment on lines

  - **Files**: the diff of every changed file, **Unified** or **Side by side** (remembered); long files start
    folded. *n / N files viewed*, unresolved threads and **Jump to file…** at the top.
  - **All reviewers' threads** at their lines; comments on a whole file at the top of it; threads on code that
    changed since (outdated) above the file. **Reply…** and **Resolve conversation** / **Unresolve** act on GitHub
    at once; resolved threads are folded. **Ask agent…** on a thread asks the agent about it (e.g. "is the
    reviewer right?").
  - **Viewed** per file, the same as on github.com: ticking folds the file; *changed since viewed* when new
    commits touched it.
  - **Comment on file** writes a pending comment on the whole file.
  - **Go to definition:** Ctrl-click (⌘-click on a Mac) a name in the code (function, class, macro, type, variable,
    an operator of `native_functions.yaml` …). A panel opens on the right with the file where it is defined, at that
    line, or the list of places when there are several. Ctrl/⌘-click in that file goes further, **←** goes back,
    Esc closes. With the repository connected to a local checkout (⎇) the whole repository at the PR's head is
    searched (names the PR removed: at its base); without one, only the PR's changed files. It is a text search by
    definition patterns (Python, C/C++, JS/TS, Go, Rust), not a compiler: overloads and same-named things all show.
  - **Click a line** (drag or shift-click for several, either side) to open a box: **Add review comment** keeps
    it *pending* here (edit/delete it; it survives reloads), **Ask agent** asks the agent about exactly those
    lines (answer in the discussions panel). **Suggest change** inserts the selected new lines as a GitHub
    *suggested change* block to edit into the replacement.
  - **⎇ Connect local repo** (next to *Agent wiki*): connect the repository to a **local git checkout** on the
    server (e.g. `pytorch/pytorch` → `/home/me/pytorch`; type the path or **Browse…** — only a Git checkout can be
    chosen). It becomes the agent's **default reference** for that
    repository's PRs: opening a PR fetches its head into the checkout as `refs/waw/pr/<n>` — never checked out, your
    working tree and branches are not changed — and the agent is told to read the PR's code there
    (`git show refs/waw/pr/<n>:<file>`, `git diff <merge-base> refs/waw/pr/<n>`) and the surrounding code, callers,
    tests and history, without modifying the checkout. **Update the local project first** (on by default) also
    fetches the PR's base branch and fast-forwards it when the checkout is on that branch with no local changes;
    otherwise the base is only fetched (`refs/waw/base/<branch>`). The button shows the state (*fetching the PR…*,
    *PR at abc1234 · main updated*); **Fetch again**, **Disconnect** (confirmed; the checkout is untouched). The PR
    is fetched from the checkout's remote that points at the GitHub repository, else from `https://github.com/<repo>.git`.
  - **Summarize key changes** (in the same ⎇ box): a **day**, **week**, **month**, **quarter** or **year** (ending
    today or on a chosen date), with an optional focus (e.g. *XPU*). The server reads the checkout's git log of the
    default branch for that window (brought up to date first when *Update* is on) — commits, subjects, files
    changed per area — and starts a **chat** in the repository's agent wiki with it; the agent groups the key
    changes by area (features and APIs, behaviour changes, performance, deprecations, notable fixes, build/CI),
    cites PRs/commits and can read any commit in the checkout. Continue the chat, or **Distill** it into a wiki page.
  - **@-mentions**: in every box that posts to GitHub (review comments, replies, file comments, the conversation,
    the review summary) typing `@` lists people — the PR's author, reviewers, requested reviewers, contributors and
    commenters first, then the repository's users matching what you type; ↑/↓ choose, Enter or Tab inserts, Esc
    closes the list.
  - **Ask agent** on a file's header asks about all of that file's changes (its diff goes with the question);
    the same box can instead add a review comment on the whole file.

#### Request an agent review and verify findings

  - **Agent review**: opens the review sheet. Its question is prefilled (edit it to focus the review) and its
    **Agent** button shows your *Pull request reviews* preferences of the PR's wiki: choose another agent, model,
    level or an agent system (a team, Agent Studio → Teams) and instructions for this review only, or keep the
    change as a default. **Start review** has the agent review the whole PR in a session of its own; the banner
    while it runs and after it names what it ran with (a team's review runs as a run of the team, its comments and
    findings arrive the same way).
    Its line comments appear in **Files** at their lines as **Agent suggestions** — nothing goes to GitHub. For
    each choose **Apply** (published with your review), **Undecided** or **Discard** (not published, dropped when
    the review is submitted), edit it, or **Discuss with agent…** to ask about it first. Comments on lines outside
    the diff become comments on the file. The diff in the agent's prompt carries line numbers so its comments
    land on the right lines. A new Agent review **replaces** your earlier undecided suggestions (the ones you
    did not apply, discard or edit), except a comment on a finding that is still open and got no new comment.
    **Delete agent comments** (in Files, and on the banner after a review) removes this PR's agent comments in
    the app: the undecided ones, or all of them (applied and edited too). To do it for several PRs, select them in
    the review queue and click **Delete agent comments** in the bar. Nothing on GitHub changes, and deleted
    comments do not count as rejected suggestions in review learning.
  - **Agent findings (evidence-linked).** Besides line comments, an agent review reports *findings* for the
    reviewed commit. Each agent comment reports one finding and reads like a reviewer's note; the action and how
    certain the agent is are shown beside it (not posted). **Comment style** in the PR tab's header switches how all
    agent comments read and are published — Default, Conversational, Concise, Friendly, Detailed or Structured
    (action · status, steps, what to check); each comment's **Style** menu overrides it for that comment. **✎** next to it edits the styles themselves:
    rename them, change what each means (the instruction the agent follows), add or remove styles; the next agent
    review writes them. A style no comment has text in yet is shown but can't be chosen (comments from before
    comment styles have only the Default text, marked *older comments: Default only*; the next Agent review writes
    the others). The **Default** row is how `main` asks the agent to word a comment; change it, or use
    **As on main** to go back. Default gives the agent the same instructions as `main`, but an evidence review
    still writes fewer comments than `main` (one per finding; smaller points are often left out), and they can read a
    little more like questions. Comments
    you edited keep your text. A finding with no diff line to comment on becomes a **general
    comment** in the **Overview** (above the conversation); applied general comments are published in your
    review's summary. **Details** on a comment opens a window on its finding; **Agent findings (N)** in the PR
    tab's header opens the same window with all of them (Esc or × closes it). Each finding is one
    sentence, its recommended action (**Block merge**, **Verify before merge** — with what to check and what would
    change the recommendation — or **Optional improvement**) and how certain it is: **Observed** (seen in code,
    a spec or a run, with evidence), **Inferred** (reasoned from observed facts) or **Needs verification**. A
    finding is never shown as more certain than its weakest step, and a claim the agent marked observed without
    evidence you can open is shown as *Needs verification* (the round's *corrections* list what the app changed).
    Click a step (or the summary of a one-step finding) to open the **evidence panel** on the right: the cited
    lines of each labeled snippet at the cited commit, highlighted with 5 lines around them (**Show more
    context**), fetched only then; **← / →** (or the buttons) go through all the finding's snippets across
    files, **Esc** closes it and puts you back where you were. On a narrow screen it covers the page; tap
    outside to close. A finding about an external API shows its contract path — *code call → combination → the
    clause's conclusion* — as **Violation** only when a cited clause of a named spec version explicitly
    prohibits it; when a value at the boundary is unknown it says **Mapping needs verification**, when the clause
    or version is unclear **Clause needs confirmation**. **Ask about this finding…** starts a discussion that
    names the PR, the reviewed commit, the finding and the step you last opened.
  - **Review rounds.** Each agent review with findings is a round (R1, R2, …) pinned to the commit it reviewed.
    After the PR changes, the next round shows which findings are *new*, *resolved* (only with evidence or an
    argument for that commit) and *changed* (with what they were); open findings it did not mention stay under
    *Outstanding from earlier rounds*, still pointing at their revision. When the PR head moved past the round
    shown, a banner says so. A revision that no longer exists (force push) gives an error in the panel; the
    finding stays readable.
  - **Implementation handoff.** A PR Development turn that changes code (and **Write handoff**, kind `handoff`)
    asks the agent for a handoff: what changed, the key dependencies and their contracts, what it proved with
    evidence and what it did not verify. It is attached to the next commit you make from the app (the commit
    result says if the commit holds something else than the agent described) and the review of that commit gets
    it; the reviewer re-checks it at the reviewed commit rather than trusting it.

#### Teach the agent your review criteria

  - **The agent learns from your reviews.** Each suggestion shows its severity (*blocker*, *major*, *minor*,
    *nit*) and kind. What you do with it is what the agent learns from: **Apply** it as written, edit it first
    (*edited ▸* shows what the agent wrote), or **Discard** it and click why — *Wrong*, *Nitpick*, *Not
    important*, *Already discussed*, *Out of scope*, *Other*. Comments you write yourself on a PR the agent
    reviewed, and those other reviewers start later where it said nothing, are points it missed. After you
    publish, the model reads these cases and proposes **lessons**; the ⚙ in Reviews shows how many wait for you.
    In **⚙ → Agent learning** accept, edit or reject each (a lesson recent reviews disagree with is flagged,
    never switched off by itself), see its evidence, turn lessons off, or add
    your own for one repository (`owner/name`) or all (`*`). **Remember…** on any comment (a suggestion, yours,
    a reviewer's thread) makes a lesson from it at once — *Draft it for me* lets the model word it — for this
    repository or every one, optionally only for files matching globs (e.g. `aten/*`). The next **Agent
    review** gets the active lessons that fit the PR, a few examples from the repository and its track record
    there (what you kept per severity, once there are 10 suggestions in 90 days), and checks each comment
    against them; the banner lists the lessons it used. The examples are only what *you* did (suggestions you
    applied, edited or discarded, your own comments); other reviewers' comments never go into a review prompt
    as they are — anyone can comment on a public repository — they only reach the model that proposes lessons,
    and nothing from them is used before you accept a lesson. **Rejected** lessons: the same text is never
    proposed again; the model is also told not to propose the idea again in other words, which usually but not
    always works (reject it again, or delete it to allow it once more). Settings: use the lessons or not, learn after each
    review or only with *Learn now*, learn from other reviewers, and the model: the app's agent (default; your
    *Review learning* preferences) or the Repo Insights model endpoint (your comments are then sent there). **Agent**
    next to *Learn now* and *Draft it for me* changes the agent for that one run; a different agent drops the
    settings' model and level. The learning state and the draft say what they ran with ("the Repo Insights model
    endpoint" for the endpoint).
  - **Enforcing a lesson.** Some lessons are better checked by a tool than reminded in every review. Each
    lesson has a kind: **Contextual** (a review prompt — needs judgement), **Deterministic** (a lint rule),
    **Behavioural** (a test) or **Structural** (a CI check). Learning *suggests* the kind ("Suggested
    enforcement:"); you decide. Change it before you accept, or accept as suggested — accepting decides it.
    Lessons from before kinds, and lessons you added without one, are contextual and marked as not reviewed:
    **Confirm kind** keeps it, or pick another. For such a lesson, learning may later suggest another kind; it
    says so: **Use it** or **Keep** the current one. Once you decided a kind (by choosing it, confirming it or
    accepting the lesson), learning no longer suggests one. An active lesson of another kind than contextual is
    a **candidate** for a check (a check lives in one repository: a lesson for every repository asks for one
    first). **Draft the check** asks the model, read-only, for a draft: the repository's existing linters,
    tests and CI it found, the proposed rule, test or check code, positive and negative examples, and how to
    validate it. Nothing is changed or published. Use **Copy as agent task**, or **Hand off to PR
    Development…** and pick a workspace (the one of the lesson's repository is chosen): the workspace opens with
    its agent panel shown, and the task — warning first, a pull request for your review, never merged or made
    blocking by the agent — goes into its message box as a new task for the whole workspace (no thread to
    continue, no editor files attached, kind *Implement*). This stays so (through folding the panel,
    reopening the workspace or a reload) until you send it or pick another task or files yourself. If the box
    already holds text or inputs you have not sent, you are asked first: add the task below the text
    (keeping or dropping the inputs), keep the inputs with it, replace it all, or cancel (nothing changes).
    Nothing is sent until you press Send.
    After the check runs in the repository, **Verified as warning…** records it with evidence — say how you
    verified it: a PR or CI run link, or a note (required). Record **False positives…** (the total so far; 0
    once fixed) as you see them. Only a warning without false positives can be recorded as **Verified as
    blocking…**; a blocking lesson is left out of the agent's review prompts, since the check covers it.
    Reporting false positives of a blocking check sets it back to a warning (and into the prompts again).
    **Reset** goes back to a candidate, dropping the draft and the evidence. While a verified check enforces a
    lesson, its kind, text, status and deletion are locked: reset first. These states are only what *you*
    recorded: the app does not run, watch or verify the check, so the lesson's real enforcement is whatever the
    repository's linter, tests or CI do. An edit, a kind or status change or an enforcement step made on an
    outdated view (another tab changed the lesson) is refused, and the lesson is shown as it is now; an open
    evidence or false-positives form closes then, so you record again on what the lesson is now. **Delete** is
    not checked that way: it removes the lesson as it is (unless a verified check enforces it).
  - **Review skills.** Every agent review also gets the skills (`<skill>/SKILL.md`) of the repository's connected
    local checkout, its wiki and the repository's reference folders (or those ticked in the PR tab's skills chip,
    see [Skills of a chat](#skills-of-a-chat)): its prompt lists each name and description,
    and the agent reads the SKILL.md that matches. **⚙ → Skills** lists them for a repository — those about reviews
    first, *Show all* for the rest — and **Edit** opens one: **Save** (Ctrl+S) is refused if the file changed on
    disk since it was read (**Reload from disk** reads it again), and keeps the `---` header with `name:` and
    `description:`, by which the agent chooses. Skills are read anew for every review, so the next one uses the
    saved text; the list shows what it will get (a name defined twice: the first wins). A skill of the local
    checkout is tracked by that repository's git: editing it makes the checkout dirty (the app then stops
    fast-forwarding it), so copy it into the wiki's `.claude/skills` under another name instead.

#### Submit a review to GitHub

  - **Finish review (n)** (n = your pending comments plus applied suggestions): an optional summary and *Comment* / *Approve* / *Request changes*, then **Submit**
    publishes everything to GitHub as one review, as the server's `gh` account (shown in the box). If GitHub
    refuses (e.g. the PR changed and a line no longer exists), nothing is left half-published on GitHub and the
    pending comments are kept. A pending review you started on github.com is submitted together with yours.
  - The agent also reads what reviewers said (conversation and threads) when you ask about the PR.
  - Line numbers are those of the old / new file, like on GitHub (also in the wiki diff), in fixed columns that
    never wrap; code lines are 20 px like on GitHub. Side by side, a comment sits under its own half.
  - **Waiting for the author: n Copilot must-fix comments unresolved** (under the title) when Copilot's must-fix
    comments are not resolved yet (see *Waiting for the author (Copilot)* above), with a link to each thread.
  - **Ask about this PR** asks about the whole pull request. Answers and follow-ups are in the discussions
    panel, like for documents, and the PR appears in *Recent*.
  - The agent works in a **wiki of your choice per repository** (asked the first time you open one of its PRs;
    change it with *Agent wiki* in the PR tab), so it can use your notes; it gets the PR's description and diff
    and is told never to comment on, approve or push to the PR. **+ folders** next to it adds **reference
    folders** for that repository's PRs (e.g. a checkout of the repository): absolute server paths the agent is
    told to read. A wiki folder has its own (**⧉** on the folder in the file tree), used for its documents.
- **↻** reloads from GitHub. The list is kept for 2 minutes and refreshed in the background, so it opens at once;
  a full fetch of ~80 PRs takes about 30 s. The last list is also saved on the server: after a restart it shows at
  once (*refreshing…*) while a new one loads.
- PRs in organizations that require **SAML single sign-on** are counted but hidden until you authorize the
  `gh` token for that organization (the note in the panel says how).
- When GitHub's API quota runs low, a note above the list (and in Repo Insights) says so — *GitHub: slowed down*,
  *waiting for the rate limit*, *resuming* or *not working* — and when work goes on; hover it for what is waiting.
  How the app spends its quota: [GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md).

### Monitors (saved GitHub searches)

> **Example: Follow incoming bugs.** In **Monitors → Add a rule…**, enter your repository and `is:open is:issue label:bug`. Name it `Open bugs`. Open the rule today and again after someone comments on a matching issue. Look for the **updated** marker.

**Monitors** (next to **Review queue** at the top of the Reviews sidebar) follows pull requests and issues of a
repository that match a rule of yours, independent of the review queue, its badge and Deferred. **＋ Add a rule…**:
the repository (`owner/repository`), a GitHub search (`is:open label:bug -author:@me`; add `is:pr` or `is:issue` for
one kind) and an optional name. Rules are grouped by repository; click one to list what it matches (the most
recently updated first). Items new or updated since you last opened the rule are marked **new** / **updated**, and
their count shows on the rule and on the **Monitors** tab. A PR opens as a tab here, an issue on GitHub. **✎** edits a
rule, **×** deletes it, **↻** refreshes every rule.

## Engineering

Open **Engineering** as the local owner. Start with a trusted checkout and a single issue. The
[Engineering design](ENGINEERING.md) describes the full lifecycle and automation policies.

**Before you start.** Engineering opens only when you are [signed in with GitHub](#signing-in) as the
server's owner; an access token alone is refused. The server's `gh` CLI must be logged in, and the
checkout needs a Git remote for the repository you connect. Teams live in Agent Studio projects, in
any of its workspaces: open [Agent Studio](#agent-studio-design-run-and-debug-typed-agent-workflows) once
and create a project in the workspace you want to use. A team that calls a model also needs
**Live model calls** switched on under **Runs & history → Launch** in Studio. Engineering checks that QA left the checkout unchanged the way Git
sees it, so a clean filter configured in the checkout can hide a change: use a checkout whose Git
configuration you trust. If you copy the server's state directory to run a second installation on the same
checkout, see [ENGINEERING_GITHUB.md](ENGINEERING_GITHUB.md) first.

> **Example: Fix one issue.** Select a bug with clear reproduction steps. Ask the team to add a failing
> regression test, implement the fix and independently verify the commit. Inspect the evidence before
> publishing a draft pull request.

**Connect and plan.** In **Repositories**, enter the GitHub name (`owner/repository`), absolute path to
an existing local checkout and base branch. Sync issues, then open **Backlog**. A sync reads every open
issue with its comments, 50 issues per GitHub request, and gives up after 5 minutes. A large repository
can take a minute or more. You can also create a
local task with a title and description. Include reproduction steps, the expected outcome and any
required test commands. Avoid putting secrets in the task or repository settings.

**Suggest triage.** Select up to 40 related items in one repository. Review the confirmation before
sending issue content to the configured agent. A live turn may incur charges. Descriptions can be
shortened. Inspect each suggestion, especially dependencies and shared conflict keys, before applying
it. For example, make a UI change depend on its API change if the API must land first. Give two schema
changes the same conflict key if either can go first but they must not run together. A possible duplicate
is a hint for you to investigate; applying a suggestion never closes the issue. You can also set these
yourself: expand an item in **Backlog**, choose its priority, add the items that **Must land first** and
its **Conflict keys**, then **Save triage**.

**Choose a team.** In **Teams**, pick a saved Task Force for each repository: its **Studio workspace**
(offered when Studio has more than one), **Project** and **Team**, then **Use this team**. A team chosen
before workspaces could be picked stays in the configured workspace (**Personal** unless set otherwise).
Only Task Forces that implement and then verify with separate engineer and QA pools are listed
([requirements](ENGINEERING_TEAMS.md)); **Open in Studio** changes roles, models or workflows. If the
workspace has none, **Create a ready-made team** in it: select the **Studio project**, an optional
**Team name** and the **Team type**, then **Create and use team**. A **Rehearsal (simulated)** team produces canned
replies and changes no code, so its runs cannot reach a verified commit or a pull request. Use it to see
how work is queued and dispatched. A **Live** team needs a **Provider**; it calls that provider and may
incur charges. Its **Model** menu lists the provider's models. Keep **Provider default**, pick one, or
choose **Other…** and type a **Model ID**. If the list can't be loaded, the default and **Other…** are
still offered. When the provider lists reasoning levels, the **Reasoning level** menu offers those of the
chosen model (or of the provider default): keep **Default**, which names the provider's default level when
it reports one, or pick a level for both the engineer and QA. Choosing another provider, or a model without
the picked level, sets it back to **Default**. **Time limit per call** is how many seconds each engineer or
QA call may take, from 10 to 3500 (default 3500, enough for a long change); the button stays off while the
value is outside that range. A step waits for its call and one re-ask, so a slow but working call is kept;
only a step that takes longer is retried. Each team is listed with its project (and its workspace, when
there are several) and either its provider or **Rehearsal (simulated)**. Changing a repository's team or
workspace, checkout, base branch or setup affects queued and future missions; running missions keep what
they started with, including their workspace, and a mission's **Open in Studio** opens the workspace it
runs in.

**Run work.** In **Backlog**, **Queue** one item, or tick several and use **Queue N**, **Hold N** or
**Priority**. After a bulk action Engineering says how many items were queued, released from a hold and
accepted as merged, and lists each item it skipped with the reason. Queued items start by priority within
the repository's **At once** limit. An item waits
while a prerequisite has not merged or another unlanded item shares one of its conflict keys; the reason
is shown on the item. Each attempt works in its own worktree, so your checkout stays untouched. **Hold**
keeps an item out of the queue. Removing a repository deletes its Engineering settings, backlog and
history only; the checkout, issues and pull requests stay.

**Follow a mission.** **Missions** shows each item's status, branch, commit, **Attempt history** and the
**Evidence** of the independent verification. The evidence is the QA worker's own report of the checks
it ran on that commit; Engineering checks the report's form and that the QA checkout still matches the
commit, not that the commands ran. The commit shown is always the last verified one; **Attempt history**
says who authorized each attempt (you or an automation policy) and lists a failed revision's
**Unverified candidate** separately. A failed item gives its reason and **Attempts remaining**; **Retry** starts the next attempt until
**Attempts per item** is used up. Only the actions that would do something for the item's current state
are shown: a queued item has no **Queue**, a held one no **Hold**, and **Refresh** appears only when there
is a pull request, a launch or a publication to read. **Refresh usage** reads the tokens measured so far. A
value shown as unknown was not measured; it is never counted as zero.

**Publish and merge.** A verified change waits in **Pull Requests** under **Ready to publish**.
**Publish** pushes the verified commit to its own branch and opens a draft pull request linking the
issue. The confirmation shows the title, description and verification evidence that go into the pull
request; for a local task this is the first time its text reaches GitHub. **Mark ready for review** takes
the pull request out of draft. **Refresh** reads CI, approval and review feedback from GitHub.
**Request revision** sends your instructions into a new attempt. The form starts empty: the reviewer's
feedback is shown under **Latest feedback**, and you copy what you want sent. Until the attempt starts, the item shows your
text under **Pending revision instructions**, kept apart from GitHub's feedback and kept through a
**Refresh**, a hold or a failed read; the item then shows
**Verified revision awaiting publication**, and **Publish** updates the same pull request. Updating can
replace an edited title and body and returns the pull request to draft. **Merge** is offered when the
pull request is open, its head is the verified commit, CI passed and no feedback is unresolved; under
the **Fully automated** policy it also needs a current approval of the verified commit. The
confirmation names the branch the pull request targets on GitHub. A repository without CI checks cannot
be merged from here. If GitHub queues the merge, the item shows **Merge pending**; use **Refresh** to see
whether GitHub has merged it.

> **Example: A reviewer asks for a change.** Refresh the pull request, open **Request revision**, write or
> paste the change you want and **Send revision**. When the item is verified again, **Publish** updates the pull
> request. The earlier approval no longer counts, because the commit changed.

**When something stops.** Engineering holds an item instead of guessing, and the item says why. A hold is
lifted only by you: whatever a **Refresh** or **Abandon** finds, the item stays held until you release it.
A confirmation shows the GitHub evidence it is based on: the pull request with its state, head, base and
link, or **No PR found.**, and the branch on GitHub as **branch head** with its commit, **branch absent** or
**branch not checked**. If GitHub changed after the item was last read, nothing is done and the item says
**Nothing changed yet.** with its current status; look again and confirm the new evidence. A held merge
offers **Release to accept merge**.

| What you see | What to do |
| --- | --- |
| A publish, mark-ready or merge whose outcome is unknown (a timeout, a restart) | Look at the pull request on GitHub, then **Refresh**. Engineering reads what GitHub has and continues from there; it sends nothing again until then. |
| A first publication may have reached GitHub and its pull request is not identified | The item accepts only **Refresh** and **Abandon** until the pull request is found or known to be absent. If several pull requests match the branch, or the one that matches no longer carries the item's marker, the item lists them with the marker it expects. Inspect them on GitHub, then either choose **Use #… for Refresh** on the one that is yours (restore the marker in its description first if it was removed), or choose **Abandon** twice to detach them all: the first shows what was found, the second confirms if nothing changed. Detaching changes nothing on GitHub and records the pull requests in the attempt history. |
| After an interrupted publication, **Refresh** found the branch on GitHub but no pull request | The push arrived and the pull request was not created. Inspect the branch on GitHub. **Release** and **Publish** are not offered while the branch is there alone: delete it on GitHub and **Refresh** to publish again, or choose **Abandon** twice to give the work up; the second confirms if the branch has not changed. |
| After an interrupted publication, **Refresh** found neither the branch nor a pull request | Nothing reached GitHub. **Release** returns the item to verified and **Publish** sends it again, or **Request revision** changes the work first. **Abandon** checks GitHub once more first. |
| After an interrupted publication, **Refresh** found the pull request, and it differs from what was sent | The item says the publication is incomplete and what differs. Inspect the pull request on GitHub. **Release** returns the item to verified and **Publish** completes it; or close the pull request on GitHub, **Refresh** and **Abandon**. |
| A publish was refused before anything was sent | The item is held with the reason. Correct the problem, then **Release** and **Publish** again. If the branch name is taken by an older pull request, **Queue** starts a fresh attempt on a new branch. |
| A verified merge was found while the item was on hold | **Release** checks GitHub again and accepts the merge if nothing changed; otherwise the item stays held and shows what is different. Items that depend on it wait until the merge is accepted. If the item says the description was changed on GitHub, the merged commit is still the verified one: look at the edited title and body, then **Release**. |
| The pull request's head is not the published commit | Someone else pushed to the branch. Inspect it on GitHub before continuing. |
| The pull request targets another branch than the work was verified for | Restore its base on GitHub, then **Refresh**. |
| The verified commit, the published commit and the pull request's head do not match | **Refresh**. **Mark ready for review** and **Merge** are refused until all three are the same commit. |
| The pull request was closed without merging | Reopen it on GitHub and **Refresh**, or choose **Abandon**. Abandoning checks GitHub once more, then forgets the branch and pull request here and keeps the attempt history, including the abandoned pull request; the next **Queue** starts over with a new branch. If the check finds something new, nothing is abandoned and the item shows what was found. For a changed head, or a merge at a commit that is not the verified one, inspect it and choose **Abandon** again to confirm. For a merge at the verified commit, **Release** accepts it instead. For a reopened pull request, **Refresh** and continue, or close it again first. Until then the item keeps its conflict keys, and it does not satisfy items that depend on it. |
| The pull request was merged at a commit that is not the verified one | Inspect the merge on GitHub. The item is held and does not satisfy items that depend on it. **Abandon** releases its conflict keys; it does not undo the merge. |
| Verified or failed work that was never published and that you no longer want, including an item that has used all its attempts | **Abandon**. Engineering forgets the result and its branch and releases the conflict keys; nothing is deleted from the checkout or GitHub. If a publication may have started, it checks GitHub first and keeps any pull request it finds. The attempts stay counted. |
| The verified base is unknown | **Queue** the item for a fresh verification. |
| The remote base branch cannot be fetched, or the team is unavailable | Fix the cause and queue the item again. No attempt was used. |
| A launch could not be confirmed in Agent Studio | The item stays running and keeps its slot. Inspect the mission in Studio, then **Refresh** to recover the same attempt. **Release launch** gives up that launch only if Studio confirms it has no mission for it: the item is held, the attempt stays counted and **Retry** starts the next one. If automatic recovery has stopped, the item says so; **Refresh** and **Release launch** still work. If the item says the launch attempt cannot be established, neither is offered: its record is damaged and has to be repaired outside Engineering. |
| Review feedback is too long to send to the team | Open **Request revision** and send your own shorter instructions, or have the feedback shortened on GitHub, then **Refresh** and **Release**. When some feedback was left out, the item says how many observations and links to the pull request. GitHub feedback chosen for an attempt that Agent Studio never received is chosen again for the next automatic revision. Instructions you type into **Request revision** are sent as they are and do not mark GitHub feedback as handled. |
| The issue was closed, locked or moved on GitHub | Reopen, unlock or restore it on GitHub, then **Sync issues** in **Repositories**. Queueing it yourself does not override this. |
| The issue lost its eligible label | Automatic work on it stops. Queue it yourself if it should still run. |
| **Engineering recovery failed. Scheduling and changes are disabled until restart.** | At startup Engineering could not finish restoring interrupted work. Everything stays readable, but nothing runs and every button that changes something is disabled, here and in the rest of Engineering; the rest of the app keeps working. Check the server log, fix the cause and restart the server. |
| The checkout was moved or deleted while work is outstanding | In **Repositories**, choose **Replace checkout** and enter the path of another checkout of the same GitHub repository. Engineering switches only if that checkout contains every commit the outstanding work needs, with their history; deepen a shallow clone first. Running missions must finish first, and a launch that could not be confirmed must be recovered or released; then **Validate and replace** is enabled. |

While a repository has running or unlanded work, its checkout and base branch are locked: land or
abandon that work first, or use **Replace checkout** to point at another checkout of the same
repository. The setup command can always be changed and applies to later missions.

**Automation.** Each repository has a **Policy**. Every policy includes the previous ones:

| Policy | What runs without you |
| --- | --- |
| **Manual** | Nothing. |
| **Assisted** (default) | Pull request status is refreshed. |
| **Autonomous development** | Also publishes verified work as a draft pull request and updates it after a verified revision. |
| **Autonomous maintenance** | Also queues eligible backlog issues, retries failed runs and revises for CI or review feedback, within the attempt limit. |
| **Fully automated** | Also merges with a current approval and passing checks, under GitHub's protection rules. |

**Eligible labels** limits which issues the last two policies take from the backlog (empty: every open
issue). A local task is never started from the backlog automatically, but once you have queued it, those
policies retry and revise it like an issue. **Token limit per issue** stops new attempts once an issue
has used that many tokens across all attempts (0: no limit). With a limit, an issue whose usage cannot
be measured is held, for example after an interrupted model call; clear the limit to allow another attempt. Dollar
costs are not recorded yet: cost shows as unknown once work has run, and it cannot be limited.
**Pause** stops new dispatches while running work continues. **Sync issues on a schedule** only reads
issues. Engineering asks you to confirm any change that lets more run or be spent without you: a wider
policy, more or no labels, more attempts, a higher or removed token limit. Start with **Manual** or
**Assisted**, one repository and one item, and widen the policy after you have reviewed a result.

**Analytics** counts items by status and repository, how many reach merge, attempts per merge, and the
measured tokens and cost.

## PR Development

Work on a branch in an isolated workspace, test changes and prepare a pull request.

> **Example: Investigate a failing PR.** Paste its GitHub URL into **Discuss a PR** and open the associated workspace. Choose **Ask** and enter “Which changed function could explain the failing checkout test?” Use the cited files to start your review.

![The price check branch open in PR Development with the editor and agent panel visible](guide/images/editor.png)

Next to reading (Files) and reviewing (Reviews), **PR Development** (the `</>` icon of the activity bar) is where you
write code with the agent — a new pull request, or changes to an existing one. Each piece of work is a
**development workspace**:

- its own **Git worktree** created by the app (`git worktree add`): your checkout is never switched, reset or
  committed to; several workspaces of one repository work side by side;
- an **editor** in the page — the built-in VS Code-like **web editor** (default) or **VS Code** (code-server) —
  with the worktree and the reference wiki (read-only);
- the **agent**, working in the worktree, with a whole **wiki folder as its reference**;
- **Build & test**, **Changes** (commit, push) and **Pull request** below the editor.
- **«** in the list of workspaces folds it (**»** at the start of the workspace's toolbar shows it again); **»** in the
  agent panel folds it (the **Agent** strip at the right edge, or **Agent** in the toolbar, shows it again).

### Creating one

> **Example: Isolate a price fix.** Choose **New development workspace → New branch**. Enter `feature/price-check`, select your server checkout and a reference wiki, then choose **Create**. Verify the branch name above the editor before making changes.

![New branch setup with the checkout and reference wiki selected](guide/images/new-branch.png)

**Discuss a PR** in the PR Development sidebar accepts `owner/repo#123` or a GitHub PR URL. Open its existing
workspace (choose one if there are several), or complete the prefilled workspace setup. The agent opens on a new
project-wide task labelled with the PR. Use **Ask** for a question, **Address review comments** to work through
feedback, or **Rebase PR** to request a local rebase onto the PR’s latest base. Type your instruction and send it.
Rebase leaves publishing to you: inspect the result before pushing.

**🔍 Search pull requests and issues on GitHub…** below it is the search of the Reviews sidebar (GitHub's search
syntax, `owner/repo#123`, a PR or issue link; *PRs and issues* / *Pull requests* / *Issues*; *Open* / *Closed /
merged* / *All*), shown when you are signed in with GitHub as the server's `gh` account. Click a **pull request** to
open its workspace, or the prefilled setup when it has none (*workspace* marks one that has); **💬** on its row does
the same and then opens the agent panel on a new task about it, like **Discuss a PR**. Click an **issue** to open it
in a tab (description, comments, **Analyze root cause**); the search stays in the sidebar.

**+** (or *New development workspace*) asks:

- **Runs on** — this server, or a machine of the **Machines** view (editor, agent, builds and tests then run
  there; the wiki is copied there read-only).
- **Work on** — *New branch* (name, optional base, the GitHub repository for the PR — detected from `origin`) or an
  *Existing pull request* (`owner/repo#123` or its URL; its head is fetched and checked out on the local branch
  `waw/pr-123`; pushes go back to the PR's branch, also on a fork when it allows edits by maintainers). **Open in
  Development** in a PR tab fills this in. Or a *Local folder*: a Git checkout or any folder, used **as it is** — no
  worktree of its own, so its files and branch change (optionally a branch to create there right away; a folder not
  in a Git repository is made one with `git init` unless you untick it). Archiving never deletes that folder.
  Or *View code*: read the code of the main branch (or any branch, tag or commit you give) with no pull request
  and no new branch — a worktree of its own, detached at the remote's default branch, fetched first so it is
  current (the toolbar shows ⎇ *viewing origin/main*). When you want to change something, the branch chip creates a
  branch from there.
- **My pull requests** — at the top of the sidebar, above the workspaces: your pull requests (author: the server's `gh`
  login), **grouped by repository**, each group showing its local folder (📁 path · current branch). The groups are
  the repositories you develop here plus any you add — by name (`owner/repo`, **Add**) or from a local checkout
  (**Folder…**; × removes an added one); each folds on its own; *open* or *all*; ↻ refreshes; CI dot, draft, review
  state. Click one to open
  it: its workspace if it already has one; otherwise, when the repository is connected to a local folder (a *Local
  folder* workspace, or a known checkout of it — after a confirmation), that folder **switches to the PR's branch**
  — no clone, no extra worktree; otherwise the setup dialog, prefilled. **💬** (hover a PR) does the same and then
  unfolds the agent panel on a new task about that PR, with **Ask** selected — the same as **Discuss a PR**, so you
  can type "rebase this PR" or "address the review comments" right away. In a new-branch worktree of the same
  repository, **Check out here** does the same in that worktree. The PR's head is on its branch, compared with its
  base; **Push** updates the PR. **Close** (hover a PR in the list) or **Close pull request…** in the workspace's
  *Pull request* tab closes it on GitHub, with an optional comment; **Reopen** brings it back. The branch and your
  workspaces stay. **×** (hover) only **removes a PR from this list** — nothing changes on GitHub; "N removed from
  this list · show" in its group shows them again with **Restore** (kept per browser).
- **Removing a workspace** — × on a workspace in the list (hover), or ⋯ in its toolbar, asks how:
  **Remove from the list** archives it (the editor stops; its folder or worktree, branch and conversation stay; ⋯
  then offers to delete an app-made worktree), or **Clear everything locally** deletes everything it has on this
  machine — terminals, build / test runs and logs, the conversation with the agent, its settings and, for an
  app-made worktree, the worktree and its local branch (uncommitted and unpushed work is lost). A folder opened
  directly is never deleted. Nothing changes on GitHub either way; the agents' own sessions stay. Switching that checkout to another branch leaves the PR (the toolbar's #N goes).
- **Branches** — the branch chip in the workspace's toolbar (⎇ name ▾) creates a branch from the current one
  (uncommitted changes go along) or switches to another; in a folder opened directly, a new branch is compared with
  the one it was created from. A branch switched outside the app (a terminal) is followed. A pull request's
  workspace keeps the PR's branch.
- **Source** — **A checkout there**: your clone on that host (for a PR, the repository's connected local checkout is
  offered; **Browse…** lists that host's folders, also on a machine). **Clone from a URL**: the app clones the
  repository once (`<state folder>/dev/src/<owner>-<repo>` here, `<work folder>/src/<owner>-<repo>` on a machine) and
  adds the worktree to it; later workspaces of that repository there reuse the clone and fetch it first. For a PR the
  URL defaults to `https://github.com/<owner>/<repo>.git`. The clone uses the machine's forwarded proxy, never asks
  for a password (use a URL that needs none, or ssh keys on that machine).
- **Reference wiki** — a folder of this window; the agent reads the whole folder.
- Optional: name, Python interpreter (a virtual environment's `python`), `compile_commands.json` folder, build and
  test commands. Later, in the workspace's **Settings**: **C/C++ include folders** — one per line, absolute or
  relative to the worktree (`-I` and `# comments` allowed; **Browse…** picks a folder and adds it, relative when it is inside the worktree) — added to clangd's flags in the web editor (also when
  there is a `compile_commands.json`) and as fallback flags in VS Code; clangd restarts with them when you save. Defaults are detected: CMake (`cmake … -DCMAKE_EXPORT_COMPILE_COMMANDS=ON`, `ctest`), Make, and
  Python projects (`pytest`).

### The editor

> **Example: Inspect a helper.** In the **Web editor**, open `lib.py` from the explorer and locate `add`. Open its test file in another tab. Switch between the two to compare the implementation with the expected return value.

![The explorer highlights lib.py and the Web editor shows the add function](guide/images/editor.png)

Each workspace has one of two editors (switch with the **Web editor / VS Code** menu in its toolbar):

**Web editor** (default) — a VS Code-like workbench in the page, nothing to install in the browser:

- **Explorer** (the worktree, plus the reference wiki read-only; Git changes coloured; new file / folder, rename,
  delete, and **±** — the changes (diff) of that file or folder — on hover; ± in its header: all changes), **Search** across the worktree or the wiki (`Ctrl+Shift+F`; match case, regex, file filter),
  **Problems** (`Ctrl+Shift+M`), editor **tabs** (● = unsaved; middle-click closes; reopened after a reload),
  **Go to file** (`Ctrl+P`), the command palette (`F1`), and a status bar (branch, errors/warnings, cursor,
  language, language server).
- The editor is Monaco, VS Code's own editor: multi-cursor, find/replace, folding, minimap, sticky scroll, bracket
  pairs.
- **Language intelligence** comes from real language servers started on the workspace's host in the worktree:
  **clangd** for C/C++ (uses the workspace's `compile_commands.json` folder) and **basedpyright / pyright / pylsp**
  for Python (also found next to the workspace's Python interpreter). Completion, hover, signature help, go to
  definition / declaration / type / implementation (`F12`, also into other files), references (`Shift+F12`),
  rename (`F2`), outline (`Ctrl+Shift+O`), format, quick fixes (`Ctrl+.`) and diagnostics. The status-bar item shows
  the server's state; click it to restart. If the connection drops (1006), the editor retries for the active file
  and reconnects when you return or come back online. Unsaved edits stay in the editor. When no server is installed
  it says what to install.
- **Tab menu**: right-click a file tab for **Close**, **Close Others**, **Close to the Left / Right**, **Close
  Saved**, **Close All** and **Copy Path** (one question when unsaved files would close), like the wiki reader's tabs
  — also in Local files.
- **Back / forward**: `Alt+←` goes back to where you were before a jump — another file, go to definition or
  references, a search hit, a problem, a jump far in the same file — and `Alt+→` forward again (also **← →** at the
  left of the status bar).
- **Blame the current line**: **Blame** in the status bar, `Ctrl+Alt+B` or right-click → *Git: Blame Current Line*
  shows the author, date and commit of the cursor's line at its end (hover the line for the whole commit message),
  computed on the workspace's host with your unsaved edits taken into account. Offered for files in a Git
  repository: the worktree, and the reference wiki when it is a checkout.
- **UML class diagram**: right-click a class name → *Show UML Class Diagram* (or `F1`). It shows the class with its
  members (+ public, # protected, − private), its **parent classes** above (several levels), the classes that
  **derive from it** below and the classes or files that **use it** on the right (dashed, with the number of uses).
  The class shows as soon as it is found; its parents, derived classes and users are added as each search finishes
  (⏳ in the title bar while some are still loading). **⊕** on a class (or a double-click) **expands it in the same
  diagram** — its members, parents, derived classes and users are added — and **⊕ Expand all** does it for every
  class shown; **Reset** goes back to the first class. **Drag a box** to move it — its arrows follow; **Tidy up** puts
  the moved boxes back where the diagram placed them. **Test classes are left out by default** — classes and
  files in test folders (`test/`, `tests/`, `testing/` …), test files (`test_*.py`, `*_test.cc`, `*.spec.ts` …) and
  classes named like `TestFoo`, `FooTest`, `MockFoo`, `FakeFoo`; the title bar says how many were hidden (hover to see
  which) and **Test classes** shows them (remembered in this browser). Click a box to open its source; zoom with − / +. It is found by searching the worktree (C++, Python, Java, TypeScript, C#), not by a compiler: base lists
  spread over many lines, macros and templates can be missed, and every class of the same name counts.
- **More diagrams** (any language and any project — C/C++/CUDA/SYCL, Python, Java/Kotlin/C#, JS/TS, Go, Rust — found
  by searching the worktree like the UML diagram, so macros, overloads and calls through pointers can be missed). Each
  opens in the same kind of window: drag boxes (**Tidy up** puts them back), click a box to open its source, zoom with
  − / +, **Tests** shows test code (left out by default), and **Copy Mermaid** copies it as a ```` ```mermaid ```` block
  to paste into a document or an agent question.
  - **Call graph**: right-click a function → *Show Call Graph*. Its **callers** on the left (with the number of calls)
    and **what it calls** on the right (functions defined in the worktree; library calls are listed below the
    diagram). **⊕** on a caller adds its own callers, on a called function what it calls.
  - **Sequence diagram**: right-click a function → *Show Sequence Diagram*. The calls it makes in the order of its
    code, followed down 1–4 levels (**Depth**), drawn as a Mermaid sequence diagram (click it to enlarge), with the
    steps listed below it — click one to open the line of the call. Calls through pointers, virtual methods and methods
    of other objects aren't followed; for those, ask an agent to draw the sequence.
  - **Includes / imports**: **⇄ Dependencies** above the editor (or right-click → *Show Includes / Imports of This
    File*): the files that include / import this file on the left, the files it includes / imports on the right;
    system and third-party headers / modules are listed below.
  - **Operator path** (PyTorch-style projects, any that has a `native_functions.yaml`): right-click an operator or
    kernel name, or a `- func:` line → *Show Operator Path*. The operator's overloads in the middle, the kernel of
    each dispatch key (CPU, CUDA, XPU …) on the right (dashed when not found in this worktree), the autograd formula
    from `derivatives.yaml`, decompositions and Inductor lowerings on the left, and the backends with no kernel below.
  - **Impact map**: **⊶ Impact** in the status bar. The changed files (since the base branch, uncommitted changes
    included), the functions changed in them, what calls those functions and, on the far right, the test files that
    call them — "what else could this change break?".
- `Ctrl+S` saves; a save is refused when the file changed on disk since you opened it (agent, command, Git), and you
  choose to overwrite or reload. Files the agent or a command changes reload by themselves in clean tabs.
- **Discuss code like a wiki passage**: select code and click **💬 Discuss** next to the selection (or
  `Ctrl+Alt+D`, or right-click → *Agent: Discuss the selection…*), type the question, choose what to do (Ask,
  Explain, Fix, Write tests, Implement) and whether to add the current file / all open files / the selected files.
  The discussion becomes a task in the agent panel showing the quoted lines (click them to jump there), and the lines
  get a marker in the editor's margin (click it to open the discussion). Follow-ups in that task stay about those
  lines.
- **Discuss files**: `Ctrl`/`⌘`-click files in the explorer to select several (**N selected · Discuss**). The agent
  panel's composer has a file context too — *No files*, *Current file*, *Open files* or *Selected files*; their
  content goes with the request while it fits (else their paths).
- Right-click → **Agent: Ask… / Explain this code / Fix problems here / Write tests for this code / Implement a
  change…** (`Ctrl+Alt+A`, `Ctrl+Alt+F`), and **Fix with the agent** in the quick fixes of any error or warning. Open
  files are saved first; the file, selection, language and problems go with the request; the answer appears in the
  agent panel.
- **AI inline completion** (ghost text, `Tab` accepts) when `[development.completion]` is configured; toggle it with
  **AI on/off** in the status bar.
- **Chat about any file**: **💬 Chat about this file** next to the path of every open file starts a discussion about
  it (also in the agent panel's *This file* view). Files that are not text open in a viewer: **images** are shown and
  the picture goes to the agent; **PDFs** are shown with PDF.js — discuss the whole PDF, a page or an area (its
  picture and text go with the question); **other files** (archives, libraries, models…) show *Discuss this file*,
  and the agent is told what kind of file it is and inspects it with its tools.
- Not in the web editor: debugging and VS Code extensions — use the VS Code editor for those.

**VS Code** — code-server (VS Code in the browser) through the app's login: it starts by itself (**Stop editor**
frees it; **Open in tab** shows it full-window, where more keyboard shortcuts work). **Install language support**
(once per host) adds C/C++ (clangd: completion, go to definition, references,
rename, diagnostics, clang-tidy; CodeLLDB: debugging) and Python (Python + basedpyright: completion and types;
debugpy: debugging; Ruff). The workspace has the tasks **waw: build** / **waw: test** (Ctrl+Shift+B) and debug
configurations (*Python: current file*, *Python: pytest current file*, *C++: debug program* once you set the program
in **Settings**). Changing the settings updates the open editor.

From VS Code itself (the integration extension; status bar item **Agent**):

- right-click → **Ask the agent…**, **Explain this code**, **Fix problems here**, **Write tests for this code**
  (`Ctrl+Alt+A`, `Ctrl+Alt+F`): the file, the selection, the language and the language servers' diagnostics go
  with the request; the editor saves all files first (setting `waw.saveBeforeAsk`; off: unsaved buffers are sent
  instead);
- the **Fix with the agent** quick fix (light bulb) on errors and warnings;
- *Agent: Implement a change…*, *Verify the branch against the wiki*, *Address the PR's review comments*, *Fix the
  PR's failing CI* in the command palette;
- **AI inline completion** (ghost text, Tab to accept) for C/C++/Python when `[development.completion]` is
  configured; *Agent: Toggle AI inline completion* turns it off.

When the agent is done, a notification offers **Open answer** and **Review changes** (Source Control); files the
agent changed reload in the editor.

### The agent panel

> **Example: Check the impact of a rename.** In the workspace's agent panel, ask “Where is `add` used? List its callers without changing files.” Open a listed caller and verify the import before planning the rename.

![Ask mode with a question about callers of add in the lower right](guide/images/editor.png)

Choose what to do — **Implement**, **Ask**, **Fix**, **Write tests**, **Explain**, **Verify against wiki**, and for a
PR **Address review comments** / **Fix failing CI** — and describe it. Each request is a *task*; *continue task N*
adds to the latest one (the agent keeps its context), otherwise a new task starts. Requests made in the editor appear
here too. The agent searches the wiki before it changes code, follows it (and says where the code or the request
contradicts it), ends with **Wiki references** (the pages it relied on), runs the build and tests, and never commits,
pushes or switches branches — that stays with you. The session's model and effort are chosen at the top.

A file's new discussions, and **New session** for a file, start with your *PR Development* preference in **Agent
Preferences** (agent, model, reasoning level, extra instructions). The agent button next to the model menu, in the
agent panel and in the editor's discussion box, chooses them for the next request only; with a model chosen there the
file's discussions continue in a session with that model. Choose the agent and model in one of the two menus: picking
one in either clears it in the other. PR Development runs a single agent (an agent system cannot work in the
worktree), so the button offers no agent systems. Each answer shows the agent, model and instructions it ran with.

### Chat about a project, a folder or a file

> **Example: Narrow a testing question.** Start a chat on the `tests` folder and ask “Which tests cover rounding?” Then open a relevant file and ask in its file chat “What inputs does this fixture supply?” Return to the folder chat for the broader investigation.

- **Wiki** — 💬 on a folder or file of the tree starts a chat about it (Chats page; the root folder's 💬 is the
  whole project); a document's discussions panel is the chat about that file.
- **PR Review** — *Ask about this PR* (the project), *Ask about a folder / file…*, a file's *Ask agent*, or lines.
- **PR Development** — the agent panel's *All* view (the project), 💬 on a folder in the explorer, the *This file*
  view (each file has its own discussions and agent session), or a selection.

By default the agent gets the skills of the chat's own folders: the project the folder or file belongs to (that
folder, then its parents up to the repository root), the window's folder, and the reference folders that apply to
this discussion (⧉ / *+ folders*). The skills of the other open and connected folders are offered unticked in the
skills chip (see [Skills](#skills)). PR Development also gets those of every open folder and every connected folder
(repositories' local checkouts and PR repositories' wikis).

### Skills

> **Example: Check which writing rules apply.** Open **N skills** in a release notes discussion. Look for your team's release writing skill and inspect its source folder. If it is missing, check the project's reference folders before requesting a draft.

Skills are the `SKILL.md` files (any depth) under `.opencode/skills`, `.claude/skills`, `.agents/skills` and
`.codex/skills`. Which ones an agent turn gets depends on where you ask:

- **Wiki discussions, folder chats, Local files and Machines chats, PR tabs**: by default the **skills of the chat's
  own folders**. These are the folder or file the chat is about and its project root (e.g. the repository a wiki
  sub-folder belongs to), the window's folder (for a folder chat also its reference wiki), for a PR tab the PR's
  connected local checkout, and the reference folders that apply. The skills of the other open and connected
  folders are not given, but you can tick them (below).
- **PR Development** gets the **skills of every connected folder and project**: the worktree, its source checkout,
  the reference wiki, and every folder open in the window and their project roots.

**Reference folders** give their skills only where they apply: a chat's own (**Reference folders** in its header)
to that chat alone, a wiki folder's (⧉) to that folder's discussions and chats, a repository's to its PRs (or, in
Repo Insights, to its discussions and chats). Adding one to a chat does not change the skills of any other session.

- **OpenCode** loads them as its own skills for the turn (`skills.paths` in its configuration for that run).
- **Codex** and **Google Antigravity** have no setting for extra skill folders; the turn's prompt lists them — name,
  description, path of the `SKILL.md` — the same way Codex lists its own skills, with the instruction to read a
  matching one first.
- On an **SSH host** they are copied there read-only (`<work_dir>/skills/…`, refreshed when they change) and loaded
  from the copies.

**N skills** in the discussion panel, the chat header and the PR Development agent panel lists them.

#### Skills of a chat

In a wiki page's discussion panel and in a chat's header, **N skills** lists the chat's own folders' skills (ticked)
and, under *Other open and connected folders*, those of the other folders (unticked). Tick or untick a skill and the
choice is saved for this chat (for a wiki page: for its discussions); the chip shows **✓**. From then on the agent
gets exactly the ticked skills: the prompt lists them, OpenCode loads their folders for the turn, and the agent is
told not to use the unticked ones. If you untick a skill of the chat's own folders (which the agent CLI would find
by itself), it is also turned off in the CLI: OpenCode runs the turn on a private server (`run --standalone`) with a
`skill` deny permission for it, and Codex gets it disabled in `skills.config`. **default** goes back to the skills of
the chat's own folders. A skill added to a folder later is not given to a chat that has a choice until you tick it.
Skills the CLI finds outside the listed folders (your global skills, its built-in ones) are not affected. PR
Development, and a chat whose agent runs on a machine, have a read-only list: there every connected folder's skills
are given.

#### AGENTS.md of a chat

**N AGENTS.md** next to **N skills** — in a wiki page's discussion panel, and in the header of folder chats, Local
files chats and Machines chats — lists the instruction files the agent gets in that chat. At first it gets what its
CLI loads by itself, shown ticked: the global `AGENTS.md` and those of its working folder and that folder's project.
The `AGENTS.md` / `CLAUDE.md` files of the skill, reference and open folders are listed unticked, and you can add one
by its absolute path. Tick or untick a file and the choice is saved for this chat (for a wiki page: for its
discussions); the chip shows **✓**. From then on the agent gets exactly the ticked files, in that order (their text
on the session's first turn and whenever one changes), and its CLI's own AGENTS.md lookup is turned off for the
chat's turns. The skills are chosen separately ([Skills of a chat](#skills-of-a-chat)). **default** goes back to what the CLI loads by itself. A chat whose agent
runs on a machine (and PR Development) has no chip: there the CLI's own files cannot be turned off.

### Terminal, build & test, changes, pull request

> **Example: Check a Python fix before publishing.** In a workspace with pytest installed, run `python -m pytest tests/test_prices.py` in the terminal. After the tests pass, open **Changes** and check that only the fix and its tests are included before committing.

![Build and test controls below the workspace editor](guide/images/build.png)

- **Terminal** — shells in the worktree (on an SSH host: an ssh login that starts there), as tabs (**+** for
  another). They are tmux sessions: they keep running when the page reloads and are listed in the Terminal view too.

- **Build & test** — run the build, the tests or any command in the worktree; the output streams in; a failed run
  has **Fix with the agent** (the output goes with the request; the agent button beside it picks the agent, model
  and instructions of that fix).
- **Benchmarks** — benchmarks of the workspace, on the machine it is on. Define one with **New** (a `[[bench]]`
  table, kept in the app for this workspace or for every workspace of the repository) or in the repository's
  `.waw/bench.toml`, which wins by name:

  ```toml
  [[bench]]
  name = "matmul-xpu"
  setup = "python setup.py develop"   # optional: done again only when the commit, the changes or the setup change
  command = "python bench/matmul.py --json"
  warmup = 1
  repeat = 5
  timeout = 1800                      # seconds, per command
  metrics = [
    { name = "latency_ms", json = "$.latency_ms", better = "lower" },     # from JSON in the output
    { name = "tflops", regex = "TFLOPS: ([0-9.]+)", better = "higher" },  # or the last match of a regex
  ]
  env = { ZE_AFFINITY_MASK = "0" }
  exclusive = true                    # default: the whole machine — no other benchmark, build or test meanwhile
  gpus = [0]                          # with exclusive = false: only benchmarks on one of these GPUs wait
  threshold = 5                       # % change that counts (and at least 2 standard deviations)
  ```

  **Run** records each repeat (plus `wall_s`, how long the command took), the median, mean, stdev, min and max, the
  commit and whether there were uncommitted changes, the machine's probe and its recipes. Click a run to compare it
  with a baseline — by default its A/B baseline, else the latest run of the base branch on the same machine, else the
  previous run here; any other run can be picked. Each metric shows its change and **regression**, **improvement** or
  **same**; a different machine, GPU, driver or setup gives a warning. **A/B** runs a baseline (a branch, tag or
  commit) against the workspace as it is (or another commit), each in its own worktree, alternating repeat by repeat.
  If the setup installs into a shared environment (`pip install -e .`, `setup.py develop`), both sides use what was
  installed last; prefer a setup that builds inside the worktree. **Explain the regression** sends both runs and
  their output to the agent. **Output** shows the run's log; **CSV** / **JSON** export the history; a machine's page
  lists the benchmarks run there. A run is a command like a build (shown in **Build & test** too): on a machine with
  tmux it goes on through dropped connections and restarts. Benchmarks are shell commands with the same rights as a
  terminal.
- **Changes** — like the wiki's Diff view: every changed file with its own diff (new files included), **Unified** or
  **Side by side**, ↑/↓/↕ and **Expand all** for more context, **Viewed** to fold a file you have checked (the mark
  goes when its change changes). Choose what to compare: **Uncommitted changes** (default), **Everything on this
  branch** or **Committed on this branch** (against where the branch started), one commit, or the worktree against
  another branch. Click a line (drag or shift-click for several) to **Ask agent** about it — the discussion is anchored
  on those lines and the agent gets the diff — or **Open in editor** (double-click a line does the same); **Ask
  agent** in a file's header asks about all of its changes. **Commit…** in its header opens the commit panel at the top, as on
  the wiki's Diff page: tick the files to commit (there or in each file's header; build outputs and caches are
  unticked), **Draft with agent** writes the message from the diff of the ticked files (the agent button beside it
  picks its agent, model and instructions, default: your *Commit messages* preference; the draft shows what ran, and
  says so when your preference names an agent system, which cannot run in a worktree), **Commit**, then **Push** under
  *Share* (to the branch's remote; for a PR, to its head branch; never forced). After a rebase, amend or squash, the
  status shows "N pushed commits rewritten here" and **Force push** (after a confirmation) replaces the remote branch
  with yours. It is a `--force-with-lease`: refused, with nothing overwritten, if someone else pushed to the branch
  since it was last pushed or fetched here. Once the workspace belongs to a pull request, **GitHub ↗** in the toolbar
  and **Open #N on GitHub ↗** under *Share* open it on GitHub in a new tab. The branch's commits are listed at
  the bottom of the panel: click one to see its changes. **Diff** in the toolbar (or **⤢ Expand**) shows all the
  changes in the web editor as a **± Changes** tab beside the open files (the explorer stays; click a file tab to go back
  to the code, the tab's × closes it); **±** on a file or folder of the explorer shows only its changes ("only <path>" —
  × for all of them again). **Back to editor** returns the view to the bottom panel. With the VS Code option the
  changes take the whole editor area, as before.
- **Pull request** — for new work: title and description (**Draft with agent** — its agent button picks the agent,
  model and instructions of the draft, default: your *PR Development* preference — and **Verify against wiki first**),
  **Create pull request** (pushes first; draft by default). For a PR: its checks, **Address review comments**, **Fix
  failing CI**, **Verify against wiki**.

**⋯ → Archive** stops the editor and hides the workspace; you may also remove its worktree (refused while it has
uncommitted or unpushed work).

## Machines

Choose where to work, from the current server to a remote computer connected over SSH.

> **Example: Confirm the build host.** Choose **New terminal on a machine…** and select a configured build machine. Run `hostname` and compare the result with the expected host before starting a long build.

The **Machines** icon of the activity bar lists the computers the app works on: **This server**, and SSH machines —
those of `[[development.hosts]]` in the config file (shown read-only) and those added here. A machine can be used
wherever this server can: as the place a development workspace runs, for a terminal (**▾** next to **+** in the
Terminal, or **+ New terminal on a machine…** in the Terminal sidebar), for folders and chats in **Local files**
(**🖥**), and for the Agents monitor (**+ on a machine…**); next to its page, an agent drives it for you (see
[The agent on a machine](#the-agent-on-a-machine)). A red **!** on the icon means a machine is not reachable.

On hover, each machine of the list has three buttons: **💬** opens its page with the agent's chat next to it (unfolded
if you had folded it), the **terminal** icon opens a new terminal on it in the Terminal view, and **✎** (or **F2**) renames it in
place — any machine, including this server and the config file's. Renaming changes only the name shown (its real name
follows in grey); workspaces, bastions and the config file keep using the real name. Clear the field to go back to it.
Bastions have only ✎.

- **Add machine** — a name, the SSH destination (`host`, `user@host` or an alias of your `~/.ssh/config`), and
  optionally port, user, key, the bastions it is reached through, and extra ssh options (only harmless ones are
  accepted: nothing that runs a local command or changes how host keys are checked). **Resolve** shows what ssh makes
  of the destination (host name, port, user, a `ProxyJump` of your ssh config).
- **Bastions** (jump hosts) are added like machines with *kind: bastion*. A machine *via* one or more bastions is
  reached through them in order; each bastion keeps one shared login, so many machines behind it cost one connection.
- **Check** tries each hop of the path in order and says where it broke and why: not reachable, login refused,
  host key unknown or changed, name does not resolve, timeout.
- **Host keys** — machines added here accept only host keys you confirmed (stored in the app's own known_hosts,
  your `~/.ssh/known_hosts` counts too). **Host keys** shows each hop's fingerprint (a machine behind a bastion is
  scanned from that bastion); compare it with the one your administrator gives you before **Trust**. A changed key
  is shown in red — only trust it if you know why it changed. Hosts of the config file keep your own ssh settings:
  log in once with `ssh` in a terminal to accept their key.
- **Install key** — the first login usually needs a password: the app opens a terminal running `ssh-copy-id` with
  this server's public key (create one with **Create key** if there is none). Type the password there — the app
  never sees it. Then **Check** again. Bastions on the path get the same button.
- **Probe** reports what the machine has: OS, CPU, memory, free disk in its work folder, GPUs (NVIDIA, Intel, AMD),
  password-less sudo, the package manager, and the tools the app and builds use (git, tmux, code-server, opencode,
  codex, python3, cmake…), with what each missing one is needed for.
- Commands to a machine share one SSH connection (kept 10 minutes after the last use), so browsing files or running
  `git status` there does not log in again each time. Editing a machine closes its shared connection.
- **Set up** installs what the app needs on the machine, without root: opencode, code-server and gh (Codex too when
  ticked) from their latest releases into `<work folder>/tools`, linked from `<work folder>/bin` — which comes first on
  PATH for everything the app runs there, so this copy is used even when an older one is installed. The machine
  downloads them itself (through the forwarded proxy, if any); when it cannot reach the internet this server
  downloads them and sends them over SSH. Missing system packages (tmux, git, tar, curl) are installed with the
  machine's package manager when sudo works without a password; otherwise setup shows the command to give an
  administrator. If the target has no `opencode.json`, it also copies this server's OpenCode settings (providers, models) **without** keys or tokens;
  references such as `{env:AWS_BEARER_TOKEN_BEDROCK}` stay, so forward that variable in **Environment**. The log
  shows each step; setup can be cancelled, and running it again skips what it already installed (**Install the
  latest release again** updates them). Agent turns on a machine run its own opencode / Codex, so this server needs
  neither; when the last probe says the tool is missing there, the turn says so and points to **Set up**.
- **Recipes** are your own setup steps, run after the app's tools: a conda environment, the oneAPI variables, `pip
  install -e .` dependencies. Write them in the **Recipe library** (Set up → **Recipe library…**), or keep them as
  `*.sh` files (for example in a wiki folder, under Git) and **Import a folder…**; header comments `# name: …`,
  `# check: …` and `# env: …` fill in the name, check and environment (importing again updates the recipes from
  those files). Each recipe has:
  - a **script**, run on the machine in your home folder with `$WAW_WORK_DIR` set (a `#!` line chooses the
    interpreter, else `sh`);
  - an optional **check**: exit 0 means it is already done, so the script is skipped;
  - an optional **environment** snippet, sourced there (`conda activate torch-xpu`,
    `. /opt/intel/oneapi/setvars.sh`): what it sets becomes the machine's environment, written to
    `<work folder>/env.sh` and loaded by every command the app runs there — builds, tests, terminals, the editor,
    agent turns, and the next recipes. Paths it adds in front of PATH-like variables stay in front of whatever they
    are then.

  Add recipes to a machine in the order they must run. **Set up machine** installs the app's tools (untick them to
  run only the recipes), then the recipes in order, and stops at the first that fails; each shows **ok**, **failed**
  (with why), **not run** or **changed since** (edited after it last succeeded). Running setup again skips the ones
  that are ok and unchanged; **Run** runs one recipe again. A recipe cannot be deleted while a machine uses it.
- **Environment** chooses what the machine gets from this server — nothing by default: the variables of the agent
  env script (API tokens; all, or only the names listed), this server's proxy settings, and an extra CA bundle (for
  a proxy that inspects TLS; added to the machine's own certificates). Builds and tests, terminals, the editor and
  agent turns there get them. They never appear on a command line (a 0600 file is read and deleted as the command
  starts), and their values show as `****` in run and setup logs. Machines of the config file set this there
  (`forward_env`, `env_vars`, `forward_proxy`, `ca_bundle`).
- To duplicate settings, open the **target** (for example `arcs0004`) → **Environment → Copy agent
  environment**. Choose an enabled agent, select another machine or **This server**, then **Preview changes**.
  The menu follows the app's agent list. It marks unavailable server agents and shows target CLI status when
  the last probe checked that tool. You can prepare forwarding before installing the CLI. Confirm each change
  separately. If the source stops being eligible, the menu returns to **This server** and clears the preview.
  After copying forwarding settings, **Edit** waits for the machine list to refresh. If that fails, select
  **Refresh machines** to retry. A machine contributes its saved forwarding rules only: named variables are combined, existing CA
  bundles are kept, and all-script and named forwarding cannot replace each other. Named suggestions skip
  server-local names, agent home/config overrides and other agents' prefixes. All-script forwarding is broader:
  it uses the shared script, including future additions, but misses variables set only in the server process.
  Preview lists references without explicit named forwarding; check them in **Edit** or set them on the target.
  No values are checked. Invalid changes (such as a missing CA file or more than 200 merged names) are
  skipped with an explanation. Forwarding can supply credentials at runtime to agents and commands on the
  target. Server-side machine chat SSH helpers are excluded. Config-file machines manage forwarding there.
  **This server** offers proxy and configured agent script forwarding. These rules are shared by all agents.
  `codex` and `antigravity` support forwarding only; copying their configuration files is unsupported.
  Only `opencode` with **This server** as source can also create a new 0600
  `<work folder>/opencode/opencode.json` with supported model settings, provider lists, regions and `{env:NAME}`
  references. Custom adapters, model definitions and unsupported options are omitted, along with dependent
  default models and provider lists. Preview checks layered provider settings and skips an entire provider
  list if any entry is unsupported. It flags these omissions; configure custom models separately on the
  target. Forwarding referenced names is a separate choice. Preview works offline; creation requires SSH.
  Both **Copy config** and **Set up** keep an existing `opencode.json`, including local edits.
  Once the file is created or found to exist, the panel shows that result in place of the copy button and keeps
  forwarding available. No SSH settings, installs, remote shell environment, login files or keys are cloned.

A machine cannot be renamed (workspaces refer to it by name) or removed while a workspace runs on it or another
machine is reached through it.

### The agent on a machine

> **Example: Check space for a build.** Open the build machine's chat and ask “How much free disk space is on the filesystem containing my home directory? Show the command and result. Make no changes.” Compare the available space with your build's requirements.

Right of each machine's page (not bastions) is a chat with an agent that **drives the machine**: ask it to check
something, install, build, test or run a program, find a file — it runs the commands and reports what it ran and what
came out. The pane can be resized, and either side folded from its bar like the other split pages (**›** folds the
agent, **‹** folds the machine page so the agent takes the width; the strip brings it back; remembered); the machine's earlier chats are in the list at
its top (**＋ New chat** starts one). Like other chats it streams, takes pictures (Ctrl+V), lets you choose the model,
answer in HTML, ask side questions about a part of an answer, and follow a **reference wiki** (read-only; e.g. your
notes on how things are built there).

Where the agent runs is chosen per chat, at the top of the pane (remembered for the chat, used from its next message):

- **From this server (ssh)** (the default) — the agent CLI runs on this server, in a folder of its own
  (`<state folder>/machines/chat/<machine>`), and runs commands on the machine through helper commands the app
  generates there: `on-<machine> '<command>'` (run by `sh` on the machine, in its home folder, with the tools **Set
  up** installed and its `env.sh` loaded; output, exit code and standard input go through, so
  `on-box 'cat > /tmp/x' < file` copies a file), `put-<machine> <file here> <path there>` and
  `get-<machine> <path there> <file here>`. They use the app's own SSH settings — its confirmed host keys, the
  bastions, the shared connection — and nothing needs installing on the machine. The variables of **Environment**
  are not sent with these commands. With Codex, the turn's `workspace-write` sandbox is given network access (and the
  shared-connection folder) so ssh works; a `read-only` sandbox blocks it.
- **On the machine** — the machine's own agent CLI (opencode / Codex, see **Set up**) runs there over ssh, in your
  home folder, like a Local files chat on that machine; when its last probe says the CLI is missing, the turn says so.
  Switching mode continues the conversation in a new agent session (the earlier one lives where it ran).

For **This server** the agent simply runs here, in your home folder. Commands run without a terminal: the agent is
asked to start long jobs detached (tmux, nohup) and check on them, and to say what it will run before anything
destructive; its own permission rules apply as usual. An unreachable machine shows up as the ssh error in the
agent's answer.

**Links to the machine's folders and files open there.** In a chat on a machine (this pane, or a Local files chat
of a folder on a machine) a link of the answer to an absolute path — `/local_disk/…/spec-v0.md`, or a folder — is
the machine's: a click opens it in **Local files**, over ssh. A file opens in the editor (a `#L120` line part is
ignored for now); a folder is unfolded and highlighted in the sidebar's tree — in the open folder that holds it, or
opened as a new folder of the list (✕ closes it again; nothing is deleted). A link to a page of an open wiki folder
still opens that page. **Back** returns to the chat.

## Agent sessions (recent conversations)

Find a past conversation by topic and resume it with its existing context.

> **Example: Resume yesterday's investigation.** Open **Agent sessions** and find the card whose topic mentions checkout. Check its project and source badge, then open it. Read your last question before adding “Which test would catch this regression?”

The **Agent sessions** button of the activity bar (speech bubbles) lists every recent agent conversation of the
window, newest first: discussions of Wiki pages, Chats **with their side questions**, Local files and Machines chats,
Reviews and PR Development discussions, Repo Insights and AI Radar. Subagents are not listed; agent reviews of PRs
nobody followed up on are hidden unless you tick **agent reviews**.

Each card says at a glance what the session is for and where it is:

- the part of the app (colored badge) and the **topic**: your name for it, else the chat's title, else its first question;
- the context: wiki folder › page › section, folder or file (and which machine), PR `owner/repo#N`, development
  workspace and branch, repository…;
- for a side question, `↳ side question of «chat — question»` and the quoted passage;
- whether the agent is working or waits for you, the model, the number of messages and the last answer.

Click a card (or ↑ ↓ Enter) to switch to it: it opens where it lives, and the list stays in the sidebar for the next
switch. Filter by words, by part of the app (chips with counts), side questions on/off, or *working / needs you* only.
Hover a card or a row in the **Agent sessions** sidebar to manage it without switching sessions. From the keyboard,
**Tab** to a sidebar row, then through its actions. Press **Enter** or **Space** to use the focused button.

- **✎ Rename** — e.g. "CRI cache with xe-has-kb", shown first. For a chat's own conversation (Chats, Local files,
  Machines, Repo Insights / AI Radar chats) this renames the chat itself, so the new name shows there too; any other
  session (a page discussion, a side question, a PR or development task) keeps the name in this list only.
  In the sidebar, **F2** on a focused row also starts renaming. **Enter** saves the name, **Escape** cancels.
- **📌 Pin** — moves the session to the top of both lists. Use **⊗ Unpin** to return it to date order.
- **🗄 Archive** — takes the session out of this list (and unpins it); nothing else changes, it is still where it
  lives. Tick **archived** in the toolbar to see the archived sessions; **↩** puts one back.
- **🗑 Delete** — after a confirmation, deletes the discussion and all its messages for good, together with its side
  questions. A chat left without a conversation is archived from its list. Files the agent changed, commits and
  the agent CLI's own session history are not touched. A session the agent is working in cannot be deleted: stop
  it first.

**⚙ Parts shown** (on the page and in the sidebar) chooses the parts of the app whose sessions are listed at all —
untick *Reviews*, for example, and no PR review session appears on the page, in the sidebar or in the activity
button's count. Its last switch, **↳ Side questions**, hides the side questions of chats the same way (it is the
page's *side questions* checkbox, reachable from the sidebar too). The button then says what is left out
("7 of 8 parts · no side questions"; "7/8 · no ↳" in the sidebar); **Show all** brings everything back. The choice
is kept for your account; at least one part stays ticked.

## Agent systems (teams of agents)

Open **Agent Studio → Teams** to assign roles, delegate work and review drafts. No Studio project is required.

> **Example: Review a release announcement.** Select **Writer and critic** and choose **+ New**. Inspect the two roles, then [try a release claim with supporting evidence](#review-a-release-claim-with-a-writer-and-critic).

![The Writer and critic team with a review link between the two agents](guide/images/team.png)

The sidebar lists saved teams, including those from **Agent systems**. Their settings, skills and run history
are available without importing anything. To create a team, pick a template and click **+ New**:

- **Blank** — one agent to start from;
- **Supervisor and workers** — a lead plans, delegates to a researcher and a coder (in parallel) and combines their
  answers; a reviewer checks the coder's work;
- **Pipeline** — spec writer → implementer → tester, each handing the work on;
- **Writer and critic** — the critic approves a draft or requests changes. The run can end at the review round limit with an unreviewed revision. Check the final wording yourself.

To rename a system, hover over it in the list and click **✎** (or double-click its name), type the new name and press
**Enter**; **Esc** or clicking elsewhere keeps the old one. The open system's title and breadcrumbs follow. You can also
rename it in the name field at the top of the open system.

### Designing

> **Example: Give the critic a checklist.** Select the critic in **Design** and add “Flag any release claim without a supporting change reference” to its instructions. Wait for **saved**, then reopen the node to verify the rule.

![Design canvas with the team inspector on the right](guide/images/team.png)

The **Design** tab shows the agents as boxes and their links as arrows. Drag a box to move it; drag from its **●** to
another agent to link them, with the kind chosen in **New links**. Changes are saved as you go ("saved" at the top
right). Click an agent to edit it in the inspector on the right. Drag the bar between the canvas and the inspector to
make the inspector wider or narrower, or click its arrow to fold it away and give the canvas the room. The width and
the folding are remembered. The inspector shows:

- **Name**, **Id** (how the other agents call it), **Role** (one line) and **Instructions**;
- **Agent and model** — OpenCode, Codex… and the model and reasoning level; empty means your default agent;
- **Works on** — this server, or one of your Machines: the agent CLI runs here and runs its commands on the machine
  over ssh (`on-<machine>`, `put-…`, `get-…`), like a Machines chat in *server* mode;
- **web search**, **read only**, **wait for my approval before each turn**, and **delegate before answering**
  (⇉ on its node; ticked for the lead of the *Supervisor and workers* template): for an agent that delegates, such
  as a lead. Its brief says it gives the parts of each task to the agents it may delegate to and does not do their
  work itself. When it still gives its final answer without delegating, the app sends it back once (a step *asked to
  delegate*): it then delegates, or answers again and says in one line why no part was for the others;
- **Skill folders** — folders that hold this agent's own skills (a skills repository, a project with
  `.claude/skills`…), on this server or on one of your machines. Type a folder's absolute path (the field suggests the
  open folders; `<machine>:/path` for one on a machine) and press **Add** (or Enter), or press **Browse…** to pick it:
  the browser opens on this server, and its **Browse** list switches to a machine (read over ssh). **✕** removes it.
  The skills found in it (as for reference folders below) are added to this agent's **Skills** list, marked *skill
  folder: …*, and **ticked**: untick those it should not use. A skill added to the folder later is listed unticked.
  Removing a folder removes its skills from the list and from the agent;
- **Reference folders** — folders this agent reads as background (a wiki, a specification, another repository).
  Type a folder's absolute path and press **Add** (or Enter), or pick it with **Browse…**; **✕** removes it. The
  folders are on the machine the agent works on (this server, or its machine: the browser opens there) and must exist
  there; a folder on a machine that cannot be reached now is added all the same, marked *cannot be read now*. The
  agent's brief names the folders as **read-only** background: it may read them but is told not to change anything in
  them. The skills found in a folder (in its `.opencode/skills`, `.claude/skills`, `.agents/skills`… at any depth, and
  a `SKILL.md` in the folder itself or in each of its sub-folders) are added to *this agent's* **Skills** list only,
  marked *reference: …* and **unticked**: they are offered, never given by themselves. Tick those the agent should use.
  Removing a folder removes its skills from the list, and from the agent if you had ticked them. **↻** looks for
  skills in the folders again;
- **Skills** — tick the skills (SKILL.md) this agent gets: those of its skill folders (ticked when you add the
  folder), of its reference folders (unticked), and the app's own skills (marked *app skill*, unticked). The open
  folders' skills are not listed by themselves: add an open folder as a skill folder to use them. A skill ticked
  before (for example from an open folder, as earlier versions offered) stays ticked and is marked *(not in its
  folders)*. **+ SKILL.md file…** gives one skill without its folder: browse to the skill's folder (on this server or
  a machine) and click its `SKILL.md` (only `SKILL.md` files are listed); it is listed ticked, marked *file: …*. An
  agent of a system gets *only* the skills you ticked for it, so each one sees what its role needs;
- **AGENTS.md** — the instruction files this agent is given, ticked in a list: the global one its CLI would load by
  itself (`~/.config/opencode/AGENTS.md`, else `~/.claude/CLAUDE.md`) is ticked by default, and in a run that
  answers a discussion so are those of the folder the team works in (the wiki, or a Local files chat's folder) and of
  its project; the `AGENTS.md` / `CLAUDE.md` files of its skill folders,
  reference folders and the open folders are listed unticked (on a machine too). Add another by its absolute path
  (`<machine>:/path` for one on a machine), or pick any Markdown file with **Browse…**, on this server or on a
  machine. Once you tick or untick one, the agent gets exactly the ticked files, in that order; **default** goes back
  to the default ones. Their text is put in the agent's prompt on its session's first turn and whenever one of them
  changes.

  **Files on a machine.** The agent CLI runs on this server, so a run copies the AGENTS.md files and skills on
  machines that it gives (each skill with its folder, without `.git` and `node_modules`; a skill folder over 16 MB:
  only its `SKILL.md`) into its folder when it starts, in `.remote/<machine>/<path>`; the agent's brief names each
  skill's copy (*this run's copy of box:/…*). Changes on the machine reach the next run. When the machine cannot be
  reached or a file is gone, the run goes on without it and says so at the top of the run (in orange). Those skills
  cannot be edited here (no **✎**): edit them on the machine.

  **Isolation.** An agent of a system gets nothing else: its CLI's own lookup of AGENTS.md files and skills is turned
  off for its turns. OpenCode runs each turn with a private server (`opencode run --standalone`) whose environment
  turns off the project configuration and Claude Code's files (`OPENCODE_DISABLE_PROJECT_CONFIG`,
  `OPENCODE_DISABLE_CLAUDE_CODE`) and points its global configuration at a copy without `AGENTS.md` and without
  `skills/` (`~/.cache/wiki-agent-workspace/isolation/`, links to everything else: your models, MCP servers and
  permissions stay). Codex runs with `project_doc_max_bytes=0` and every skill it would find turned off (its built-in
  system skills stay, as OpenCode's built-in ones do). What cannot be turned off is said in red under the list: Codex
  always reads its own `$CODEX_HOME/AGENTS.md`, Google Antigravity and OpenCode in server mode load what they find by
  themselves.
  - **+ New skill** makes a skill: a name (lower-case letters, digits and dashes), a one-line description that says
    when to use it (the agent picks a skill by it) and the instructions (Markdown). It is saved as the app's own skill
    in `<state_dir>/agent-systems/skills/<name>/SKILL.md` (the inspector shows the full path), ticked
    for this agent at once and listed for every other agent of every system.
  - **✎** next to a skill (on hover) opens its SKILL.md to edit it, app skills and folder skills alike. A change
    applies to every agent that has the skill, from its next turn. If the file changed on disk since you opened it,
    **Save** is refused instead of overwriting the newer version; **Reload** shows that version (your edits there are
    dropped).

Click a link to change its kind, add a note on when to use it (the agents are told), or delete it. The kinds are those
of the common agent frameworks (OpenAI Agents SDK, LangGraph, CrewAI, AutoGen):

| Link A → B | What happens |
|---|---|
| **delegate** | A sends B a task, gets B's answer back and goes on (several delegations at once run in parallel) |
| **handoff** | A passes the work on and stops; B's final answer is the result |
| **review** | B reviews each final answer of A: approves it or sends it back with feedback, up to *Review rounds* times |

With nothing selected, the inspector shows the system: its description (told to every agent), the **entry agent** (★,
the one that gets the task), the most turns of a run and the most review rounds, the systems that use it as a module,
and **Delete the system** (refused while another system uses it as a module).

### Modules (teams inside a team)

> **Example: Reuse an editorial team.** In a separate release team, choose **+ Module** and select your saved **Writer and critic** system. Give the module the role “Review release copy” and connect the lead to it with a delegation link. The parent canvas now shows one box for the editorial team.

A **module** is another of your agent systems placed in this one as a single box (▣, double border): from outside it
works like one agent, inside it is a whole team with its own workflow. Click **+ Module**, then pick in the inspector
which system it runs, its name and role (what the other agents are told), and optionally **Turns inside it per run, at
most**. Modules can contain modules, up to 6 levels; a system cannot contain itself, directly or through its modules
(the save is refused and says which systems would contain each other).

- Work given to a module — a delegation, a handoff, an answer to review — goes to the **entry agent** of the system it
  runs; that agent's final answer is the module's answer.
- The links you draw **from** the module box (delegate, handoff, review) are given to that entry agent: in its brief
  the outer agents have names starting with `../` (one `../` per level up), e.g. `../fin`.
- The agents inside see only their own team; the outer agents see the module as one teammate (its name, role and the
  names of its members).
- A module can review: its entry agent gets the answer, may work with its team, and gives the verdict.
- The same system can be a module in several systems, or twice in one: each module box is its own instance, with its
  own agent sessions for the run (a module remembers its earlier calls in the same run).

**Open the module ›** in the inspector (or double-clicking the box) shows the system it runs, with breadcrumbs back;
edits there change every system that uses it. A run takes a copy of the whole tree of modules when it starts, so
editing a module during a run does not change that run.

### Deploying and following a run

> **Example: Follow an editorial review.** In **Deploy & runs**, give the writer and critic this task: “Draft two sentences announcing faster checkout. The only confirmed change is a smaller receipt page.” Start the run and inspect the critic's feedback. Check that the final copy avoids unsupported speed claims.

![The Deploy and runs tab with the team task field across the top](guide/images/runs.png)

In **Agent Studio → Teams**, select a team and open **▶ Deploy & runs**. Type the task and
click **▶ Run** (Ctrl+Enter). Pending team edits save before launch. If saving fails, check the **Unsaved**
message, correct the settings and try again. While a launch is pending, repeated submissions are ignored. The bar between the list
of runs and the open run resizes or folds the list, like the inspector's. Scripts can start one
too with `POST /api/v1/agent-systems/<id>/runs` and `{"task": "…"}` (signed in, with the CSRF token). The run shows
the graph with each agent's state (working, waiting, done, failed), every turn in order — who, why (the task, a
delegation, a handoff, a review, a revision), what it was given, its answer and where it routed the work — and the
final **Result**. A module in the graph shows the state of the work inside it; click it to see its agents (the
breadcrumbs go back up), and the turns inside modules are named by their path (*Build › Test › Tester*). All agents
of a run, at every level, share one working folder (shown at the top): they put their files there.

An agent asks for a delegation or a handoff with a small `waw-route` block at the end of its answer; the app checks it
against your links and asks the agent again when it names an agent it is not linked to. Each agent keeps one agent
session for the whole run (it remembers its earlier turns); these sessions are not listed in the session pickers.

A run stops at the entry agent's final answer, at the turn limit (one budget for every level: the turns inside modules
count too), at a module's own turn limit, when a turn fails, or when you click **■ Stop**. When agents work in
parallel and one turn fails, the others are stopped. An agent with *wait for my approval* pauses before each of its
turns: **Approve** (with an optional note for it) or **Stop the run**. Each waiting turn has its own box, so agents
working in parallel can wait at the same time and you approve them one by one (scripts:
`POST /api/v1/agent-runs/<id>/approve` with `{"step": <n>}`; without `step`, the turn waiting the longest). A run
still going when the server restarts is shown as *interrupted*. Finished runs can be deleted.

### A Studio project as the answerer of a discussion

> **Example: Ask a saved reader workflow.** With WIKI READER configured and frozen, select the cache policy and choose **Agent Studio projects → WIKI READER**. Ask “When can a displayed price be stale?” Match the answer in the discussion to the workflow run in Studio.

In the agent dropdown for a wiki passage, a whole document or a Wiki chat, choose **Agent Studio projects →
▣ WIKI READER · wiki-reader** (the suffix is the Studio workspace). Sending a question starts a run of the latest
frozen workflow. Its text answer appears in the discussion. Replies use the same workflow until you switch agents.
The project saves your question, discussion context and matching wiki excerpts as run inputs. For live agents,
enable **Live model calls** under **Runs & history → Launch**. This setting resets on server restart.

The app searches the active wiki for relevant Markdown and text passages. In a wiki with a HAS source index
(`db/has.sqlite`), it looks up raw chunks instead, using the summary index for navigation and checking the
BSpec index when available. Ask for a specific platform and unit, for example “How many cache lines per sector
does the CRI L2 have?” Follow-ups reuse recent questions as search terms. Results are limited to a few excerpts;
long pages and discussion histories are shortened. Check the evidence and citations in **Runs & history**.

While the project works, the discussion shows the current step, completed steps and review outcomes. The step
limit counts workflow nodes, including nested calls and repeated reviews. Click **open Studio run** beside the
project name during or after an answer to follow that exact run. Under **Sources**, indexed citations open the
saved excerpt in a new tab, so you can check the text the agents saw even after the source index changes.

The menu lists frozen workflows with a **Text** `question` input, an optional **Text** `evidence` input and
**Text End** outputs. If a qualifying workflow has the project's name, only that entry point is listed for the
project. Use a regular agent for images, file edits or interactive workflows.

### An agent system as the answerer of a discussion

> **Example: Get a team verdict on wording.** Select a release paragraph and pick your **Writer and critic** team in the agent menu. Ask “Rewrite this for customers and check every factual claim against the quote.” The team's final answer appears in the same discussion.

In a **wiki discussion** (a question about a passage, a page or a picture of a document), in a **folder chat**
(Chats) and in a **Local files** or **Machines** chat (with their side questions), the agent menu of the model picker also lists your agent systems (▣ *name*). Pick
one and send: the question becomes a run of that system. Its entry agent gets the prompt the discussion builds anyway
— the passage or chat, the links to cite, the answer form (Markdown or HTML page), the pictures you pasted — and the
run's result is the answer. Each agent of the system still gets only the skills you ticked for it. That prompt is
written for one agent answering alone ("search and read the wiki, answer…"), so an entry agent that may delegate is
also told to work as your team: to give the parts its instructions name to the agents it delegates to, rather than
doing all of it itself. Tick **delegate before answering** for it when it must always delegate.

- While the team works, the answer shows its progress: who works, who delegates or hands off to whom, who waits for
  your approval (approve it in Agent Studio → Teams). The answer's header says **▣ *system*** with **open the run**, which
  shows that run in Agent Studio → Teams. When the run ends, its result replaces the progress lines.
- **Stop** on the answer stops the run.
- The next question of the discussion (a reply, or a retry) goes to the same system without choosing it again: a new
  run that goes on with the earlier run's agent sessions and shared folder, so the team remembers the discussion. In
  a chat, the picker keeps showing the team after each answer (and after a reload), and a new chat's picker keeps
  the team you chose for the next new chat. Choosing another agent, model or session for a reply (or **default**)
  answers it with that agent instead, and the discussion leaves the team. A side question of a chat a system answers is answered by that system too, in a run of its own. Its entry
  agent, if it may delegate, delegates before it answers, as if **delegate before answering** were ticked for it: a
  side question comes with the whole conversation, so the entry agent would often answer it alone from that. If it
  answers without delegating, it is asked once to give the parts to its team, or to say why it did not (*asked to
  delegate* in the progress lines and in the run).
- The runs are listed with the system's other runs, named by the question; the run view says which discussion asked.
- **Wiki discussions and folder chats**: the team works in the wiki, like the discussion's single agent — the wiki is
  each agent's working folder, so an agent whose AGENTS.md list is on **default** is given the wiki's own `AGENTS.md`
  (and its project's) with the global one. The agents read the wiki's files directly and change them only when your
  question asks for a change (they are told which paths you locked); notes for the team go to the run's shared folder.
  An agent that works on a machine keeps the shared folder as its folder on this server and is told where the wiki
  is. A Control Center chat's team keeps the shared folder too. A discussion whose earlier runs worked in the shared
  folder goes on in the wiki with new agent sessions (the question carries the conversation so far).
- **Local files chats**: the team works in the chat's own folder, like the chat's single agent — every agent's
  working folder is that folder, so they read and change its files directly (notes for the team go to the run's shared
  folder). Every agent of the system must work where that folder is: *this server* for a folder of this server, the
  machine for a folder on a machine (Agent Studio → Teams → the agent → **Works on**); otherwise the app says which agents
  work elsewhere.
- **Machines chats**: allowed only when every agent of the system works on that machine. The agents run on this server
  and act on the machine through its helpers (`on-<machine>`, `put-…`, `get-…`), in the chat agent's folder; when the
  chat runs its agent on the machine itself, they are told the chat's folder there and work on it through the helpers.
- Not for PR reviews, PR Development, Repo Insights or AI Radar, whose answers have their own structure or context (the
  app refuses an agent system there).

### Validate & Improve

> **Example: Test a missing detail.** Save the design and open **Validate**. Ask for a case where the notes mention faster checkout but give no timing measurements. Set the expectation that the answer contains no invented percentages. Run the case and compare the output with that expectation.

Choose **Validate** in the project Designer's side panel, in **Task Forces** (then pick a saved team), or in
**Workflows** on a saved workflow. Each has its own conversation, case library and improvement history. Check the version
shown in the panel before starting: the agent works from the saved design. Save any edits you want included.

The panel starts with your **Agent Studio** preferences for the current workspace. A saved CLI choice for this
target takes precedence. Choose **Use preferences** to follow your preferences again.
If the host no longer enables the saved CLI, the panel uses an available inherited agent and keeps the target's
instructions. Check the displayed provider before sharing case data.
For a single request or run, you can override the agent, model, reasoning level or instructions. Check the
effective settings before starting. Each discussion, improvement or judging turn uses a fresh session with one
agent. The agents in the design being tested keep their own settings.

An improvement session keeps its starting settings when you continue it. A retry uses the failed reply's settings
unless you choose an override. Check the recorded settings on past replies and runs to see which agent was used.
Scheduled checks read the saved settings for the schedule's workspace when they start. A change to these settings
can trigger a new check at the next scheduled time even if the design and cases stayed the same.
When comparing a candidate, a cached judgment is reused only if the same agent settings produced a pass or fail
for every judged criterion. An incomplete judgment or a change of instructions can incur another judging call.
If a scheduled judgment fails or stays unknown, the next scheduled check tries again.

1. **Discuss a real case.** Choose an agent and describe what happened and what should have happened. For
   example: “When a customer requested a CSV export and instructions, we assigned only the export. What would
   catch a missing documentation assignment?” Use **Find gaps** to ask for concrete examples to add to the library.
   The discussion and improvement steps use your configured agent CLI and can incur provider charges. Only include
   material you can share with that provider.
2. **Write the acceptance criteria.** Add an example, adopt a suggestion or import an earlier run or mission by ID.
   Review the input and expected outcome: a past run may itself have been wrong. Check the output as well as the
   completion status. Keep an independent example as a **holdout** before you begin. For example, reserve a second
   request for an export and a migration guide. Keep its details out of your discussion with the agent. Holdouts
   are excluded from the prompts that propose fixes. An agent-judged criterion sends evidence to a separate
   judging turn, including for a holdout. Use deterministic criteria to avoid that extra call.
3. **Evaluate** the current version to establish a baseline. Inspect the result of each criterion. An error means
   the system could not run or score the case; an unknown verdict means there was insufficient evidence. Neither
   counts as a pass. Check what the panel says it can execute. Fixture data is synthetic. A Task Force plan check
   evaluates assignments and dependencies; it cannot establish whether workers would deliver correct work.
4. **Choose how to improve.** Discuss proposes a change for inspection. Assisted lets you steer between rounds.
   Autopilot generates revisions and checks the results automatically up to the selected round limit. A round
   may involve several agent calls and case runs. Start with a small case library and a low limit.
5. **Compare and apply.** Inspect the proposed changes, cases fixed, regressions and final holdout results. Apply
   explicitly to update the saved design. A change counts as verified only when its final check ran every enabled
   case, holdouts included, on the current version, with no regressions and no error or unknown verdicts. A change
   that was only run on the training cases is not verified. The same applies if you edited, removed or moved a case
   after the check. The panel lists the reasons, and applying an unverified change needs your explicit confirmation.
   If someone changed the design meanwhile, start again from the new version. Editing a case while a session runs
   marks that session stale.
   Keep examples of past failures enabled and rerun them when the design changes. A passing suite covers only the
   cases and criteria you chose.

**What runs during a check:** Studio workflows run against a temporary store copy. A configured live agent can
still make billable calls. Task Force checks stop at the plan. Workflow-driven checks expand each candidate's
stages for the objective, including when you import a mission. In other modes the manager plans unless you
supply tasks. If planning would require a remote machine, supply the tasks yourself. Importing a
mission that started with a hand-written plan captures its latest task graph, including edits since launch.
Versioned workflows use synthetic environments, even with your own inputs.
Live runs that could publish changes are unavailable here. Check the execution notice for unsupported designs.
The temporary runs disappear after scoring; their validation results remain in the panel.

Under **History → Scheduled checks**, choose an interval and mode for recurring checks. Scheduled checks can
use paid models. They leave proposed changes for you to review. Check History for skipped checks and results.

### Workflows (versioned, durable agent workflows)

Use **Agent Studio → Workflows** for workflows shared across workspaces. Choose [Projects](#which-studio-section-should-i-open) when you need a separate component library for each project.

> **Example: Trace a data dependency.** Select **Profile analysis (native, schema 4)** and click **+ Add**. Open its design and follow the connection from the input profile to the analysis step. Select the step and inspect the input mapping before editing it.

![Profile analysis in the Designer with connected inputs and processing steps](guide/images/workflow.png)

Workflows combine agents, tasks, waits, bounded loops and an end node. Runs survive server restarts. The format, the engine and the live
configuration are described in [WORKFLOWS.md](WORKFLOWS.md).

#### Add, import or export a shared workflow

- **Add one.** Pick a template and click **+ Add**. Besides *Profile analysis (native, schema 4)*, examples include
  *Wiki evidence review* and *Kernel performance optimization* (both revision 4 on the registry release `reference@4`).
  **Import…** reads a `workflow.json` definition, or a project
  file exported with **Export**. A definition imported on its own gets the automatic layout. An older schema-1 file is
  converted once on import to schema 2 on the release `reference@1`, so it keeps the behaviour it was written for.
  A key given twice in the file is reported at its path.
- **Export** downloads a portable project, `<id>-r<revision>.project.json`. It holds `workflow.json` (the executable
  definition) and `layout.json` (node positions keyed by the workflow id, the revision and the node path). The
  closed JSON Schemas of both formats are linked from the **JSON** tab.
- The header shows the definition's **registry** release. The editor offers the handlers, roles and Skills of that
  release.

#### Design and validate a shared workflow

- **Design.** The canvas draws each loop as a container with its nodes inside:
  - solid arrows lead to the next node;
  - dashed **↻ outcome** arrows start the next iteration;
  - **⇥ outcome → exit reason** labels leave the loop through the matching port on its border, which leads on to
    the next node.

  Drag nodes to move them. Positions are a layout kept apart from the definition, and **Auto layout** forgets them.
  Moving nodes never adds a revision.
  Click a node to open its inspector:
  - **agents and tasks**:
    - the handler;
    - for agents, the role, the **Skill** revision it is bound to (pick another revision of that Skill), its tools,
      tool grants and resources;
    - the typed **inputs**, each marked *required* or *optional*, and the **outputs**. Each starts with the handler's
      defaults. Changing one makes the map explicit: it then replaces the defaults, so an optional input can be left
      out (for example the Writer's style guide), but a required one cannot. **Use the defaults** goes back;
    - one route per outcome: next node, repeat, or exit the loop.

    Hover an agent on the canvas to see its role, Skill and input and output maps.
  - **waits**: the event, the fields to correlate by, and the timeout;
  - **loops**: max iterations, entry node, the fields carried into the next iteration, and the exits;
  - **end nodes**: the terminal status of each exit reason.

  Click the empty canvas to edit the title, description and entry node. **+ Add a node** adds a node (inside the
  selected loop when a loop or one of its nodes is selected).

  Tick **data (derived)** above a saved revision to draw its data: one green ◇ node per state field or run input,
  worked out from the registry release's port maps. Nothing about these nodes is stored in the definition, and they
  are not steps of a run. Click **+** on one to expand it. It lists one version per node port that writes the field,
  and for each reader, the versions that can reach that read. Dashed lines join it to its writers and readers.
  Click **−** to fold it again. Dragging, folding and expanding are layout changes only, kept in the exported
  `layout.json`. Click a data node to open its versions and readers in the inspector. An edited graph shows the
  derived view again once it is saved or discarded.
- **Validation.** The definition is checked as you edit. Each problem names its field (for example
  `nodes.optimization_loop.nodes.experiment.next.candidate`). The node and edge turn red, and **Save** stays disabled
  until every problem is fixed. **Save** stores a new revision (saving unchanged content adds none), and the
  revision menu opens earlier ones. The **JSON** tab shows the definition as text: **Apply** puts your edits on the
  canvas.
- **New workflow.** **New…** in the sidebar starts an empty graph: give it an id, choose the registry release and
  the schema the release supports, and click **Create**. An id that exists is refused before anything is written.
  The new workflow is an unpublished draft, marked **draft** in the list.
- **Drafts.** **Save draft** keeps the graph as it is, complete or not, without making a revision. The banner says
  which revision the draft was started from; the saved revisions are unchanged. A draft is validated every time it
  is opened and it does not run. When every problem is fixed, **Save** publishes it as the next revision and the
  draft is gone. **Discard draft** drops it. If the draft or the workflow was saved elsewhere in the meantime, the
  save is refused, your copy stays in the editor, and **Reload** fetches the stored one.
- **Building a loop.** **+ Add a node** offers **loop** besides the handlers of the release. Select the loop to set
  its max iterations and entry node, add nodes inside it, and route their outcomes: to the next node, **repeat**, or
  **exit** with a reason. Each exit reason is listed on the loop with the node it leads to (**Add exit**).
- **Open bound Skill.** A saved agent node has **Open bound Skill** in its inspector. It shows, read-only, the Skill
  that this node of this revision binds: the node, handler, role and release, the Skill revision and its digest, the
  node's inputs, outputs and routes, and the package files. **Return to workflow** brings the workflow back as you
  left it (revision, tab, selection, unsaved edits). **Create draft** makes a separate Skill package draft from those
  bytes; saving it changes no workflow, release or run. An edited graph or a draft has no resolved binding, so the
  inspector says to save a revision first. See [SKILL_PACKAGES.md](SKILL_PACKAGES.md#bound-skills).

#### Run a saved workflow revision

- **Runs.** The **Runs** tab starts runs of the saved revision.
  - **▶ fixture** buttons run seeded fixtures on **synthetic data**: scripted models, synthetic sources, a fake
    GitHub and benchmark, and a clock you control. They need no credentials. With **autopilot** off, the run waits
    for you. The buttons are the fixture's own controls (for example **Merge the waiting PR**, **Push a changed
    head**) plus **Advance the clock 1 day** and **Continue**. Only the fixtures of the definition's registry release
    are offered.
  - **▶ Live run…** uses the real model, sources, benchmark commands and GitHub configured in `[workflows]`. Its
    form is prefilled with the fixture's inputs; replace them with real ones.
  - **▶ Run with these inputs** appears when the release ships no fixture for the graph (one you built yourself on a
    fixture release): type the run inputs as JSON, prefilled with the input fields of the release.
  - Each run is marked **FIXTURE · name · synthetic data** or **LIVE**, in the run list and in the run view, together
    with its pinned registry release.

  A run shows:
  - its status, active node, iteration (of at most N), attempts and retries, and the event it waits for and until
    when;
  - its exit reason and error code;
  - the graph with the visited, active and waiting nodes;
  - a trace per iteration, where each transition gives its outcome, its route and the *decision used* (the commit,
    baseline or evidence revisions). Click a row for the full record, or a node to see only its transitions;
  - artifacts, agent invocations (pinned skill and hash, tools, denied calls);
  - the external effects (PRs opened, answers published), each with its key, whether it was made or reconciled
    after a retry, and the provider's identity;
  - events in inbox order, with the account and the delivery that sent them;
  - the result. An end node's result is sealed before the run ends, and a restart reuses it.

  A live run waiting for a merge checks GitHub by itself. **Check the merge on GitHub** checks right away.

  **view as** above the run list chooses whose view of the run is shown:
  - **host (whole run)**, the default, shows the whole record;
  - **author** shows what the workflow's author may see. The reviewer's private reasons, the researcher's queries
    and the arguments of tool calls are replaced by `restricted`;
  - **reviewer** shows what a reviewer may see.
- Runs keep the revision, the registry release and the skill versions they started with. Deleting a workflow keeps
  its runs.

#### Data-flow workflows and the Data editor (schema 4)

The template **Profile analysis (native, schema 4)** is a small data-flow workflow: a trusted task projects a
kernel profile, an Analyst agent compares the projected latency with a goal, and an end node returns the result.
It runs on fixtures (a scripted model and synthetic data), or live once its Analyst is adopted onto a live model
profile (see **Runs** below). See
[WORKFLOWS.md](WORKFLOWS.md#native-workflows-schema-3--4-and-the-data-editor) for the format and the API.

- **The canvas** shows the operations on top, in the order of their routes from the entry, and the **data nodes**
  (▤) below. A solid arrow points to the next operation. Dashed data arrows point from an output to the data
  node it writes, or from a data node to the input that reads it. A
  collection, such as the profile's counters, stays one folded value on one port. Pinning a row shows it on the
  canvas and changes only the layout, never the definition. Operations and data nodes can be reached with **Tab**
  and opened with **Enter** or **Space**. A kind of node the editor has no special view for is drawn with its kind,
  ports and routes. Drag a node to reposition it (an open Loop by its title bar). It stays visible as you move it into
  empty canvas space to the right or below the graph.
- **Selecting.** Click a node or a data node to select it (an open Loop by its title bar): it is tinted and drawn
  with a solid blue outline and halo, in light and dark themes and at every zoom, above any other colour the node
  has (a warning, a run state). Marked nodes (Shift+ or Ctrl+click, or a rectangle dragged on empty canvas) get a
  dashed outline and *☑ marked*. A click on empty canvas (between the nodes, inside an open Loop's empty space, or
  past the edge of the diagram; not a port) selects nothing and unmarks every node, so the inspector shows the
  workflow again. With Shift or Ctrl held, such a click changes nothing.
- **Building the graph.** The Design tab is also the editor of a native workflow.
  - **Stencils** (left of the canvas) list a data node, every handler of the registry release and the control
    nodes (Loop, Decision, Branch, Merge, Fork, Join). Focus a stencil and press **Enter** to place it, or drag it onto
    the canvas. **Place into** chooses the Loop it goes into.
  - **Agents** is always a category of the palette, even when the release has no Agent (see *Agents placed in
    a workflow* below).
  - **Wire** by dragging from an output port or a data node to an input port, and from an outcome to the node it
    routes to. A connection between different types is refused with the reason. The inspector on the right has the
    same choices as menus, so everything can be done from the keyboard.
  - The inspector edits the selected node (ports, routes, a Loop's limit, feedback and exits, a Decision's arms) or
    data node (run input, literal or produced value). Renaming a node updates every reference to it.
  - **Group into Loop** puts the marked nodes (Shift+ or Ctrl+click, a rectangle dragged around them, or the box in the inspector) into a new Loop.
  - **Delete…** first lists what goes with the selection: its consumers, feedback, result bindings and routes.
  - **↶ Undo** and **↷ Redo** step through your edits (Ctrl+Z, Ctrl+Shift+Z).
- **Drafts and publishing.** Edits are checked as you make them. The problems are listed under the canvas and marked
  on their nodes and ports, and the status next to the toolbar says whether the graph can run and why not.
  **Save draft** stores the graph even while it is incomplete; a draft never runs. **Publish** stores a valid graph
  as the next revision. **Discard changes** returns to the stored draft or revision, **Discard draft** deletes the
  draft. If the draft was changed elsewhere, your copy is kept and **Reload the stored draft** is offered.
  **Export** downloads the saved revision as a project file, which **Import…** on the workflow list reads back.
- **Views.** **Combined** (the full view) shows control arrows and data connectors, **Data** dims the control arrows,
  and **Control** folds each produced value into its producer. **Main flow** shows only the main workflow:
  - Each Loop is drawn as one node. **⊞ N nodes inside** opens its body and **⊟ fold** folds it again.
  - A call node keeps its child folded until you expand it. Main flow remembers this apart from the other views, so
    a child expanded in the full view still starts folded here.
  - Data nodes are hidden, and so are the data ports of a node whose data are all hidden. The **▤ data** row of a
    node shows or hides the data it reads and writes that can be shown. A folded Loop offers only the values outside
    it. **−** on a shown data node hides just that one.
  - **Values** in the bar above the graph lists every data node by its scoped name (`Loop / value`), unconnected ones
    included. Tick one to show it by itself; a value inside a folded Loop opens that Loop. Untick it to hide it again.
  - The bar counts what is folded. **Expand all** opens every Loop and child workflow and shows every data node;
    **Fold all** folds them all again. Each is offered only when it would change something; the same applies to
    **Fold all** / **Expand all** under **More**. In a replay they act on the replayed revision.
  - Main flow keeps node positions and sizes of its own, so adjusting a node there leaves the full view as it was.
    The canvas expands to include cards moved above or left of the original diagram. **Fit to graph** shows them together.
    Drag the lower-right corner of any operation, agent, Loop or data card to resize it, or select it and enter
    **Width** and **Height** in the inspector. Double-click the corner or choose **Reset size** to restore the
    automatic size. Cards stay tall enough for their ports and fields, and open Loops always enclose their contents.
    Resizing supports Undo and Redo and saves with the layout, without changing what the workflow runs.
  - The selection is never left on something Main flow hides. Entering Main flow, folding a Loop or **Fold all**
    moves it to the folded Loop around it (a hidden data node is deselected). Selecting a hidden node later, for
    example from a diagnostic or a held stop, opens what hides it.
  - **Full view** returns to Combined. Editing works as in the other views.

  Main flow, **Fold all** / **Expand all**, the zoom buttons, **Zoom to selection** and **Fit to graph** change the
  layout only: they never create a revision.
- **Designer bottom bar.** Choose Main flow, Combined, Data or Control from the view dropdown. Use **−** and
  **+** to zoom, **Fit** to see the whole graph, or **More → Zoom to selection** to focus on the selected card.
- **Right-click empty canvas space** to fit the graph or add an Agent or data card at that spot. **Tidy layout**
  restores automatic positions and sizes and fits the graph in one undoable step. Main flow has its own layout;
  Combined, Data and Control share one. Tidy keeps folds and pinned fields. In Main flow, right-click a node to
  show or hide connected data, a Loop to fold or expand it, or a data card to hide it. You can also focus the
  canvas or a card and press Shift+F10.
- **View data flow only.** Right-click a node, a Loop or a data card (or focus it and press the Menu key or
  Shift+F10) and choose **View data flow only**. The canvas then shows just that item and what it is connected to
  through data:
  - For a node or a Loop: the data it reads and writes, the nodes that produce what it reads and the nodes that read
    what it writes.
  - For a data card: the nodes that write it and the nodes that read it.

  Control routes and every other node are hidden. Values that Main flow hides, and nodes inside a folded Loop, are
  shown anyway; a Loop appears as one node. The bar above the graph counts what is shown, or says when the item has
  no data connections. You can select and inspect, zoom and pan; positions and sizes are locked (no dragging, no
  resize grip, no Width / Height fields). Right-click another item there to switch to its flow. **← Back** (or Esc)
  returns to the view you had, with its pan, zoom and selection. Opening the menu does not scroll the canvas.
  The view itself is temporary and never stored in the layout. Edits you make in the inspector while it is shown
  (a name, a binding, a setting) are real edits of the workflow and are kept as usual. Switching between design and
  a run replay, choosing another run, or reloading the workflow leaves the view.
- **Replay run** (in the toolbar) draws a finished or running run on the revision it pinned, read-only. Choose the
  **Iteration** (and the **Loop**, when the graph has several). Each node shows whether it ran, was skipped or is
  pending, the route it took, and the exact value each port read in that iteration; a later value is never shown
  in its place. Next to a node's run state, its subtitle is shortened (…) to fit; the node's tooltip shows it whole.
  Choose **off (edit)** to return to the editor.
- **Rows of a collection.** Select a collection's data node to list its rows, filter them and pin some to the
  canvas (layout only). **Preview** then **Commit as a new revision** exposes the pinned rows to a consumer through
  a projection task; a selection the release does not serve is refused with the reason.
- **Open bound Skill** on an Agent node opens the Skill that node binds, read-only, in the Skill package editor.
  It is offered for a saved, unedited node; an edited graph says *unsaved graph: no resolved binding*.
- **View as** (in the header) switches between the **simulated** observers of the registry release. In the profile
  demonstration the *author* sees public fields, and the *reviewer* also sees reviewer-only fields, such as the
  profile's trace reference with its digest. The Analyst sees neither: it only ever gets its projected input. A
  field the observer may not see shows **🔒 restricted** and has nothing to add, edit or remove. Switching the
  observer reloads every value as the new observer sees it; nothing read or typed as the other one stays.

#### Inspect and edit data values and types

- Click a data node to open the **Data editor**:
  - **Structure** shows the type: fields, units, required and nullable flags, and restricted fields (🔒).
    **Draft a change…** checks a draft record type against the revision shown. It lists each change, whether it
    is compatible, the ports a breaking change affects, and the saved examples it would invalidate. **Save type
    revision** saves the checked draft as the type's next revision, in a new release of the family. Saving adopts
    nothing. The note under the draft names the release and says whether adopting it would be refused, and at which
    ports. **Adopt in this workflow** then makes a new revision bound to that release. An incompatible change, such
    as another unit for a required field, is refused with the ports it affects, and nothing is stored. Earlier
    revisions and their runs keep the release they pinned.
  - **Values** holds the versioned inputs and examples of a run input. Choose a stored version, **a new value…**,
    or a fixture under **or import** and click **Import as a version**. Each field has its own editor: a number
    with its unit, a choice, rows you can append or remove, map entries, a Markdown document (shown as text, never
    rendered; its media type is fixed by the type) and an artifact reference.
    - Zero, false, the empty text, an empty list, null and an absent field stay different. An optional field has
      **✕** to remove it (*absent*) and **+ add** to give it a value. **null** is offered only for a field the
      type declares nullable. Nothing is filled in for you: a new row or field starts unset and says **required**
      until you enter a value (for the empty text, click **set ""**).
    - A number is kept as you type it. Text that is not a finite number (nothing, `-`, `1 2`, `Infinity`) is
      marked next to the input, and **Save as new version** is disabled until it is corrected.
    - A stored value the type does not allow (a null in a non-nullable field, text where a number belongs) is
      shown as it is with an **invalid** mark, never silently replaced.
    - **Save as new version** stores an immutable version, and an author's edit keeps the reviewer fields as they
      were. The server's refusal (for example `INVALID_VALUE` with the field's path) appears in the header.
    - Below, the value observed in the selected run is shown read-only. **Create simulation copy** stores it as
      a separate value with its own origin and identity; a simulation copy can never start a live run.
      **Correct this value…** opens an editable copy: change it, give a reason, and **Submit correction** stores
      the edited copy with the run and the data version it corrects. Both become a version of a run input of the
      same type, so they are offered for any data node whose type a run input has, and the editor says why not
      otherwise. An artifact reference the observer may read has **Resolve**, which fetches its bytes.
  - **Mapping** shows what each consumer of the data node receives. For a consumer served by a projection, tick
    the rows it should get, in the order it should get them (**↑** moves a row up). The rows offered are the ones
    the registry release can select, plus those of the chosen sample value. **Preview binding** shows the actual
    projected value, computed on the server by the same function the run uses, or the diagnostics that would stop
    a run before any model call. A preview is removed as soon as the selection, the sample, the revision or the
    observer changes. **Commit binding** saves a new workflow revision bound to the reviewed registry release that
    projects exactly that selection. Earlier revisions and their runs keep their own binding. A selection no
    reviewed release serves is refused. A release that also changes a type the graph uses incompatibly (for
    example a latency unit) is refused too, and the message names the change and the ports it affects. A
    consumer that reads the data node directly says *no registered
    projection serves this consumer*.
  - **History** lists the 20 newest runs, each with the first characters of the SHA-256 of the version of this
    data node it holds. Click a row to select that run. **Compare** another run with the selected one to see the
    changed pins, the changed projection, the first differing value, and whether the Analyst's input bytes
    differ.
  - **Lineage** shows the producer, the consumers and each version's origin, operation id and digest.
- Click an operation to see its kind, handler, ports and routes, and, for the selected run, the input each agent
  call captured with its SHA-256 and the **Skill loader receipt** (the Skill, the package and its digest).
- **Runs** starts a run of the revision shown. Choose the **world** (a fixture: its scripted model and seeded
  inputs) and, for each run input, where its value comes from: the fixture, a stored version, or **typed here** in
  the same editors as under Values. Editing a value makes it a typed input. A typed input carries only what the
  observer can see. For each run the tab shows the pinned identities (product, schema, workflow revision, registry
  release), the bindings, every data version, and each agent invocation with the captured input, its SHA-256 and
  the Skill loader receipt. A run whose projection rejects its input fails with `invalid_input` and makes no model
  call. Fixture runs are labelled **SYNTHETIC**.
  - **live model calls** (when the Agent leaves are adopted onto a live model profile, below) runs the revision
    with real model answers. It needs typed or stored inputs, never a fixture's, and the run is labelled **LIVE**.
    Each call spends the provider account's credits. Enable calls until restart in **Agent Studio → Runs & history
    → Launch → Live model calls**, or set `[workflows] live_models = true` in `config.toml` for the startup default.
- **Unsaved work.** An edited value, a schema draft, a correction and typed run inputs are unsaved until you save or
  submit them. Changing the observer, the revision, the node, the view or the tab then asks first: **Save** (for
  an edited value), **Discard** or **Cancel**. Commit binding keeps the inspector open on the new revision.
- **Errors.** A request that fails (a save, a preview, an export, a delete, loading a run, storing the layout)
  shows the server's code and message in the header.
- **The demonstration**:
  1. Add the template (revision 1, `profile-demo@1`). On **Runs**, choose the world **profile-expanded** and click
     **▶ Start run**. The Analyst gets bandwidth only.
  2. On **Design**, open **source** → **Values**, choose **profile-expanded** under **or import** and click
     **Import as a version**.
  3. Open **visible** → **Mapping**, tick `l2_hit`, click **Preview binding**, then **Commit binding**. This makes
     revision 2 on `profile-demo@2`, which is identical to the supplied `workflow-B.json`.
  4. On **Runs**, start **profile-reordered**. The Analyst gets bandwidth, then L2 hit rate, in selection order.
  5. Start **profile-initial**. It fails on the missing `l2_hit` row, with no model call.
  6. On **Design**, open **visible** → **History**. Click the row of the **profile-reordered** run to select it,
     choose the first run (**profile-expanded**, revision 1) under **Compare**, and click **Compare**. It shows the
     changed `requiredIds` and the first differing value, `visible.counters[id=l2_hit]`.

#### The component library

**Component library** (under the Skill packages in the sidebar) lists what this host can put into a workflow:
Skills, Agents, workflows, data types, examples, models, tools and stencils. See
[WORKFLOWS.md](WORKFLOWS.md#the-component-library) for the rules and the API.

- **Find.** Search names, descriptions and types, and filter by kind and status. Archived revisions are listed only
  with **archived** ticked.
- **Inspect.** Click a component. An Agent shows its role, Skill, model, typed ports, outcomes and tools. A Skill
  shows each revision with its package, digest and files, the releases that permit it, and its **callers**: the
  Agent nodes of head revisions that bind it, and the older revisions that did. **Open bound Skill** opens the Skill
  as that caller binds it.
- **Fork a workflow.** On a saved workflow, type a new id next to **Fork as** and click **Fork into a draft**. The
  head revision is copied into an unpublished draft under that id and opens in the editor. The original does not
  change, and the library shows what the fork was made from.
- **Revise a Skill.** Open a bound Skill from a caller, **Create draft**, edit, **Save** and **Check**. The
  draft's Export tab shows this host's order of test and publication. The host test step is not offered: there is
  no candidate release to run the draft through before it is published. **Run host test…** says so, and nothing
  is written. The draft is
  then listed under **Drafts forked from this Skill**. **Publish revision** stores the checked snapshot as the next
  revision (`name@2`). Publishing changes no workflow: every caller still binds what it did. Clicking it again for
  the same snapshot (for example after a lost reply) returns the same revision; nothing is published twice.
- **Adopt it at a caller.** On the new revision click **Adopt at a caller…**, choose the workflow and tick the Agent
  sites yourself (none is ticked for you). **Preview adoption** shows the exact change on the head revision: the
  JSON paths, the Skill and digest before and after at each site, whether the contract (ports, outcomes, model,
  tools) differs, sites that were not selected, and anything that prevents it. **Commit adoption** stores a new
  revision of that workflow and a receipt. If the workflow changed since the preview, the commit is refused: preview
  again. Other callers, earlier revisions and earlier runs keep their Skill. To go back, adopt the earlier revision
  the same way.
- **Archive** hides a revision from new use. Where it is already bound it resolves as before.
- **Model profiles.** Click a model (for example **scripted**) to see each revision: its adapter, capabilities
  (structured output, tool calls, input types), limits, the releases that bind it to a role, and its callers. The
  shipped profile is marked **scripted · offline**: only the model reply is scripted, and it needs no credential.
  - **New revision from …** opens a form made from the adapter's own options. A value the adapter does not accept
    is marked at its field and nothing is created.
  - **Adopt at a caller…** works as for a Skill. The preview compares what the Agent node requires of its model
    with what the revision provides. A revision that lacks something is marked **incompatible** with what is
    missing, and **Commit adoption** stays disabled.
  - A compatible revision that no release binds to the role yet shows **Approve … for …**. Approving registers
    that release and previews again; the workflow changes only when you commit.
  - Earlier runs, and callers that did not adopt, keep their own model settings.
  - **A live profile.** Choose the adapter **agent-cli**, a provider (opencode, codex or antigravity) and a model
    (empty: the provider's default), then create the revision. It is marked **live · provider / model**. It uses the
    CLI's own login on this host and stores no secret. Tool calls are always off for it.
  - **Check** calls the revision once with a small test input, outside every workflow, and shows the requested and
    the observed model, whether the reply was valid, and the limitation that the provider names no fixed model
    build. A scripted profile is checked offline. A live check needs `live_models = true`.
- **Visible to** (on a workflow) restricts it to principals that read reviewer material. For everyone else it is
  absent everywhere, including a Skill's callers and their count. **View as** switches the simulated principal.

#### Agents placed in a workflow (the Agent stencil)

You can add an Agent to a schema-4 workflow and configure it in place. You don't need to create or freeze it
somewhere else first. (In an Agent Studio project, **＋ New Agent** makes a reusable Agent of the project instead:
see the Designer under [Agent Studio](#agent-studio-design-run-and-debug-typed-agent-workflows).) The **Agents**
category of the palette has three ways in:

- **＋ New Agent** places a new Agent node. It starts with the host's agent CLI as its model, the default Skill and one
  output `result`, written by the outcome `done`. It uses a text type when available. Drag it onto the canvas, or press **Enter** to place it.
- **Existing Agent** lists the Agents this workflow already places and the Agents of its release. Placing one
  of this workflow's Agents again adds a second node of the same Agent. A change to its spec applies to both nodes.
  **Make a separate Agent for …** in the inspector gives one node its own copy.
  Deleting the last node keeps the Agent for reuse. You can remove an unused Agent from the palette and undo that removal.
- **Agent from Library…** lists the Agents that other published workflows place (and the Agents of this release).
  **＋ place** copies the Agent's whole spec into this workflow as a new Agent of its own. An Agent whose port types
  this release lacks can't be placed here, and the list says which type is missing.

Selecting an Agent node opens its form in the inspector:

- **Name**, **Role** (who the Agent is), and **Instructions** (what it does with its inputs). Each field is saved
  when you press **Enter** or leave the field. The host adds the inputs, outputs and outcomes to the prompt itself.
- **Model.** Choose a live profile and select the **Provider** and **Model**. If an imported Agent uses a scripted
  profile, switch it to a live one before running. Limits and capabilities are under **Output, limits and
  capabilities**. A setting the adapter fixes, such as tool calls, is shown but can't be changed.
- **Skill**: the reviewed package added to the prompt. The default is `workflow.agent@1`; the Skills of the
  host's releases are offered too.
- **Tools and permissions**: none by default. The Agent answers in a fresh session in an empty folder. Workflow tool
  settings don't restrict the provider CLI's own permissions. You can opt into the host's two read-only source
  tools, **sources.search** and **sources.read**, and then tick the source collections it may read. These are the
  collections your administrator lists under `[workflows.sources]` in `config.toml`. The host runs each tool call
  for the Agent (the model only asks), checks it against what you ticked and records it in the run, allowed or
  refused. A collection this host doesn't configure is flagged, and a live run is refused. Nothing else is offered
  (files, commands, the network, other agents, publishing), because each would need an approval a workflow Agent
  can't ask for. Use a Team for such work.
- **Inputs** and **Outputs**: typed ports, using the types of the release. Each input can be required or optional.
  Adding an output creates its data node on every node of this Agent.
- **Outcomes**: the answers the Agent can give. Each one ticks the outputs it writes. Where each outcome continues
  is set in the node's **Routes**, as for any node. Wire the inputs in the node's **Inputs**, as usual.
- **AGENTS.md files**: tick **Choose the AGENTS.md files this Agent is given**, then add files in order (↑ ↓ to
  move them). Each is a library AGENTS.md revision (its text is copied into the workflow, so this revision keeps
  it), one you **Write** in place, or a Markdown file of this server you **Import** (it becomes a library
  revision: you confirm its name, and a name another library file has is only revised if you tick so). Files you
  put under **The workflow's shared files** are given first to every Agent that ticks
  **Inherit the workflow's shared files first**. **Turn off the agent CLI's own AGENTS.md discovery** (on by
  default) keeps the CLI from loading the AGENTS.md files it finds itself; Codex still reads
  `$CODEX_HOME/AGENTS.md`, and Antigravity, OpenCode in server mode and remote machines can't turn it off.
  **Preview** shows the exact text the Agent's calls get; a library revision in both lists is given once, and an
  Agent gets at most 30 files (shared ones included). In the **Library**, **＋ AGENTS.md file** creates a library
  file (write it, or read a Markdown file of this server); open one to see each revision's Markdown, digest,
  origin and the workflows that give it, and add a **New revision**. Workflows keep the text they copied until you
  add the new revision to them.

Problems are checked as you edit, and each one is shown under its field (for example, empty instructions or a
type the release lacks). You can't publish until they're fixed.

A placed Agent only runs **live**. Fixture runs are refused (`AGENTS_LIVE_ONLY`) even when the Agent is in a called workflow. Live runs also refuse
a scripted profile or a host with live model calls off (the inspector says so). Each run pins the exact revision
of the Agent. Its run record lists the Agent's role, Skill package digest, model profile and the model the
provider reported. A later edit is a new workflow revision and never changes an earlier run. **Export** and
**Import…** carry the Agents with the workflow.

#### Composite Agents (a workflow called as an Agent)

A schema-4 workflow can call another saved workflow as one of its nodes, a **Workflow Agent** (⧉). The node names
the exact child revision (`round-cycle@1`). Its inputs, outputs and outcomes are the child's run inputs, End outputs
and declared returns. See [WORKFLOWS.md](WORKFLOWS.md#composition) for the rules and the API.

- **Try it.** Choose the template **Optimize (composition: three levels, schema 4)** and click **+ Add**. It
  installs three workflows: `optimize@1` calls `round-cycle@1`, which calls `candidate@1`, whose two Agent leaves
  (Analyst, Implementer) do the work. Run it with the fixture **optimize-default**. It completes `target_met` at 69 µs after two outer rounds and three inner attempts.
- **Build one.** A new schema-4 draft takes its `returns` from the End you place (editable in the End's inspector).
  Place an Agent, choose **Implementation: Workflow**, pick a child and revision, and click **Use here**. The node
  takes the child's inputs, outputs and returns as its ports. This works in an unsaved draft and inside a Loop
  body. **Create a child from its ports…** on a Task or Agent node makes a new workflow with that node's public
  ports and calls it there. In a draft that was never published (or has unpublished edits), the child is stored
  at once and the working copy calls it: save the draft or publish to keep the call. **Use as Agent…** on an
  eligible workflow (one End, declared returns) lets you choose a caller and a site to call it from. Only a part
  with one exit becomes a child: its only return is `completed`.
- **Open a call.** Select a Workflow Agent node. The inspector shows the child revision, its interface and its call
  hierarchy (each level collapses and expands; **open** shows that call). Double-click the node (or press Enter on
  it) to open the pinned child read-only on the canvas, or use **Open child**. **Expand** lists the child's nodes
  inside the call box, whose ports stay the child's interface (the child's edges and data, and the calls inside it,
  are shown when you open it). The breadcrumb (`optimize › tune/roundAgent › round-cycle@1`) goes back up one level
  per segment. Going back to any level selects and focuses the call node you left it through. Which calls are expanded and
  which child was open are kept in the layout, so they come back after a reload and an export / import. A call node
  has no bound Skill: only the Agent leaves inside the child offer **Open bound Skill**, which resolves the Skill
  through the full path of calls (`optimize/tune/roundAgent → round-cycle/attempts/build → candidate/analyze`).
- **Edit a shared child.** The child view offers **Fork** and **Edit as draft**, and lists the callers you may see.
  Each caller site can adopt another revision from there.
- **Change revision…** on a call node previews adopting another child revision at that one site. The preview shows
  the nodes that differ, the dependencies, the grants before and after, and whether the interface changes.
  **Commit** stores a new revision of the caller. Earlier revisions, other call sites and runs already started keep
  the child they pinned.
- **Implementation: Skill | Workflow** switches a Task or Agent node to a child workflow, or a Workflow Agent back
  to a Skill (choose a registered Agent or Task handler). Pick the workflow and revision (or the handler), then
  **Preview**. The preview shows the child's call hierarchy and the dependencies before and after. A leaf outcome such as `done` is never carried over to the child's
  returns (`completed`, `partial`). The preview asks you to choose a destination for each return (a node, or
  inside a Loop body *repeat* or *exit*), and to bind any
  input or output that does not fit. Then **Preview with this repair**. **Commit** is possible only when the
  preview has no errors. **Keep as draft** saves an incompatible change as the workflow's draft with its errors,
  so you can finish it on the canvas. The saved revision keeps running meanwhile.
- **Extract as Agent.** Mark top-level nodes, or nodes of one Loop body (Shift+click), then **Extract as Agent**. Name the new child and
  **Preview**. The preview shows the entry, the exit, the values the child reads and returns, and the Agent leaves
  that move with their Skills and grants. A selection that cuts a Fork from its Join (or a Branch from its Merge) is
  refused, and the preview lists the missing nodes with a button to mark them too. So is a selection across scopes,
  or one that would cut the Loop's feedback edge (a marked node that repeats or exits the Loop). The preview also
  lists the affected callers. **Commit** stores the child as
  revision 1 and the caller's next revision, which calls it in place of the nodes.
- **Follow a nested run.** In the run view, **Invocation tree** lists every child invocation with its workflow
  revision, status, full path and the return its caller consumed. Click one to see the caller's iteration, its own
  iteration, the active node, the call inputs, the versions written back to the caller, retries and steps, with a
  canvas of that child. Each call is selected on its own. **Back to the root run** returns. A child you may not see is shown as a placeholder without its name or steps.
- **Who may call what.** You can only call a workflow you may see, together with everything it calls. A hidden
  one is "not a workflow you may call" when you save, import or preview. A run that would reach one is refused
  before it starts. If a child becomes hidden while a run waits, the caller stops `failed` / `access_denied` instead
  of starting it or using its result. In the run and its export, a hidden child shows as **restricted**.
- **Limits.** At most 8 nested calls, and 100 node activations per run tree. A tree that would exceed the budget
  stops `blocked` with `root_budget_exhausted`. A workflow that another workflow calls cannot be deleted. Delete or
  switch its callers first.

## Agent Studio (design, run and debug typed agent workflows)

Build repeatable workflows, coordinate teams of agents and inspect what happened at each step.

#### Which Studio section should I open?

Use the three linked boxes in the activity bar to open Studio. Choose a section beside the title.

| Section | Use it when you want to… |
| --- | --- |
| **Projects** | Keep workflows and their components together in a project library. Use **Designer** to connect steps or [Task Forces](#task-forces) to divide work among several workers. |
| [Teams](#agent-systems-teams-of-agents) | Give agents different jobs and let them delegate, hand off work or review one another's answers. |
| [Workflows](#workflows-versioned-durable-agent-workflows) | Design and run a shared sequence of steps with defined inputs and outputs outside a project. |
| **Skill packages** | Write, check and share instructions and supporting files for a task agents perform often. |
| **Component library** | Inspect shared revisions and see which workflows use them before making a change. |

Only **Projects** has a separate library for each project. The other four sections are shared across workspaces. Studio remembers the last workspace in this browser.

#### Try a case

New to Studio? Start with [checkout timing](#check-a-checkout-latency-budget) in **Projects**. You can run it without a model and see why a request went from 242 to 277 ms. Each walkthrough stands on its own.

| Decision | Studio feature | What you can try |
| --- | --- | --- |
| [Did checkout exceed 250 ms?](#check-a-checkout-latency-budget) | Projects → Designer | Import a working calculation and compare two traces. No model required. |
| [Can we publish a speed claim?](#review-a-release-claim-with-a-writer-and-critic) | Teams | Give two agents different responsibilities and inspect the draft before review. Requires a configured agent. |
| [Can QA sign off on a price change?](#coordinate-checkout-tests-before-qa-sign-off) | Projects → Task Forces | Run parallel checks with a human approval step. The local practice team uses simulated replies. |

#### What does each project component do?

Start with a **Workflow**. Add other components as the task requires. For example, a release notes workflow could take a change summary, ask a writer to draft a paragraph and send the draft to a reviewer. The table shows what each component contributes to that example.

| Component | Purpose | Release notes example |
| --- | --- | --- |
| **Workflow** | Connects steps and routes their results. | Send the draft to review, then return the approved text. |
| **Agent** | Performs a job using its instructions and selected resources. | Draft the customer announcement. |
| **Role** | Names a responsibility that policy rules can refer to. | Identify the reviewer. A role alone grants no permissions. |
| **Model** | Selects the provider adapter, model and settings an agent uses. | Choose the model that writes the first draft. |
| **Skill** | Packages a reusable procedure and supporting files. | Apply a checklist for checking claims against evidence. |
| **AGENTS.md** | Supplies standing instructions to agents. | Use the project's product names and avoid internal abbreviations. |
| **Source** | Identifies a folder and the files available to source tools. | Make published change logs available as evidence. |
| **Tool** | Defines an operation an agent can call. | Search the change logs for a feature name. |
| **Policy** | Limits permitted operations and how often an agent can run. | Allow the reviewer to read evidence and prevent writes. |
| **Type** | Defines the shape of data passed between steps. | Require a title and a summary in every draft. |

> **Example: Plan a release notes workflow.** As a workspace admin, choose **Projects → New project**, enter `Release notes` and select **Create**. In Designer, use **Add input** for the change summary. Select **End** to inspect the result settings. Choose **Save draft**, then **Validate**. You now have a saved draft and a list of what to configure before running it.

![The Release notes project with the node palette, starter End node and inspector](guide/images/studio.png)

#### Navigate Studio

Returning to Projects during the same Studio visit keeps your draft, selection and canvas view.

The header is one compact row in every section. **Hide list** / **Show list** folds the list on the left
(the team list in Teams). Every list and side panel with a divider can be resized by dragging the divider or
by focusing it and pressing Left or Right (Shift for larger steps). Home restores the default width. Studio
remembers the widths and, for the Teams list, whether it is folded. Secondary actions sit under **More** menus,
which close with Escape.

- **Projects → Task Forces.** Give a manager an objective, reuse a role across several workers and follow
  each assignment through its own project workflow. See [Task Forces](#task-forces).
- **Teams.** Choose **Teams** or **Open Teams** on the welcome screen. No project is required. Select
  a saved team, or choose a template and **+ New**. See [designing teams](#agent-systems-teams-of-agents). Select a node to edit its role, instructions, model, skills
  and permissions. **Find agent** scrolls to a node; choose **Team settings** there for the entry and limits.
  **Hide list** folds the team list. The team list and the inspector have dividers that you can resize and fold.
  The graph fits its box by default (never above 100%, so no box is cut off). **100%** shows it at full size
  with scroll bars, and **Fit** fits it again. Dragging and linking work at any scale. **Legend** explains the
  shapes and lines and remembers whether it is open. You can also focus the graph and scroll with the arrow keys. Edits autosave. If a save fails, reopen the team in the same tab and correct the unsaved
  fields before reloading.
- **Teams → Deploy & runs.** [Start a run](#deploying-and-following-a-run) here or open one from history,
  including runs started before the original activity was retired or from a discussion. Use **Approvals** to inspect a waiting turn, add a note and approve or stop it. **Stop**
  cancels an active run. **Graph**, **Result** and **Steps** jump within the selected run; they stay at the top
  while you scroll. Opening Deploy & runs folds the team list to a thin strip so the run gets the width.
  **Show list** (or the strip) opens it again, and **Design** keeps its own choice. The task box, **Hide history**
  and **Run** share one row. **Hide history** frees space for the graph. Use **Show history** to expand it
  again; its divider is resizable. Returning to Teams from another Studio section reopens the selected run.
  If it was deleted elsewhere, Teams opens the newest remaining run or shows **No run yet**.
  **Design** edits the current team; each run keeps its original team snapshot. Discussion links still open
  the corresponding run in **Teams**.
- **Workflows.** Open a shared workflow or add, import or create one. **Hide list** gives the graph more room.
  One toolbar holds the title, the views, the revision, the status and (for older workflows) Save. **More**
  holds the registry, **Export** and **Delete**. The canvas toolbar keeps the view, zoom and replay controls
  visible. Its own **More** holds Fold all, Expand all, Group into Loop, Extract as Agent, Delete and the legend.
  Switching sections keeps the current editor open. If you replace a workflow with unsaved changes, you can
  cancel, discard, or save a draft when available. Apply raw JSON before saving it.
- **Skill packages.** Create, import or edit a shared draft. When leaving with unsaved operations, choose
  **Save**, **Discard** or **Cancel**. From a workflow, **Open bound Skill** shows the read-only package.
  **Create draft** makes an editable version without changing the binding. **Return to workflow** takes you back.
  In a draft, **Details** shows or hides the package's identity (name, origin, token; hidden by default, and
  remembered), and **Side panel** hides the diagnostics, review and export panel so the editor gets the width.
  In the read-only view, the binding block folds; Studio remembers whether it is open.
- **Component library.** Inspect shared revisions and callers. **Open caller**, **Open bound Skill**, **Open draft**
  and **Open workflow** stay in Studio. For components in the selected project, choose **Projects → Library**.
  The list is resizable and foldable from its divider. A selected component shows a header with its name, kind,
  and status (with **Open workflow** for a workflow), then titled sections: Properties, Provenance, and
  Fork and visibility. The project's **Library → Catalog** uses the same layout, and its component list is
  resizable too.

#### Create and manage Studio workspaces and projects

- **Projects** is the local designer and debugger for typed workflows. Project agents answer through deterministic
  local test providers. See [AGENT_STUDIO.md](AGENT_STUDIO.md).

- **Workspaces.** A workspace holds its own projects, components, runs and people. The first time you open
  **Projects**, Agent Studio sets up your **Personal** workspace by itself (or the default workspace your
  administrator configured), so you can choose **New project** right away. If that fails, the reason is shown with
  **Try again**. With a single workspace there is no workspace picker; it appears beside **Project** once you have
  two or more. **Settings → New workspace** creates a named workspace (lowercase letters, digits, `-` and `_`, at most 48)
  and opens it. It only makes new workspaces: a name that is already taken, even by another tab a moment earlier, is
  refused and the picker lists that workspace without opening it. If you close Settings while a workspace is being
  created, it still appears in the picker and you stay where you are. The names `personal` and `default` are kept for
  your Personal workspace. A workspace that was named
  `personal` before is shown as *personal (separate workspace)*. If the workspaces or a workspace's projects cannot
  be read, the welcome screen says why and offers **Try again**. A workspace made by an older version is never changed by itself: it shows *needs an update*, and
  **Settings → Update** brings it up to date (the same as **Initialize** before). Settings also shows the acting
  principal. **Apply token** changes the principal for this tab and closes the current project; clear the token
  and apply to act as the workspace owner again. **Reset workspace…** deletes every project, component, revision
  and run of the selected workspace after you confirm, and starts it empty; other workspaces are not touched.
  **Settings → Advanced** shows the technical details: the store name, its database file
  (`agent-studio/<store>.sqlite3` in the state directory), the schema, and why a workspace cannot open.
- **Remove a project.** Select the project and choose **Settings → Remove project…**. Project
  administrators can confirm once runs and discussions have finished. This removes access for everyone and discards
  unsaved edits. The project cannot be reopened; its stored records remain until the workspace is reset or deleted.
- **Delete a workspace.** The workspace owner can choose **Settings → Delete workspace…**, also while the workspace
  still has projects. Type the workspace name to confirm. This permanently deletes the workspace with all its
  projects, components, revisions, runs and records, discards unsaved edits and returns to the default workspace.
  Other workspaces and your folders are not touched. Deleting is refused while a run, a mission or a Copilot answer
  in that workspace is still going: finish or stop it first. The default workspace can be reset but cannot be
  deleted.
- **Projects.** Choose **New project** (in the header, or on the welcome screen), enter a name and select **Create** (workspace admins). The Designer opens a saved root workflow
  draft with the same name, no inputs and one unconfigured **End**. **Add input** creates a run input in the Data
  editor. **Add Node** focuses the searchable palette. Choosing an End stencil configures the existing End.
  You can **Save draft** while the graph is incomplete. **Validate** shows what to fix before you can freeze and
  run it. Use **New** for another workflow in this project or **Open…** to switch workflows. The **Project**
  picker opens the project's matching workflow, or its first available workflow. The picker and **New project**
  are available even with the main sidebar hidden.
- **New Project / Agent: describe a project and let an agent plan it.** The two-line **New Project / Agent** button
  beside **New project** (also on the welcome screen; workspace admins) opens the Project Agent. Choose the agent CLI
  that answers (and a model and reasoning level) and select **Start**; nothing is sent before. By starting, you agree
  that each message goes to that CLI on this host, together with the conversation so far and what Studio's workflows
  can do. Describe what you need in your own words, then:
  - **Discuss**: the agent answers, says what is unclear or not possible, and asks a few questions. Each question
    offers answers to choose from (one, or several where it says so) and a field to type your own answer instead or as
    well. **Send answers** sends what you chose and typed (unanswered questions are left to the agent); **Send answers
    and plan** also asks for the plan. You can always write freely in the message box instead.
  - **Plan project** asks for the plan of the whole project: its name and summary, each workflow with what you give
    it, what you get back and its steps, and the Agents with their instructions. Studio checks the plan before you see
    it and sends problems back to the agent to fix; a plan that still has errors shows them, with **Ask the agent to
    fix**. Nothing is created yet.
  - **Create project** (after you check or change the project name, and choose whether the new Agents answer with
    the chosen CLI or the local test model) creates the project: its Agents are frozen and every workflow is saved as
    a draft. The Designer opens the first one; freeze and run each as usual. **Discard** closes a plan.

  The conversation is kept in the workspace: reopening New Project / Agent continues your latest open conversation,
  **New conversation** starts another, and **Earlier conversations** lists them (one that created its project offers
  **Open project** until the project is removed). When you refine a plan, the agent receives the latest valid
  plan you have kept open, including its workflows and Agent instructions. If a send fails, retrying the same
  message in the panel reuses the original request. You can close the panel or switch workspaces while a project
  is being created; it will stay in its original workspace without taking you back there.
  A workspace made by an older version needs an update in Settings first.
- **Coming back.** After a reload, Agent Studio opens the same workspace, project and component again, and a workflow
  keeps its selection and viewport.
- **Inspecting IDs.** Studio shows names and revision numbers for components and numbers each run in its history.
  Expand **Technical details** to see or copy IDs and hashes, including the handler, role and Skill IDs for
  a selected Agent. Select the heading again to hide them. You can also focus
  the heading with Tab and press Enter to open or close it.

#### Organize and configure project components

- **Library → Components.** Pick a [component kind](#what-does-each-project-component-do), name it and **Create**.
  Projects without workflows open here. You can build reusable components before creating a workflow. Creating or
  opening a workflow takes you to **Designer**. **Library → Catalog** searches the project by kind and status,
  shows revisions and callers, and lets you manage archives. **Open caller** opens the Agent in Components.
  Edit the draft, **Validate** (every problem points at its field), **Save draft**, then **Freeze revision**. A
  revision never changes; editing again opens a new draft from it. **Dependents** shows who pins the revision.
  **Archive** hides a component from pickers without breaking anything that pins it.
- **Categories.** In **Library → Components**, select **#** beside any definition and type or choose a category.
  Then select **File** (or **Move** if it already has one). **Clear** removes its category. Use **By kind** or
  **By category** above the list to group definitions, and the category menu to show one category or only
  **Uncategorized** definitions (the built-in group is shown as *— Uncategorized —*, apart from any category you name
  that way). When a shown category has no definitions left, the list shows all categories again. Categories belong to the project and are kept when you export and import it.
  Filing a definition does not change its drafts or revisions. Existing projects start uncategorized.
  The Designer's palette groups its **Definitions** by the same categories, *— Uncategorized —* last. Searching the
  palette for a category name lists that category's definitions.
- **Each kind has its own form.** You never write a component as JSON.
  - **Model**: pick the adapter, then its model identifier (a separate field), and fill in the settings it
    declares. A new Model shows all its fields at once, greyed out until you choose an adapter. Choosing one fills
    the other fields with what it declares: input and output modalities, structured output, tool support, an
    output limit (tokens) and a time limit (ms), and a connection (only one this host authorizes; the local
    adapters need none). You may narrow them. If you ask for something the adapter does not support (a setting, a
    modality, a limit above its own), the form marks it at that field and refuses to freeze. Runs keep to the
    limits: an answer that is too long is rejected, and one that is too late is retried. A live Model's
    **timeoutSeconds** setting is how long one call may take (default 300). Its Agent's step waits for the answer
    and one re-ask, each within that time and 30 s more, before the step is retried. An Agent that binds Tools
    to a Model without tool support is marked at its Tools. **Test** sends one prompt (a Skill of the project) with
    the inputs you give. It shows, one row per capability, what the Model asks for, what the adapter declares and
    what the call actually showed (the model identity included), marks a mismatch, and records no run.
  - **Tool**: pick a registered operation and set its scope, typed ports, timeout and default arguments. **Preview**
    checks the arguments and shows what the chosen Policy decides. **Execute** runs a read on those arguments, or
    sends a write to the store's isolated sink only. A write the Policy does not grant is denied and dispatches
    nothing. For the source operations (**List source files**, **Read source file**, **Search source files**) you
    can also tick the Sources this Tool sees besides the project-wide ones.
  - **Source**: a folder that the source tools list, read and search. Give its **location**: `/path` or `~/path` on
    this server, or `machine:/path` on a machine you added in the Machines view (reached over ssh). **include** and
    **exclude** take one pattern per line (`*.md` within one folder, `**/*.md` in every folder, `docs/` for
    everything under `docs`); a new Source includes everything except `.git`. **Who sees it**: *project* (every
    source tool in the project) or *pinned* (only a Tool or an Agent that ticks it under its Sources). The folder is
    read each time a tool runs, not copied when you freeze, so keep its content stable while runs that read it
    matter. Tools name a file as `<Source name>/<path in the folder>`: they never leave the folder (no `..`, no
    symlink out of it), skip binary files and read text files up to 1 MiB. An existing workspace gets the source tools
    after **Settings → Update** (it shows *needs an update* until then).
  - **Policy**: pick the host grants it allows (the list comes from the host; tick **inherit the host ceiling** to
    allow whatever the host grants now) and a budget: how many times each Agent bound to the Policy may be
    activated in one run (a retry counts once). The activation past it stops the run **blocked** with
    `policy_budget_exhausted` before its provider is called; the run's own budget still applies, and the tighter of
    the two is the one shown as effective. Leave it empty to use only the run's budget. **Add rule** restricts tool calls: choose a Role (or any
    role), a Tool, its operations, the input values it may be called with (`wiki/*` matches every value starting
    with `wiki/`), an effect ceiling (≤ read or ≤ write), the result fields it returns and how many calls it may
    make. Anything you leave out inherits the host's limit; an empty choice permits nothing. Once a Policy has
    rules, a call that no rule permits is denied when it is made. **required** means an Agent bound to the Policy
    must be able to call that Tool. Beside each rule you see what it actually permits on this host and why it is
    denied or narrowed; a mistake (an unknown field, a limit out of range, a required rule its own limits forbid) is
    marked at its field. The permit / deny preview asks for a Tool, optionally as a Role with arguments, and calls
    no provider.
  - **Type**: one draft in three views: form (the type tree), table (its fields) and raw (the stored definition). Its
    sample value keeps `0` and `false`. Null, a missing required field and duplicate keys each get their own
    diagnostic.
  - **Role** and **Agent**: typed inputs, outputs and outcomes, plus the Model, Skill, Tools, Policy and Role they
    pin. An Agent without an outcome cannot be frozen. An Agent can only call the tools it pins, within its policy:
    any other call stops the run `failed` / `access_denied`, and every call is recorded. The Role pin is recorded in
    the revision and grants no tools at run time; a Policy rule can name the Role to restrict that Agent's calls.
    An Agent's **Sources** are pinned Sources that all its source tools see.
  - **Skill**: WAW's Skill package editor (the same as under Skills), working on this project's package drafts. It
    has the package tree, exact bytes, the diff against the revision you started from, diagnostics with their
    `SKILL.md` lines, check, export and safe import. **Adopt** copies the checked snapshot into the Skill's draft
    byte for byte; then you freeze it as usual. Any change after a check (a file, an asset, an executable flag) needs
    a new check before Adopt. If two tabs save the same package, one save wins. The other tab keeps its text and can
    **Reload** or **Save as separate draft**.

#### Navigate the Designer canvas and inspector

- **Workflows open in the Designer.** It is one workspace per workflow:
  - The **design bar** shows the workflow, revision and any unsaved changes, with New, Open,
    Undo, Redo, Save draft, Validate, Freeze, Run and Debug. It is the only bar: the canvas adds no draft banner,
    Publish button or second Undo / Redo here, and speaks of *frozen* revisions (Workflows keeps its own bar and
    says *published*). It fits on one row; in a narrow window it wraps by whole groups (the buttons stay together),
    and a long name or message is shortened (hover it for the full text). **More** opens beside its button with Fold all, Expand all,
    Group into Loop, Extract as Agent, Delete, replay and the graph legend. View and zoom are below the graph.
    Choose the **Main flow** view there to see only the main workflow of a large agent system, then open its
    Loops, child workflows and data one at a time (see **Views** under Workflows; **Full view** shows everything
    again).
  - The canvas (the same one as in Workflows) stays in the centre, with its inspector on the right. Its palette is
    searchable by node or definition. Stencils are grouped by purpose (Data, Actions, Control flow, Waits and
    Results). Project definitions are grouped by category once you file any of them (see **Categories** above).
    Each project definition shows its kind, revision (or
    *draft*) and what it can be used for (a node, bound by an Agent, granted to an Agent, a port and data type);
    click its name to open it (a workflow in the Designer, anything else in the side panel), and place a frozen Agent or
    another frozen workflow with **＋ place**.
  - Drag the bar between the palette and the canvas, or between the canvas and the inspector, to widen or
    narrow that side panel. Hover over the left bar and click **‹** to fold the palette; click the **Palette** strip
    to reopen it. On the right bar, **›** hides the side panel and **‹** folds the canvas. Click a panel tab or
    **Restore** to bring the hidden side back. Double-click a bar for its default width. A bar also takes keyboard focus (`Tab`):
    the arrow keys resize the panel by 16 px (with `Shift`, 64 px), and `Home` restores the default. The palette
    is 150–420 px wide and the inspector 240–960 px. Their upper limits shrink to 30% and 60% of the Designer's
    width respectively, with additional space reserved for the canvas. The widths are kept for
    your account and shared by every Designer. Below 900 px the panels stack above and below the canvas and the
    bars are hidden.
  - On a new blank workflow the **First workflow** guide lets you create an input, focus palette search or
    configure the existing End. **Dismiss** hides the guide; those actions remain available in the palette and inspector.
  - The inspector follows the selection. **Overview** returns to workflow properties; **Values** jumps to data
    history and **Bindings** to the selected Agent's pins. For a blank workflow, choose **Configure End** and
    select a result in the inspector. This fills in the existing End; connect its inputs and route a starting
    node to it. The draft can be saved before it is valid.
  - The graph is fitted into view when it opens without a stored viewport, and again when a placed node lands
    outside the view (never zoomed in above 100%).
  - Switch between **Designer** and **Library** in the Studio header. Each keeps its current editor, including
    unfinished changes. Return to Designer to resume at the same canvas position, selection and keyboard focus.
  - The **side panel** (the dock) on the right of the canvas holds one tab at a time: **Inspector** (the selected
    node, or the workflow's overview), **Diagnostics**, **Runs & history**, **Interact**, **Discussion**, the name of a
    definition opened from the left, and with a run selected the **Debugger**. **Validate** opens Diagnostics. Clicking
    a node on the canvas, or placing one, shows the Inspector again, except while Discussion, Interact or the Debugger is
    open (they work with the selection). Drag the bar between the canvas and the panel, or focus it and press the arrow
    keys, to resize it (Home restores the default width); the canvas always keeps its room. **Focus** gives the panel
    the whole designer, for example to read the Debugger. **Restore** brings back the canvas exactly as it was. **▸**
    hides the panel: its tabs stay on the right edge, and a tab opens it again. The workspace remembers your choice.
    Opening a component or editing a Skill in the side panel leaves the canvas as it is: the same zoom, scroll, node
    positions, selection, keyboard focus and draft.
  - Click a diagnostic to select the node it points at and show it in the Inspector. An incomplete draft can be saved and reopened, but it cannot
    be frozen or run until its diagnostics are gone.

#### Design a workflow with an agent

  - **✦ Discuss: describe what you want, and let an agent design it.** On a new project's empty workflow, **✦ Discuss** in
    the design bar is highlighted: it opens the **Discussion** tab of the side panel (in every Designer, a child opened with
    **Edit child** included). It is a discussion like every other one of the app: the same messages, composer, agent
    / model / reasoning picker, Cancel and Retry. You need no workflow, nodes or Studio terms: write what you want in
    your own words, for example *"I want to ask questions about our wiki. Show me where the answer came from. If the
    documents disagree, tell me. Have somebody double-check the facts and the wording before I see it."*
    - **Combine inputs.** For example, paste a sketch, add two JSON examples and an XML file, then ask
      *“Design a workflow that converts these examples into this XML format.”* You can also send just a picture,
      repeat a type, or interleave notes and files. Use **Add files…**, drop files, paste a screenshot, or type
      a text, Markdown, JSON, XML, YAML or CSV item with **Write input…**. Review the list, reorder items or
      remove them before sending.
      Unsent items stay in this tab's memory; reloading the page discards them.
      Choose a model that can read images. OpenCode in server mode accepts documents only. Retry resends the
      items. Later messages list earlier inputs by name and type, so attach them again if a new agent needs
      their contents. To supply data to a run,
      use **Interact** with a workflow that takes a `MixedMessage`.
    - **Choose who answers, per message.** Under the message box, pick the agent (only those this host can start now
      are offered), its model and its reasoning level, as in any discussion. With nothing picked, the discussion's
      last agent and model answer (a new discussion: your *Agent Studio* preference in **Agent Preferences**, of
      this project, else of the feature, else the app's default agent; a preference that clears the model or
      reasoning level gets the agent's own default, not the app's default model). Another choice applies to that message and is kept from then on. The agent
      button next to the model menu chooses this message's agent, model, reasoning level and extra instructions
      (*Agent Studio* preferences): its instructions apply to that answer only. Choose the agent and model in one of
      the two: picking one in either clears it in the other. Each answer shows the agent, model, reasoning and
      instructions it ran with. No setting is changed, and the discussion works whether or not the host runs live workflow calls. Each message goes to that
      agent with this workflow, the selected or marked steps, the conversation so far and the project's Agents (names,
      instructions, ports). What the agent may do on its own is shown by **ⓘ what … may do**: Codex runs in its
      read-only sandbox and Antigravity in plan mode, but OpenCode keeps its own configured permissions (its tools may
      read files, run commands or use the web if your OpenCode configuration allows it). Each discussion runs in an
      empty scratch folder. The discussion is kept in the workspace (a reload or a restart keeps it), and its agent
      sessions are not listed among your wiki's sessions. If its last agent is no longer available, the tab says so:
      choose another.
    - **Send** talks it through: the agent answers, says what is unclear or not possible, and asks a few plain
      questions. It remembers the conversation, so follow-ups like *"another agent is fine"* work — even when another
      agent or model answers the next message. A running answer can be cancelled; a failed one is retried with the
      agent, model, reasoning and instructions it was asked with (also in a new session), unless you pick another
      agent or model now: then that one answers, with the same instructions.
    - **Generate workflow** (on an empty workflow) or **Propose change** asks for a design: of what you typed, or, with
      the box empty, of the conversation so far. With a node selected, **about *node*** is ticked: the message is
      about that step, and the agent changes what is around it so everything still fits (untick it for the whole
      workflow). It can design or change any part: inputs and data, Agents (new ones, or the instructions and ports
      of an existing one), Branches, a Loop, approval and question Waits, calls of other workflows, the End.
    - **Move / Select** beside the view controls changes what dragging does. Choose **Move** to pan a zoomed-in
      graph by dragging anywhere, even over a node or port. Choose **Select** (the default) to inspect, reposition
      or connect nodes and draw selection rectangles. Right-click menus work in both modes.
    - **Several steps together.** Shift+click or Ctrl+click (⌘+click) nodes on the canvas to mark them (click a
      marked one again to unmark it). Or hold the left mouse button on an empty part of the canvas (also the space
      past the diagram, or the empty body of an open Loop, to take nodes inside it) and drag a rectangle: on release, the nodes wholly inside it are marked instead of the earlier marks (hold Shift or Ctrl
      while you drag to add them to the marks). A Loop taken whole is marked as one node, with its body. The design bar then shows **💬 Discuss *n* selected**. It opens the Discussion
      about the marked nodes and the selected node or data, listed under **about *n* selected**. **✕** unmarks them
      all. Every message is about all of them together until you untick it. With a selection, one click asks:
      **Explain** (what they do and how they work together), **Review design** (what is unclear, missing, redundant
      or fragile, with no change made) or **Refine** (a proposal that improves them and keeps the rest working).
      Anything you typed is added to the ask. A Refine proposal is reviewed and applied like any other: each
      Agent it changes gets its next revision. The marks are also what **Group into Loop** and **Extract as Agent**
      use.
    - **Review the proposal.** It lists the Agents it creates or changes (with their instructions), every change of
      the graph in words, the problems the validator still finds, what a caller of this workflow would see differently
      (and which workflows call it) and the other workflows that use a changed Agent (they keep the revision they
      pin). A design with errors cannot be applied: **Ask the agent to fix** sends the problems back. When a design
      cannot even be previewed (an Agent without ports, say), its problems are listed under the answer, with the
      same **Ask the agent to fix**. Older Agent revisions that a step pins are shown to the agent as
      `agent:<Name>@r<N>` and kept unless you ask for that step to change (a warning names a pin it moved).
    - **Apply to draft** freezes the new and changed Agents at once (a changed one gets its next revision; a frozen
      one is never edited) and puts the graph into your working copy as one change: **Undo** restores the graph only,
      the Agents it froze stay in the library. Your unsaved edits are not lost: if the workflow changed since the
      proposal, or an Agent the design names changed or appeared since (a newer revision, or a new Agent of that
      name), Apply is refused and **Regenerate** asks again on what is there now. If you edit the graph while Apply
      runs, or the graph could not be put in (a lost connection), your edit is kept and the proposal shows **Put into
      working copy** whenever the working copy is again what it was made on: it places the same graph and freezes
      nothing again.
      Each proposal remembers the agent and model that made it. When the host runs live workflow calls with that
      agent, its card offers **New Agents answer with** *agent · model (live)* or *the local test model* (a choice
      of that card only: another proposal, made by another agent, offers its own); otherwise the card says the new
      Agents use the local test model, and why. The tab follows **Live model calls** at once when it is switched in
      **Runs & history** (or when you come back to the window after it was switched elsewhere), without a reload;
      if it was switched off meanwhile, Apply with *live* is refused, nothing is frozen, and the card then offers
      the local test model. Nothing is saved, frozen or run for you: save, validate, freeze and run as usual.
      **Discard** closes a proposal.
    - **Limits.** Agents here have no tools: they cannot search a wiki, browse or open files. A design that needs
      documents asks for them as an input that you paste when you run it, and the agent says so. Its answers come
      from a model: read the proposal before you apply it. It can use this host's deterministic actions (with what
      each reads, writes and changes), and routes on the checkers' yes/no answers rather than asking another model.
    - **Several discussions.** **New discussion** starts another one (the others are kept); the picker at the top
      lists them by their first words, the agent and model they last ran with and their number of messages (made
      before this version, too: they continue with the agent and model they had). Each discussion keeps its own
      unsent text and agent / model / reasoning choice: nothing carries over to another discussion or to a new
      one, and an answer that finishes after you switched shows only in its own discussion. An existing workspace made before discussions existed shows *needs an update*
      (*migration required* under **Settings → Advanced**) until **Settings → Update** (or
      `python -m backend.app.studio --server auto init`); that adds the discussion's tables and changes nothing else.

#### Add and configure a reusable Agent

  - **＋ New Agent** (palette → **Agents**) creates a reusable Agent of this project and places it in one step.
    Click it, press **Enter** on it, or drag it onto the canvas or into a Loop (with a Loop selected it goes inside).
    The new Agent is frozen at r1 and listed under Definitions as `Agent` (then `Agent 2`, …). It has one Text output
    `result` written by the outcome `done`. It uses the project's **Local test model** (a deterministic local
    provider; made with the first Agent and shared by the rest) and a Skill of its own, **Agent skill**, generated
    from its ports. Each output answers `<Agent> <output>: <its text inputs>`, so a run shows which Agent wrote what.
    The node is selected and its inspector opens at **Configure**:
    - **Name**, **Instructions**, **Inputs** and **Outputs** (a name and a type each), **Outcomes** (which outputs
      each one returns), **Model** and **Skill**. *Generated from the ports* keeps the Skill in step with the ports;
      choose a Skill revision of the project to bind your own.
    - **Apply** freezes the Agent's next revision, regenerates its generated Skill and pins this workflow's nodes of
      the Agent to it. **Undo** restores the old pin; the revision stays in the project. **Reset** drops your edits.
      If someone froze the Agent since you opened it, Apply is refused: select the node again to reload it.
    - A workflow keeps working on the revision it pins. If another workflow Applies a newer revision, this one
      still shows, checks and runs its own (older) ports until you re-pin it. The palette offers only the newest.
    - Edits that give the Agent the content of an earlier revision freeze nothing new. For example, you change the
      instructions, Apply, then put them back and Apply again. The message says **Agent r1 already has this
      content**, and this workflow's nodes pin r1 (**Undo** restores the old pin). The Agent itself stays at its
      newest revision, so the inspector shows r1 read-only. **Pin r2 here** below it lets you edit the newest again.
      When nothing frozen changes at all (you rename an Agent that binds your own Skill, or choose the same live
      Model again), the pin stays and the inspector shows the Agent as it is now.
    - A field Apply can't use (an outcome without a list of outputs, a port without a known type, …) is refused at
      that field, and nothing is frozen.
    - Apply also fixes up the re-pinned nodes, in the same single Undo step, even inside Loops. Each node gets the
      new handler's role and Skill ids. A binding to an input that no longer exists is removed. A new output gets a
      new typed record. Routes of outcomes that are gone are dropped. A wire that still fits is kept. Anything still
      reading a removed output is named in the message (**to check: …**) so you can rewire it.
    - A node id derived from the Agent's name (`Agent`, `Agent_2`, …) follows a rename (**Agent → Reader**). An id
      you chose yourself is kept.
    - Unapplied edits are kept when you select another node or close the inspector (the message says so). Select
      the node again to find them, then **Apply** or **Reset**.
    - If the freeze succeeds but refreshing the workflow fails, the inspector says the revision is frozen but the
      workflow was not re-pinned. Click **Retry**, or pin the revision from the binding below.
    - Apply is refused while the Agent has an unsaved draft in Definitions, or while its generated Skill was changed
      by hand or has an unsaved draft. Apply never overwrites your own edits: freeze or discard the draft, or bind
      your changed Skill revision. A Model or Skill you made that merely shares a generated name is never reused.
    - **Model → ＋ Live model** makes the Agent call one of this host's agent CLIs for real. Pick a **Provider**
      (the agent CLIs this host enables), then a **Model** (suggested from that provider, or typed; empty means
      the provider's default). Apply makes the Model **Live <provider> <model>** once, and Agents that choose the
      same pair share it. The generated Skill then describes the ports and outcomes in plain words for the model.
      The host owner can switch **Live model calls** on or off in **Runs & history → Launch**, even before freezing.
      This takes effect immediately across projects, Studio discussions and native workflows. Restarting restores
      `[workflows] live_models` from `config.toml` (off by default). The provider must be enabled. Each run spends that
      account's credits. The host is checked again at Apply, at launch and at every call, so a run is refused if
      live models were turned off or the provider was disabled since. Each call may take the Model's
      **timeoutSeconds** (300 seconds unless the Model sets another). The Agent's step waits for the call and one
      re-ask, so a slow answer that arrives in time is kept; only a step that takes longer is retried.
    - The workflow gives a live Agent no tools: it answers from its inputs. That's not a sandbox, though. What the
      CLI itself may do in its session is the provider's own behaviour under its configuration on this host:
      - Codex runs in its read-only sandbox, and Antigravity in plan mode (the host asks for both);
      - OpenCode runs with whatever permissions your OpenCode configuration gives it.

      The inspector shows this for the chosen provider. An answer that isn't one JSON object with a text `outcome`
      and an object `data` is refused, and the model is asked again with the reason. The refused reply stays in
      the run's trace.
    - **Edits files in its Task Force workspace.** By default a live Agent's turns start read-only where the CLI
      supports it. Tick this for an Agent that must change code, for example the engineer of a review loop. In a
      Task Force attempt its turns then start in the attempt's workspace without that read-only request. Codex may
      write in the workspace and, in a Git worktree, commit to the repository. Leave it off for reviewers. Outside a
      Task Force the Agent still reads only. OpenCode keeps its own configured permissions either way.
    - **AGENTS.md files.** Tick **Choose the AGENTS.md files this Agent is given** to give the Agent instruction
      files of its own. In the Library, create an **AGENTS.md** component: write the Markdown, or **Import from
      host** (an absolute path on this server) or **Upload…** a file, then Freeze. Its **Scope** is *per Agent* (an
      Agent adds it) or *project-wide* (every Agent that ticks **Inherit the project-wide files first** gets it).
      Add files in the order you want and move them with ↑ ↓; the project-wide ones come first. **Turn off the agent
      CLI's own AGENTS.md discovery** (on by default) stops the CLI from also loading the AGENTS.md / CLAUDE.md
      files it finds by itself. **Preview effective instructions** shows the files the Agent gets, their size and
      the text added to its prompt, and warns where the CLI can't be stopped: Codex still reads
      `$CODEX_HOME/AGENTS.md`; Antigravity, OpenCode in server mode and agents on a machine keep loading their own.
      Apply (or Freeze) pins the exact revisions, the inherited ones too. If a project-wide file changes later, the
      Agent keeps the revision it pinned until you Apply it again, and the preview of the old revision says it is
      out of date and offers **Refresh the inherited pins**, even when nothing else was edited. An older, read-only
      revision still previews the files it pins. An Agent that doesn't tick the box is given no file and runs as before.
    - **Validate** shows "checking…" while the diagnostics are being computed, then their actual result, unless
      another message has replaced it meanwhile.
    - A node that pins an older revision shows it read-only: **Pin rN here** first, then edit.
    - **Undo** after ＋ New Agent removes the node. The Agent stays in Definitions, ready to be placed again or
      archived from the Library. If the request fails, nothing is created or placed and the error is shown.
    - Example (a small WIKI READER, from a blank project): ＋ New Agent, name it **Reader**, add the inputs
      `question` and `evidence` (Text), replace `result` with `answer` (Text) and tick it under `done`, **Apply**.
      ＋ New Agent again, name it **Checker**, inputs `question` and `answer`, output `verdict` (Text) under `done`,
      **Apply**. Add the run inputs `question` and `evidence`, bind them on Reader, bind Checker's `answer` to
      Reader's output, pick the **Text End** for End and bind its `text` to Checker's `verdict`, and route Reader
      `done` → Checker, Checker `done` → End. Validate, Freeze, Run. To get a real answer, choose
      **＋ Live model** for both Agents (for example `opencode` and its model) and write their real instructions
      before Apply. Then ask the question with the wiki excerpt as `evidence`.
  - Select a placed Agent to see the exact Skill, Model, Role, Policy and Tools it pins and its ports. **Open bound
    component** opens its form in the side panel. **Pin rN here** moves this node to the Agent's newest revision. On a
    frozen revision, **Open bound Skill** opens in the side panel the exact Skill revision this Agent pins, with its files,
    even if the Skill has a newer revision. If you have an open draft of the Skill that starts from another revision,
    the files shown are the pinned revision's and **Freeze** is off there; open the Skill from the definitions to
    work on your draft.

#### Save layouts and recover workflow drafts

  - Moving nodes, folding and zooming change only the layout. On a frozen revision they are kept in this browser
    only, are not shared and make no new revision. In a draft, the layout is saved with it a moment after each
    change. Changes made while a save is still on its way, **Save draft** right after one, and leaving the
    workflow during a save are saved one after another, each from the draft's newest generation. A change Save
    draft already carried is not sent again.
  - Your layout never replaces a draft that was changed elsewhere, for example by another tab, an agent or the
    API. If only the generation moved on and the graph and layout are what you last saw, your change is saved on
    top. If the graph or the layout differs, you see **The layout was not saved — the stored draft was changed
    elsewhere**, the stored draft stays as it is, and the Designer stops saving the layout until you click
    **Reload the stored draft**. A workflow opened without a draft works the same way: if a draft was saved
    elsewhere after you opened it, your layout is not written into that draft. **Save draft** and **Freeze** follow
    the same rule. If the graph of the stored draft was changed elsewhere, nothing is saved or frozen, and the
    Designer says the draft changed elsewhere.
  - Reopening a workflow (from the Library, the catalog or another project) while its layout is still being saved
    shows it once those saves are done, with your newest layout.
  - If Freeze stored your draft but the freeze itself failed, the Designer keeps editing that stored draft: your
    next changes save normally and you can click **Freeze** again. Nodes you move, resize or zoom while a Freeze is
    on its way are not written into the draft it removes. They stay on the canvas of the frozen revision and are
    kept as its layout in this browser.
  - When you come back to a workflow, its selection, viewport and keyboard focus are as you left them.

#### Connect control nodes and inspect data

  - **Control nodes.** Place a Decision, Branch, Merge or Loop from the palette (there is no Round stencil). Adding
    the first merged port to a Merge removes its plain `completion` output, since every branch must now give the
    merged value; removing the last merged port brings `completion` back. A Loop holds the rest of the graph: put
    Decisions, Branches and Merges inside its body, followed by the End.
  - **Data inspector.** Select a data node:
    - Choose **HTML**, **Markdown** (.md), **XML** or **JSON** under **Type**. For a run input, click **+ set**
      to start a value, or paste the source directly in the Runs & history tab. For a literal, edit the source and click
      **Apply to the draft**. Markup stays visible as text. JSON and XML show syntax hints when you leave the
      editor. The document keeps its source text and media type; use a record or map for individually typed fields.
      In the Type editor, choose **document** to select a format, including plain text or a custom media type.
    - For the **output** of a **Text End**, select the data node and choose **Output format**. This also switches
      the End step in the draft. Freeze the new revision before running it. Markdown keeps the original text,
      HTML and XML wrap escaped text in `<pre>` and `<text>` respectively, and JSON stores it in a `text` field.
      Discussions still show the original answer. Choose **Text** to switch back.
    - A run input lists its frozen **value versions**. Edit one in the typed form (add a row, a map entry, change a
      document) or **Attach** a file (it is shown by its reference, never by its bytes), then **Freeze value**: a new
      version based on the one shown. No type or workflow revision changes.
    - A fixed value (a literal) such as a selection can be edited the same way, **Previewed** on chosen input
      versions (nothing runs) and **Applied** to the draft.
    - A typed data node shows the **impact** of the type's newer revisions on every workflow and Agent that pins it.
      **Adopt** re-pins this workflow only, as a new revision. A change that does not fit (another unit, a removed
      or newly required field) is refused at the port that reads it; click it to select that node.
    - A large collection is one data node: its rows are listed with a filter. **Pin** keeps a row in view (layout
      only). **Expose** wires one row to an input of another node through one small projection step, as a new
      revision; it never adds a port per row.
  - **Library → Catalog** lists the project's Skills with their revisions, status and callers (the Agents that pin
    them). **Open caller** opens the caller in Components. **Archive** hides a revision from the default list (tick
    **Archived** to see it); runs and Agents that pin it keep working. A caller hidden from you is not shown or
    counted.
  - **Run pins.** Expand the pins of a selected run, then **Technical details** for a component to inspect its
    exact revision and digest. If a pinned
    component's bytes are gone, the pin says **missing pin**: nothing newer is used instead, and launching that
    revision is refused until the same bytes are back.

#### Inspect run history and debug a workflow

- **Running from the Designer.** Open **Runs & history** and choose a run from **Run history**. Jump to
  **Current run** or **Event log**, or choose **Run again…** to open the launch dialog with that run's revision and
  exact inputs. Selecting a run swaps the design bar for the **run bar**: pinned revision,
  state, check verdict, Into, Over, Out, Continue, Stop and Follow live. The run is replayed on the same canvas
  without the edit tools (Undo, Redo, Group into Loop, Extract, Delete), and a left column lists its invocations. Into, Over and Out are enabled only when the server offers those step modes
  and the held step allows them (Out is off at the top-level workflow). **Back to design** restores the draft selection.
  - With **Follow live** ticked, the canvas keeps up with the run without a reload. When the run stops at a
    breakpoint, Studio selects the held node once, scrolls it into view at the current zoom and identifies the rule and phase. You can select a different
    node, then choose **Inspect inputs** to return. The **▶ held before** pointer and inspector identify the
    node's control predecessor (for the first node, the workflow entry), and it shows the input values that are
    already committed but not read yet. After **Continue**, the nodes that ran, the values they committed, the
    inspector's outputs, the replay list and the launch line in Runs & history show the run's new state. Untick it to
    keep the canvas as it is. Once the run has ended, every run control in the run bar is off.
  - The run inspector names each value's producer (a node's port, a run input or a literal). It lists as missing
    only the inputs that have no value yet, and mentions the iteration only for a run with a Loop.
- **Debugger tab.** With a run selected, the side panel's **Debugger** tab shows the data, computation, control and check
  panes of one moment of the run. Click an event, a check or a value to pin that moment (a value also becomes the
  focus); **Prev** / **Next** move between moments. While the run goes on, a pinned view does not change: only
  *N newer events* appears. The pin survives side panel tab changes. **Live** follows the run again. **Producer** shows where the focused value came from.

#### Check tool access and private Skills

- **Agent tools.** Besides its pins and policy, an Agent stays within what the host currently grants. Tools an
  Agent cannot work without go in its required tools; if they are not granted, validation says `missing_grant`.
  - An Agent names the secrets it may use by reference (`"secrets": ["NAME"]`), never by value. The host keeps
    each value in the file `NAME` of the folder `<store>.sqlite3.secrets` beside the store, and gives it only to the tool call
    that names it. A value never shows in a body, a preview, a run record or an export.
  - An Agent node (or a call of a child workflow) can narrow the Agent's tools at that place:
    `"limits": {"tools": [...], "maxToolCalls": n}`. A refused call is recorded and never runs. A limit cannot add
    a tool the Agent does not have.
- **Private Skills.** Text listed under `private:` in a Skill's front matter, and its `private/` files, belong to the
  first Agent that uses the Skill. Another Agent using it, or a copy of it, is refused. That text never reaches
  another Agent and is hidden in run views unless you hold the **review** right. Values of a reviewer-only type are
  shown as `restricted` in the same way. A value you type into the graph itself (a literal) is part of the
  workflow's source and is not hidden: everyone who can read that revision sees it. Pass restricted data in as a
  run input or let a step produce it.
- **Hiding.** An owner can hide a component from another person: it disappears from their lists, exports and runs.
- **Changing a binding.** A binding preview also lists the tools the site will have before and after the change,
  and what blocks it. Saving the change as a draft needs the edit right; activating it needs the admin right. If a
  grant is revoked after the preview, the preview is out of date: preview again. A Policy is applied to a workflow
  in two steps: first to the Agent (a new Agent revision), then to the workflow site that uses it.
- **Optional inputs and null.** A run input marked `"required": false` may be left out; it is then absent, which is
  not the same as `null`. `null` is a value only for a type marked `"nullable": true`. The End
  `core.project@1` returns any values unchanged, with their own types and units.

#### Compose workflows from reusable parts

- **Composition** (the **Compose** section of the Designer's inspector, see
  [AGENT_STUDIO.md](AGENT_STUDIO.md#composition)):
  - **Convert an Agent to a child workflow.** Select an Agent node and press **Convert**
    (optionally name the child). The node becomes a call of a new workflow that starts with the same Agent (same
    revision, model, Skill, tools, policy and secret references) and ends by passing its outputs through. An optional
    input stays optional, and a tool limit stays at your call. Your unsaved edits are saved with it; the node keeps
    its id, wires, position and selection, and the zoom stays. The child opens at once in a child tab (as with **Edit
    child**), with its first Agent selected, so you can add nodes to it; your workflow stays in its tab. If you went to another
    tab before the conversion finished, the child's tab opens beside it and you stay where you are. **Undo** puts the Agent node back exactly as it was (save to
    keep that), **Redo** the call again. A conversion that fails changes nothing. An Agent with several outcomes is
    not converted: nothing is mapped to success for you.
  - **Inspect a child workflow.** Select a call node (⧉) and choose **Open child** (in the inspector, or press
    Enter or double-click on the selected call) to open the revision the call pins, read-only, in a tab of its own
    (marked 🔒 and *name* r*N*). Later revisions of the child leave this tab unchanged until you switch the call.
    **open** on a level of the call hierarchy opens one such tab per level and shows the deepest one.
  - **Edit a child workflow.** **Edit child** opens that child workflow itself (its draft or newest revision, with
    its own graph and layout) in a tab of its own; it is a full Designer, so you edit, move nodes, save, validate
    and freeze there. This also works when the caller is frozen, and inside a child (children open nested tabs).
  - **Child tabs.** As in a file editor, the tab strip at the top of the canvas (between the palette and the side
    panel, under the Designer's bar) shows the workflow you opened first and every child tab, in the order you
    opened them; ● marks unsaved changes. Switching tabs changes the canvas and what the bar, the palette and the
    side panel show for that workflow, but nothing around the canvas moves: the palette and the side panel keep
    their widths, and the side panel stays shown or hidden, on the same panel tab, for every tab. A tab that is
    still loading, or could not be loaded, keeps the same frame, so you can switch away from it or close it. While
    the side panel takes the whole Designer (**⤢ Focus**), the canvas and its tab strip are hidden until you choose
    **⤡ Restore**. Each tab keeps its own zoom, selection, unsaved edits and undo history while you switch between
    tabs. Opening a child that is already open (the same
    workflow with Edit child, or the same pinned revision with Open child) shows its tab again instead of a second
    copy. **Open…** of a workflow that is open in a tab, or **Open workflow** in the project Library's catalog,
    shows that tab. Opening any other workflow replaces the Designer and closes its tabs: when the first tab or a
    child tab has unsaved changes you are asked first, and **Cancel** keeps everything as it was. **×** (or a middle
    click) closes a tab and the tabs opened from it; when one of them has unsaved changes you are asked first (the
    stored draft and revisions stay). The first tab cannot be closed. In the tab strip, the arrow keys, Home and End
    move between tabs and keep the focus on the strip; the strip scrolls to the shown tab when it does not fit. Open
    tabs are not kept across a page reload. A scroll of the canvas is kept even when you switch tabs right after it.
    Choosing another revision in a tab with unsaved changes asks first; **Cancel** keeps the edits and their undo
    history. When you return to a tab while a call-hierarchy **open** is still loading, the levels below are not
    opened over it. A run opened from a link or from Task Forces shows in the tab that edits its workflow; a run of
    another workflow or project asks first when a tab has unsaved changes. Choosing another project or workspace
    (in the picker or in Settings), **New project** and opening a project made by the Project Agent ask first too, and
    **Cancel** keeps every tab. When a workflow leaves the project's catalog, its tabs close, but the child tabs
    opened from it that are still in the catalog stay open with their unsaved edits, *detached*: their bar names the
    caller that left and pins nothing, and Back puts the focus on no call. Open such a tab from a call again (Edit
    child) to attach it to that call.
  - **Callers and pins.** The bar under the tab strip of a child tab shows the callers (each name shows its tab, with the focus on
    the call), the call and its pinned revision, and **← Back to *caller*** shows the caller's tab exactly as you
    left it, with the focus on the call. When that call no longer calls the child (you rebound or removed it in the
    caller), the bar says ***call* no longer calls *child*** and offers no pin. Each child keeps its own layout, so moving nodes in one child does not
    move them in a sibling or in the caller. Freezing the child does not change the caller: the call keeps its
    revision and the inspector says **r*N* is newer**. **Pin r*N* here** (or **Pin r*N* at *call*** in the bar)
    switches the call to it in the caller's draft, with its ports, data and routes reconciled. **Undo** reverts
    the switch; freeze the caller to keep it. A run shows the revisions it ran and cannot be edited.
  - **Extract** nodes as a child workflow: mark them with Shift+click, then **Extract** in the inspector (save the
    draft first if the inspector asks). A selection that cuts a Fork / Join or Branch / Merge is refused, and the
    missing nodes are named; **Extract** stays disabled and the draft, the layout and the frozen revision are left
    as they were.
  - **Adopt another revision at one place.** Select a call (or Agent) node of a frozen revision with no unsaved
    edits. Pick a revision from the library (each is marked compatible or not for that place), preview what changes (what is kept, which other places keep their revision, the authority before
    and after), then **Adopt**: a new revision of the caller changes only that place. Runs already going keep what
    they started with. A result that needs repair (for example a return with no route) can be kept as a draft; it
    cannot be frozen until it is repaired. If someone changed the caller since your preview, preview again.
  - **Roll back** a place to what it was bound to before, as a new caller revision that keeps your other edits.
  - A workflow cannot call itself, directly or through others (also through another revision of itself), and calls
    nest at most 8 deep. This is checked when you insert, validate, freeze, import and launch.
  - **Export / import** a project as one document (**Export / import project** under the component list). An import
    creates a new project and opens it; if any part is invalid, nothing is imported and every problem names its
    place in the document and a repair.
- **Interaction mode** appears beside the **Interact** composer. Only Run Time is available. Design Time is shown but disabled.

#### Choose run inputs and a machine

- **Launch dialog.** **Run** and **Debug** on the design bar, **Run…** and **Debug…** in **Runs & history → Launch**,
  **F5** (debug) and **Ctrl+F5** (normal run) all open one dialog before anything starts. F5 works in the Designer
  that has the focus while it shows the design (not a selected run); with the focus in another part of the page,
  F5 is left to the browser. The dialog asks for:
  - **Mode**: **Run (normal)** or **Debug** (breakpoints and assertions).
  - **Revision**: the frozen revision to run, the newest by default.
  - **Start from**: **Last used settings**, an **Empty form**, or a run of the history.
    - **Last used settings** is what this workflow was last launched with, kept across reloads: the input versions
      that launch ran with (a value you typed is stored as a version first), its rules and its budget, on the
      newest revision. An input the last launch left out stays out. The browser keeps only these references, never
      a typed value, and the machine pick is not kept.
    - **Empty form** clears the inputs, the rules and the budget.
    - A run of the history (also **Run again…**) fills in that run's revision and its exact input versions. While
      its inputs are read, the form is locked and nothing can be launched. If they cannot be read, the dialog says
      so with **Retry** and **Use an empty form**. Choosing another start meanwhile wins.
    - A version whose type does not match the chosen revision's input is dropped, and so is a typed value of an input
      that is gone or changed type.
    - A version keeps the revision of its project type it was saved under. If the workflow reads the same type name
      at another revision, the launch checks the version against the workflow's revision first: a different unit
      anywhere in the value (for example ms where the workflow reads µs) is refused with `incompatible_unit`, naming
      the input, the field and both units, because units never convert. A value that does not fit the workflow's
      revision (a field it does not know) is refused too. Nothing is started; save the value again under the
      workflow's revision, or adopt the new type revision in the workflow. Compatible changes, such as an optional
      field the value doesn't use, still launch.
  - **Inputs**: one field per run input of the chosen revision, with its type and the nodes that read it. The field
    fits the type. A `MixedMessage` lets you combine a prompt, images and documents as in **Interact**.
    A prompt, question, task or notes input is a multi-line text box. An input named like a folder,
    directory, path or repository has a path box with **Browse…**, which browses the machine the run goes to. A list
    of folders has one row per folder, with **+ Add folder**, **Browse and add…**, ↑ and ✕. Numbers, true/false and
    choices have their own controls, a document its source editor, and a structured value the typed value editor.
    If the input already has value versions, pick one (**v1**, **v2** …) instead of **a new value…**. Choosing
    **a new value…** after a version starts from that version's value, not from what you typed before choosing it.
    To reuse a message with its pictures unchanged, keep the saved version selected. When you copy it into
    **a new value…**, the dialog copies the text and documents and lists the pictures to attach again.
    A version's value is shown, and copied, only when it has the input's type and that type is read and public in
    every part. Otherwise, the dialog shows 🔒 and the new value starts empty: for a version of another type, for a
    type with restricted fields, or while the types are still being read. Such a version can still be chosen. A list that is not given is left out (an optional one) or marked (a required one);
    **Use an empty list** gives an empty list, which is a value and is sent; **Leave out** clears an optional list.
    A folder of only spaces counts as no folder, and folders are sent without surrounding spaces; other list items
    are sent as typed.
  - **Where it runs**: the workflow's machine assignment, which the dialog shows but never changes (**Change the
    assignment…** opens it in **Runs & history**). **runs on** picks another machine or this server for this launch
    only. If the assignment cannot be read, the dialog says so with **Retry**: it doesn't assume this server, and
    nothing launches and **Browse…** stays off until the read succeeds or you pick a target under **runs on** (**this
    server** included). A server without machine assignments runs everything on itself, as before.
    **Call live models** is the host-wide **Live model calls** setting. **Budget** limits the activations: a
    whole number from 1 to 512, or empty for the default.
  - In debug mode, **Breakpoints and assertions**: pick breakpoint or assertion, the node (the one selected on the
    canvas is suggested), an optional Round (a whole number from 1) and, for an assertion, its expression, then
    **Add rule**. A rule at a node the chosen revision does not have is marked and must be removed before launching.

  **Run** (or **Start debugging**) checks every input first: a required input left empty, a number that is not
  whole, a structured value missing a required field or otherwise not of its type, a budget out of range or a rule
  at a missing node is marked, the first one gets the focus and nothing is stored. A path that is not absolute only
  gets a hint. Nothing launches while the machine assignment is being read (Browse… waits for it too), while
  **Call live models** is being saved, while the folder picker is open (it keeps the focus; Escape closes only the
  picker) or while a launch is under way (the form is locked). **Ctrl+Enter** launches from anywhere in the dialog, and
  **Enter** does too from a one-line field (in a list row, Enter adds a row). **Escape**, **Cancel** or **×**
  closes it and returns the focus to the button you came from. If the server refuses the launch, the dialog stays
  open with the reason. Once the run starts, the dialog closes and the Designer shows the run in
  **Runs & history**.
- **Running on a machine.** In the Designer, the run bar's **Machine** button shows where runs run (**Machine…**:
  this server) and opens **Runs & history → Machine**. Choose one of your Machines (add it in the
  Machines view first), optionally an env script to source before every command (for example the machine's
  oneAPI and Python setup), a work folder (each run gets its own folder inside it) and a command limit, then
  **Assign**. If the env script is missing or fails, nothing else runs and the run stops blocked
  (`machine_env_failed`). Later runs of that workflow run their
  machine steps and live agent turns on that machine over SSH; **Run here** removes the assignment. At launch,
  **runs on** picks another machine or this server for one run. If the machine cannot be reached, the run stops
  blocked (`machine_unavailable`); nothing runs on this server instead. The run shows **on *machine*** and
  **On machine**: every command and agent turn it ran there, with its exit status and output. An answer you send
  is recorded at once and the run goes on in the background (`running`), so a long machine step (a baseline or
  profile run of minutes) does not hold the page; the command it runs shows under **On machine** while it runs. See
  [AGENT_STUDIO.md](AGENT_STUDIO.md#machines).

#### Follow a run and check results and usage

- **Following a run.** The run shows its status, events, values and usage. A held run offers **step**,
  **continue** and **stop**. A Wait offers **Approve** / **Refuse** or an answer field; when the Wait expects a
  structured record (for example a KernelBench handoff), the field takes the record as JSON. A reply the Wait does not
  accept (one that cites the wrong digest or kernel) is reported as not accepted and the Wait stays open. A run that
  is stopped, fails or is blocked while it waits closes its Waits: they no longer offer a reply. **Rounds** lists the Loop
  Rounds; pick one to fork the run from that Round with changed values (preview first). A fork can start before or
  after a Round, change a Loop value, a run input from that Round on (for example the goal) or a simulated reading
  that only the new run sees. Selecting a step inside a nested workflow offers the start of its outer Round instead.
  The new run inherits the earlier Rounds without running them again; its lineage shows what it inherited and what
  it did itself, and its diff shows Round by Round what changed against the run it came from. Without the review
  right, restricted values (and values computed from them) appear as placeholders in the diff, the lineage and the
  export, and a change you may not see is not shown as a change. A fork can also move one
  call site to another compatible revision of its Agent; every other call keeps its pin. A position that is not safe
  to fork from (a pending approval, an open parallel step, an unfinished write) is shown disabled with the reasons,
  beside the Round start you may pick instead. A run whose Loop sits in a workflow it calls (for example after an
  intake question) is forked by picking a Round of that workflow; the intake is not asked again, but approvals in the
  new Rounds are. The fork lists the model, provider and tool versions it depends on (unknown when not declared) and
  runs every call again.
- **Checks.** A debug assertion is required or a warning. It passes, fails or is unknown when its evidence is
  missing or you may not read it (never a pass; the two are shown apart); a check whose step never ran is skipped. A
  warning never holds the run or changes its route. Each verdict names the exact values it read. A unit that does not
  fit the value's type is refused before the run starts. A finished run keeps its failed checks in the summary.
- **Waits expire.** An Approval or Clarification not answered within a day takes its *timeout* route on its own;
  an answer sent later is refused. **continue** on a held run never approves anything.
- **Usage** shows, for each kind of token, the sum of what was reported, how many calls reported it out of how many
  could, and the total only when every call reported. A call that reported nothing stays *unknown* (never 0) and is
  listed; a provider that hides its requests shows everything as unknown. An *estimate* (counted from the visible
  inputs and answers) is shown apart, with what it leaves out.
- **Limits.** A launch that asks for a hard token limit is refused before anything runs, because no local provider
  can enforce one; the refusal offers the bounds that are enforced instead: the activation budget and the retry
  limit per step. No time limit is offered.
- **Evidence review answers.** When the sources a draft cites change before the answer is sealed, those claims and
  every claim that depends on them are reopened and researched again; a partial answer lists the open questions and
  which of them the final review judged not covered.
- **Copy a workflow.** A workflow revision can be exported with the exact components it uses and imported into a
  project of the same workspace as a draft, previewed first (an API call for now: see
  [AGENT_STUDIO.md](AGENT_STUDIO.md#export-and-import)). A copy with a missing, changed, foreign or unreadable
  component, a taken name or a call back into itself is refused whole.
- **Performance pack.** With the `perf` pack installed you can draw a profile / validate / review / merge optimizer
  from an empty project. Its measurements, profiles and pull-request states come from the project's observations
  (added by the operator); a merge is promoted only after the merged head was reviewed and verified, once per merge.
  The reviewer approves at **Review**; **Observe** waits for the provider's pull-request notification and shows no
  Approve button: a reply there is refused. The operator (or a test harness) delivers the notification, together
  with the merged state it reports, through the project's delivery inbox
  (`POST /api/v1/studio/stores/{store}/projects/{project}/deliveries`, an admin action; see
  [AGENT_STUDIO.md](AGENT_STUDIO.md#running-and-debugging)). Each delivery id counts once; sending it again returns
  the first answer.
- **Debugging.** The Studio API also has these debugger features (the panes for them are not in the Studio
  window yet; [AGENT_STUDIO.md](AGENT_STUDIO.md#running-and-debugging) lists the routes):
  - **Step Into / Over / Out** from a held gate, and a **hold** of the whole run.
  - **Pin** a moment of the run: a pinned view never changes, it only shows that newer activity exists. Step back
    or forward one commit, or return to the live view.
  - **Watch** values and **find the producer** of a value.
  - **Open a draft** from the run's revision.
  - **Compare** two runs, invocations or Rounds by stable id: changed values, units and types, added or skipped
    work, changed mappings and the verdicts of each check.
  - Rules can be conditional (`"expr": "remaining == 7"`), limited to one call path (`"call": "Loop[2]/A"`), or set
    to hold every retry attempt (`"perAttempt": true`).

#### Send messages and performance requests

- **Messages instead of JSON.** A workflow whose input is a `UserMessage` or `MixedMessage` can be started with a message
  (`POST /api/v1/studio/stores/{store}/messages`, target `runtime`). Your text is kept exactly as written, sending
  the same request again (after a lost response) returns the same run, and Design Time messages are refused without
  changing anything. If the workflow interprets the message and something is missing or ambiguous, it asks a
  question; answer it once (`…/runs/{run}/waits/{wait}/answers`) and the same run continues. A question left
  unanswered past its deadline ends the run `partial` with the open fields listed; so does running out of replies.
  Text in a message or an answer is only data: it never approves anything or grants access. In a workflow's
  Designer, open **Interact** in the side panel. Check the workflow name and frozen revision (the newest is
  preselected; an older one you pick stays picked). Draft edits are excluded. You can write before freezing, but
  starting a run requires a frozen revision. For a list of items with or without a written prompt, install
  the `intake` pack and use `MixedMessage` for the workflow input and the Agent port that reads it. If you
  installed `intake` before mixed inputs were added, install it again to add the new type. If a project
  already defines a type with one of the new names, installation stops with `type_name_conflict` and
  identifies the project and type. Install the pack in a separate store in that case. Existing
  `UserMessage` workflows keep their original text and reference fields. For an intake loop, choose
  **Open (mixed message)** and connect its `MixedMessageHistory` output to the Agent that interprets the request.
  The Agent can read pictures, but fields that require an exact quote need evidence in the prompt, a text
  document or a clarification answer.
  For example, add two screenshots and a note between them explaining what changed. **Interact** and Designer
  **Discussion** each accept up to 32 items per message (16 MiB total): PNG, JPEG or WebP images up to 5 MiB
  each, and UTF-8 documents up to 128 KiB each. These include plain text, Markdown, CSV, JSON, XML, YAML,
  TOML and source files such as Python, TypeScript and SQL. SVG files are read as XML text. For a PDF or
  Office file, copy the relevant text or take a screenshot first.
  Enter adds a line; **Start run** or Ctrl/⌘+Enter starts a new run.
  **Answer** continues the existing run. The run's transcript, its
  questions (each with its own **Answer** box) and its result appear there; **operation …** on the result opens the
  run on its last step. A run that fails or is blocked shows that as its result too, with the error, and opens on the
  step that failed. A run that was cancelled or ran out of budget between steps shows **open run** instead, which
  opens it where it stopped. Once a run has ended, its questions close and their **Answer** boxes go away.
  Approvals the run waits for are listed separately and are given in the run view, never from
  Interact. Switching side panel tabs or hiding the panel keeps the conversation, unsent message and unfinished answers.
  Unsent message text stays with its workflow while you look at other projects. If your access is removed,
  the tab clears what it showed. **Design Time** is shown but not available yet.
- **Performance requests.** With the `intake`, `perf` and `perftask` packs a performance optimizer can start from a
  sentence ("Optimize the kernel in the local test profile."). The workflow asks for what is missing (the metric,
  bound and goal with its unit) before any profiling. A run may be pinned to one of the workflow's authorized
  profiles (the optional `profile` input); a pin outside them fails the run with `access_denied`. A request for a
  device no authorized profile covers ends `partial` with `profile_unavailable`; no other device is used instead.
- **People.** The signed-in user is the workspace's owner. To act as the workspace's reviewer, paste its token
  (from the store's `.principals.json` beside its database file) into **Settings → Principal token** and choose **Apply token**.

Capability packs and a project's source documents are installed by the operator with
`python -m backend.app.studio` (see [AGENT_STUDIO.md](AGENT_STUDIO.md#capability-packs-and-source-collections)).

- **KernelBench B580 project.** `scripts/kbench_studio.py` builds a ready project that optimizes one kbtorch case on
  the Intel Arc B580 in the order of the kbtorch prompt (design sealed, final build and asm, a blind prediction from
  that asm, then timing): Design and Predict Agents (or, with `--handoffs`, handoffs) and the workflow **KernelBench
  B580 optimize**. Launch it with a `case` input; each step that needs the B580 (projection, baseline, build, timing
  with the full correctness check, re-diagnosis, the final verification of the delivered tree) waits for you, or an
  agent you run on the B580 host, to paste the evidence as JSON. With a case's `continueGaps`, a model or prediction
  gap asks you whether to continue, with a hypothesis and its evidence. `--replay RUN_DIR` runs it once on the files
  of a finished kbtorch run directory. The report says `live: false` and **NOT LIVE** whenever any evidence is a
  fixture, an archive replay or a dry run. With `--machine NAME` (and `--env-script`), the project is assigned to
  that machine instead and those steps run kbtorch there over SSH, labelled `b580-run`; `--launch --repo … --case …`
  starts one run and follows it (the workloads and the target come from `kbtorch.profile list` on the machine unless
  `--workloads` / `--workload` name them). Each run works on its own copy of the case in its run folder there, so
  the checkout's candidate slot is never changed; the delivered kernel is in the run folder's `best/`. A version
  whose predicted counters could not be measured never counts as the goal. A store made by an older build keeps
  working: rebuilding takes its reworded steps as installed, and a step whose interface changed is reported as a
  conflict (start a new store for a project of this build). See
  [AGENT_STUDIO.md](AGENT_STUDIO.md#kernelbench-b580-optimization).

### Task Forces

> **Example: Rehearse a handoff.** In a practice project, open **Task Forces → Designer → Add example team**. Launch a local mission with the objective “Review the checkout release checklist.” Follow the three engineering reports into QA. The local example demonstrates routing with sample responses.

![The example engineering team with manager, engineers and QA in the organization chart](guide/images/forces.png)

Open **Agent Studio → Projects**, select a project and choose **Task Forces**. On an existing Studio workspace,
use **Settings → Update** if Studio asks to update the workspace. Task Forces is available to the local owner.
An existing workspace needs **Settings → Update** once after an upgrade that adds Studio changes; it can take
several at once, and a new workspace gets them all.

**A run held after an interrupted model call.** If the server stopped while a worker was calling a model
and Studio cannot tell whether that worker is still running, for example because it started under an
older version, the run is held instead of calling the model again. Check that the old worker or container
has stopped. Then **Cancel the mission on its board** (or **Cancel** a standalone run), inspect its outputs
and start fresh if needed. Its usage stays unknown, and clearing a token limit does not release the hold.

**Try it locally.** In the Task Forces **Designer**, choose **Add example team**. The local example adds
roles, frozen workflows, templates and a team with a manager, three engineers and QA. Give the team an objective
and launch a mission. Engineer 1 works in a review loop (**Engineer with review loop**): a reviewer checks each
round and lists its actionable comments. The engineer then addresses them, for at most three rounds, until the
reviewer approves. Engineer 2 works alone, and Engineer 3 uses the same role with one review step. QA receives
all three reports after acceptance. If the review rounds run out, the attempt fails and its error ends with the
last report and the open comments. A retry, a rework stage or the manager then sees what is still open. The example uses deterministic responses
so you can follow the handoffs without a model account. To perform real work, use the live option with a
configured provider and model, or select your own frozen workflows. Live models require **Live model calls**
under **Runs & history → Launch**. Your provider's normal settings and usage charges apply.

**Choose how the team works.** The organization chart shows staffing and reporting relationships. The team
workflow defines which assignments must finish before others can start. Each assignment still runs the
selected employee's own frozen workflow.

**The parts of a team.** In **Task forces**, select a team. Its form has three tabs, and a red dot on a tab marks
problems to fix there before saving. **Save** saves all three. Selecting another team keeps the same tab open. A
new or duplicated team opens on **Name & limits**.

- **Name & limits:** the name, the manager's template, **Run at once**, **Steps per run**, the task and attempt
  limits, and whether you accept each submission yourself.
- **Organisation:** the chart of pools under the manager, each pool's slots, templates and Git targets, and
  **Copy a saved team**.
- **Team workflow:** how missions are organised, and the stage designer when the team follows stages.

Choose a planning mode at the top of **Team workflow**:

| Mode | What happens at launch | When to use it |
|---|---|---|
| Manager-driven | The manager plans from the objective, or you provide the initial tasks. You can add tasks later. | Exploratory work. Existing teams keep this behavior. |
| Workflow-driven | Studio creates one task per saved stage. Give the team an objective in **Launch**. | Repeatable processes with fixed assignments. |
| Hybrid | The manager or a manual plan assigns one or more tasks to each required stage. | A fixed review process where the number of engineering tasks varies. |

**Build a team workflow.** Select the example team, open **Team workflow** and choose Workflow or Hybrid. The
designer works like the project Designer: the pools, the stage graph and the selected stage's properties side by
side. On a narrower screen the pools sit above the graph. It starts with one stage per pool. Rename the engineering
stage **Reproduce** and the QA stage **Verify**. Drag **＋ Engineers** onto **Reproduce**, in the graph or in the
stage list under it, to add an **Implement** stage that waits for it. A pool dropped on the background of the graph
starts at once, and clicking a pool adds its stage after the selected one. Then drag the **then** ▸ port of
**Implement** onto **Verify**, and the one of **Reproduce** onto **Verify** again to remove that connection. Each
arrow also has a **→** ▸ port on the stage it starts from: drag it onto another stage to move the arrow there. To set
a rework destination, drag the **REWORK** ▸ port of **Verify** onto **Implement**. Dragging it there again removes
it. Without a mouse, select a prerequisite, choose
**Connect from**, then choose the downstream stage in the graph or the list, or use the stage form's
**Waits for** boxes and its rework list. Saving in manager mode removes the team's
stages from future launches. Enter acceptance criteria for each stage. For example, require a failing test before the fix,
a local commit and test command after it, and a passing rerun on the requested device. Use a human approval
on **Verify** if someone must examine that evidence before the manager summarizes the mission.

- Select a pool for each stage. Pin a particular slot or repository when required. Otherwise interchangeable
  slots can share the work. In hybrid mode the plan can choose a repository for each task in a stage.
- Independent stages can run in parallel within staffing limits. Every task of a prerequisite stage must be
  accepted before the next stage starts. Hybrid plans can also order tasks within a stage. The local example
  manager has a fixed demonstration reply; use a manual hybrid plan or a manager that can plan for your stages.
- Describe the input and output artifacts in words. The handoff uses text from prerequisite results. Include
  exact commits, paths or other references that the next employee can access. Separate task worktrees do not
  automatically share files. Long reports may be shortened in the next brief.
- When evidence is required, the result must include a line such as `Evidence: 28 checks passed; see run 42`.
  Use a separate line outside quotes and code blocks. Studio checks that the line has content. Use human approval
  to judge whether the evidence is sufficient.
- Allow automatic retries for failed attempts, within the team's attempt limit. For a verification failure
  that needs an earlier stage repeated, choose a rework destination on a straight chain of stages. A worker
  can return `REWORK: failing case still reproduces` on its own line. The earlier task and checks run again
  within the attempt limits. Keep one task per stage on that part of a hybrid plan. If someone needs to intervene
  when retries run out, leave fail-fast off. With fail-fast enabled, an unresolved failure ends the mission.

Save the design and launch. On the **Board**, follow a stage to its tasks, select an attempt and open its
run to inspect employee workflow steps. A required stage cannot be skipped by cancelling a task or adding
a replacement. Review failed attempts, retry or revise where allowed, or cancel the mission and launch a new
design. The launch snapshot preserves the original team and stages even after you change the design.

**Discuss an idea before launch.** Each project has its own teams, conversations and missions. Save a team,
then open **Task Forces → Designer → Discuss an idea**. Choose the team and an available agent CLI, model and
reasoning level. Even with the local example team, discussion uses your chosen CLI and may incur provider charges.
For fixed workflows discuss the objective, then use **Launch** directly. The draft steps below apply to
manager-driven and hybrid teams. Hybrid drafts must cover every stage.

1. Start a conversation. Describe your goal and use **Send** to refine the scope. For example, ask how to export
   a report, then agree on CSV with headers and a separate user guide. You can reopen the conversation later.
2. Choose **Draft missions**. You can include a final instruction such as “Make the export and guide separate
   missions.” The agent can propose one to eight missions. No team workflow starts at this step.
3. Review each objective, worker assignment, dependency and acceptance criterion. Dependencies apply within a
   mission. Save any edits, then choose **Launch mission** and confirm for each mission you want to start.
   The team uses your saved graph directly. Open the launched mission to follow progress; other drafts can wait.
4. To revise the scope, continue the conversation and draft again. Confirming replaces all unlaunched drafts
   in that conversation, including local edits. The conversation and launched missions stay available. If the
   project's task force catalog changes, draft again against the saved team before launching.

**Delete conversation** removes the messages and drafts after confirmation. Missions you already launched
remain in the project's mission history. Each project can keep up to 200 conversations. Start a new conversation
after 100 exchanges or 64 launched drafts. For long discussions, restate essential decisions in the final request:
the agent receives a limited selection of earlier messages and draft details.

**If another window edits the same draft**, compare its saved version with your changes. **Use the saved version**
discards your local edits. **Keep my edits** lets you save your whole draft over the other version. If the other
window has launched or replaced the draft, copy any local edits you want to reuse before leaving the project.
Unsent messages and unsaved edits are local to the open page. Save or copy them before reloading.

**Edit a worker's workflow.** Select the worker template and choose **Open workflow in Designer**. This opens the
workflow's editable design. Validate, save and freeze a new revision. Return to the template, choose the new
revision and save the team. Existing missions keep their original revisions.

**Create your own team.**

1. In the project's **Library**, create and freeze a Role such as *Grade 6 engineer*. In the project Designer,
   freeze a workflow with a Text input named `task`, `question` or `objective`, optionally `evidence` (Text),
   and a Text End or a **Text Loop End**. Connect the input to the agent that should receive the assignment.
   The workflow can call other workflows. Its internal agents keep their models, skills, policies and tools.
2. Make a template for each combination of role, workflow and instructions. Use **Duplicate** to
   pair the same Grade 6 role with development and investigation workflows. Give the manager a template
   whose workflow can plan and summarize. [Manager replies](AGENT_STUDIO.md#task-forces) shows the expected format.
3. Create a force, select the manager on **Name & limits**, then open **Organisation** and add a development pool. Set **Slots**, **Always staffed** and **At once**
   to 3 for three engineers who can work in parallel. Choose the development template as the default and override
   slot 3 with investigation. Add a separate QA pool. For temporary staffing, lower **Always staffed**. Additional
   slots are available on demand, up to the pool's limit. Automatic assignments use the lowest free slot and
   prefer the previous worker for a retry. Idle slots make no model calls.
4. Set the reporting relationships and concurrency limits. Reporting relationships tell agents whom they report
   to. A dependency determines when an assignment can start. For example, put QA under the lead and make its test
   task depend on both development tasks so the tester receives both reports. **Run at once** limits concurrent
   workers across pools. **Steps per run** limits each manager or worker workflow, including its child workflows.
5. Save the design. Enter the objective and let the manager plan, or supply your own initial tasks. Each mission
   keeps the saved settings and revision ids from launch. You can revise the design for the next mission.
   Switching to manager planning keeps your manual task graph in the form for later. **Discard this launch**
   clears the form. Save the design and finish or copy any draft work before closing the browser.

**Use one pool for several repositories.** For example, give a pool two slots with the same *Kernel engineer*
template. In the pool settings add two repository targets: `pytorch` pointing to `/project/pytorch` and
`torch-xpu-ops` pointing to `/project/torch-xpu-ops`. Choose a branch, tag or commit for each, or leave the revision
empty to use the checkout's `HEAD`. Save the team. Both checkouts must already exist on the server.

Assign the copy task to `pytorch` and the softmax task to `torch-xpu-ops`. Leave worker selection automatic so either
engineer can take either task. A pool with one target selects it automatically. With several, choose one per
task or let the manager select from the saved IDs. To work on two revisions of the same checkout, give each
revision its own target ID.

When you import a manual mission into **Validate & Improve**, its plan keeps each task's target ID.
Validation checks those IDs against the team being evaluated.

At launch, Studio records the commit for every target, even for tasks added later. Each task starts in its own
Git worktree at that commit, overriding the template's working folder. Retries and revisions keep the worktree
even if another slot in that pool takes over. To change repositories, add a new task. Keep machine-based testing
in a separate pool: these worktrees are local. Pools without targets keep their template workspace settings.

**Give each role its own resources.** In **Task Forces → Designer → Worker templates**, select a template.
Set the default resources for its frozen role revision. All templates in this project using that revision
inherit those defaults, even if they run different workflows. When the last template using a role changes,
its saved defaults remain editable below the worker template list. Add or exclude resources on a template, then
open **Task forces → Organisation**, select a worker pool and adjust individual slots. Save the design before launching.

For example, give the Software engineer role a setup wiki and a hardware specification. Add a review checklist
to the reviewed engineer template. Give just the second engineer a test machine. On the mission's **Board → Team**,
expand **Resources at launch** under each worker to check the assignments, including slot overrides.

- **Reference only** is the default. Add a name, description and optional reference for a machine, wiki,
  knowledge base, hardware specification or other resource. Include relevant facts such as memory size in the
  description. A link or machine name alone grants no access. References aren't fetched automatically.
- **Run on a machine** explicitly selects a registered machine for that worker's workflow. Use a scratch
  workspace. A worker can have one execution machine; exclude an inherited selection before adding another.
  Without a resource selection, the workflow keeps its usual machine assignment, if any.
  Selecting the same machine keeps the workflow's environment script, working directory and command timeout.
  Selecting another machine uses that machine's default working directory and the default timeout, with no script.
- **Include a file** from a frozen project Source for a wiki or knowledge base. Specify a relative path within
  the Source, such as `guide/setup.md`. The Source's file filters still apply. The Source revision fixes the
  folder settings; the file itself is read when the attempt starts. Changing the file can affect a later retry.
  Each worker can have up to 16 resources, including up to four files. Each file contributes its first 4,000
  characters. An unavailable required file or machine fails the attempt. The discussion agent and manager
  can use worker resource names to plan assignments. Only the assigned worker gets the attached text directly.

Only attach material you intend to share with the workflow and its provider. Run inputs are saved, and workers
may include information in reports that reach the manager and dependent tasks. Keep credentials and private
keys out of descriptions, references and attached files. An assignment does not restrict other access the
workflow or host CLI already has.

**Working folders.** Scratch gives each attempt a separate folder. Shared lets workers exchange files in the
same mission; coordinate concurrent writes. For local code changes, configure pool targets or choose Git worktree
on the template and enter the absolute path of the checkout. Each task gets its own branch,
`waw-force/<mission>/<task>`, starting from the target's launch commit or, for a template checkout, its HEAD at
dispatch. Retries in the same repository reuse that task's worktree, including unfinished edits. Leave the branch
checked out until the task finishes. Local folders stay under `<state_dir>/task-forces/` after a mission ends.
Open the attempt to find the exact path. Review and integrate changes yourself before removing a worktree.
The folder sets the agent's starting directory; provider permissions still govern what it can do. A workflow
assigned to a remote Machine uses its own per-run folder there and requires scratch mode. The manager uses scratch.

Workers receive the acceptance criteria and results of their direct dependencies so they can check reported
values against expectations. Managers also see those criteria during updates and summaries. Long briefs can
shorten the criteria, so put important thresholds first.

**Follow the mission.** The **Board** shows the task dependencies, workers, attempts and results. Open the
associated Studio run to inspect steps and answer workflow waits. Each accepted result releases tasks that need
it. Enable review before launch to inspect submissions, accept them or request changes. The board keeps each
revision request with the attempt it concerns. If another attempt arrives while you write feedback, review the
new result before reusing or discarding your draft. You can retry a failed assignment on another worker
where the stage allows it. A fixed slot stays assigned, and structured retries stay in the original pool.
Independent tasks can continue unless fail-fast is enabled. Pause holds new work;
already running workflows can finish. Cancelling a mission stops further scheduling and requests cancellation of
active runs. It cannot undo changes already made by a provider. Closing the browser leaves the mission running.
When the server restarts, the board reconnects to existing Studio runs. Check the last attempt before retrying
any externally visible operation.

**Reuse what you learned.** Under **Insights**, review the project's mission history. Save guidance you want
agents to use again and enable it for future launches. Enabled notes become part of the context sent to agents;
leave out private information. Up to 12 enabled lessons totaling 6,000 characters can be included. Changing
guidance leaves earlier launches intact.

### Check a checkout latency budget

> **Example: Investigate a slower payment step.** Your team allows 250 milliseconds for three sequential calls in a checkout request. Payments just changed. Compare a baseline trace with a new trace and identify which call accounts for the difference.

**What you need.** A writable Studio workspace and [the checkout timing project](guide/checkout-timing.json).
The file contains a frozen workflow with two additions and an integer result. It runs locally without a model.
The inputs below are sample measurements. Studio calculates the total from the numbers you supply.

#### Import the timing project

1. Open the linked JSON file and copy the complete document, including the outer braces. If your browser downloads it, open the file in a text editor.
2. In **Agent Studio → Projects**, open any project. If you have none, use **New project** to create a practice project.
3. Open **Library → Components**. Expand **Export / import project** below the component list. Paste the JSON into the document box, enter `Timing exercise` as the new project name and click **Import**.
4. Studio opens a separate project. Look for **Checkout duration**, revision **1**. If you see a digest error, copy the original file again without editing it. Give the project its name in the form.

![The project import form with the document pasted and Timing exercise entered as the new name](guide/images/timing-import.png)

#### Trace the calculation

In **Designer**, choose **Combined** to see how values and execution move through the workflow. Select each node to inspect its inputs.

| Node | What it receives | What it produces |
| --- | --- | --- |
| **Subtotal** | `catalog_ms` and `pricing_ms` | `basket_ms`, the time before payment |
| **Total** | `basket_ms` and `payment_ms` | `total_ms`, the time for all three calls |
| **End** | `total_ms` | The run's `value` in milliseconds |

![The two Add nodes share basket_ms and pass total_ms to End](guide/images/timing-design.png)

#### Compare two requests

Choose **Run → Empty form** under **Start from**. Use revision 1. Match inputs by name and enter whole milliseconds. Click **Run**. After it completes, choose **Back to design** and repeat with the second row.

| Request | catalog_ms | payment_ms | pricing_ms | Expected value |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 42 | 142 | 58 | 242 |
| After the payment change | 42 | 177 | 58 | 277 |

![The second launch uses 177 ms for payment and preserves the other two measurements](guide/images/timing-launch.png)

Open **Runs & history** and switch between the two runs. Check `outputs.value` in the run details. Both should say **completed**. That status means the calculation finished. You still need to compare the value with the budget.

![The completed second run shows basket_ms of 100, total_ms of 277 and the event log](guide/images/timing-result.png)

**Decision.** The baseline had 8 ms to spare. The new request exceeds the budget by 27 ms. The subtotal stayed at 100 ms and payment grew by 35 ms. Investigate payment first. With the other calls unchanged, try `payment_ms = 150` to verify the exact boundary of 250 ms.

**Use your own measurements.** Take nonoverlapping durations from one request trace. Parallel calls overlap, so adding their durations can overstate elapsed time. To assess a percentile target, compute end-to-end durations across many requests before taking the percentile. Two examples alone cannot establish a production regression.

### Review a release claim with a writer and critic

> **Example: Challenge a claim about checkout speed.** Someone drafted “Checkout is 30% faster.” The only recorded change is that the receipt page ships 20 KB less JavaScript. Use a second agent to challenge the claim before it reaches customers.

**What you need.** A configured agent CLI and model. A run can use provider credits. The screenshots use a test agent to illustrate the controls. The sample wording below is an editorial target, not a measured performance result.

#### Give each agent a separate job

In **Agent Studio → Teams**, select **Writer and critic** and click **+ New**. Keep the template's review link. On **Design**, click each box and replace **Instructions** with the corresponding text. Select **read only** for Writer and verify that Critic has it selected too.

**Writer**

```text
Write one customer-facing sentence using only facts in the brief.
Keep the scope and avoid invented numbers.
```

**Critic**

```text
Check every claim against the brief. Request revision for speed claims
or invented numbers. Approve only when every claim is supported.
```

For **Critic**, select **wait for my approval before each turn**. Check the provider and model for both agents. Wait for **saved** before leaving Design.

![Critic selected with a review link from Writer and approval enabled in the inspector](guide/images/claims-design.png)

#### Submit a brief with the evidence attached

Open **Deploy & runs**. Paste the following into the task field, then choose **Run**.

```text
Rewrite: “Checkout is 30% faster.” Evidence: the receipt page now uses
20 KB less JavaScript. No checkout timings were measured.
```

![The release claim and the available evidence entered together in the task field](guide/images/claims-brief.png)

#### Inspect the draft before review

When the run says **waiting**, expand **What it was given** at the approval prompt. This shows the Writer's draft. The Critic receives that draft for review and can miss facts from the original task. Supply the source facts directly in **A note for it (optional)** on each review turn:

```text
Evidence: the receipt page now uses 20 KB less JavaScript. No checkout timings were measured.
```

![The Writer's draft and the source facts entered in the approval note for Critic](guide/images/claims-review.png)

Select **Approve** to let the Critic take its turn. This permission applies to the next agent turn. Publication remains your decision. Look for **asks for a revision** or **approves** on the Critic step. If the Critic requests a rewrite, inspect the next draft and supply the evidence again before approving another turn.

In this scripted example, the Writer drops the speed claim but still says the change affects all of checkout. The Critic asks for a narrower claim. The Writer changes “Checkout” to “The receipt page” and the Critic approves the revision.

![Four steps from the first draft through a revision request, a corrected draft and approval](guide/images/claims-verdict.png)

**Check the final sentence yourself.** A run can finish when the review rounds run out. If the final Writer step comes after the last Critic verdict, the new wording has not been reviewed. Compare it with the evidence before publishing.

| Candidate copy | Editorial decision |
| --- | --- |
| “Checkout is 30% faster.” | Reject. There is no timing measurement. |
| “Checkout downloads 20 KB less JavaScript.” | Revise. The evidence covers only the receipt page. |
| “The receipt page now loads 20 KB less JavaScript.” | Accept if the release evidence confirms that figure. |

**Try a second brief.** Remove the 20 KB figure from both the task and the approval note. Say only that the receipt page's JavaScript bundle got smaller. Start another run. If a number reappears, check the Writer and Critic instructions and the supplied evidence before using the copy. For performance claims, [compare actual request timings](#check-a-checkout-latency-budget) before choosing wording.

### Coordinate checkout tests before QA sign-off

> **Example: Prevent an unexpected charge.** A shopper sees a cached price. Before checkout the price can rise or fall. Two engineers should exercise the two paths independently. QA should see both accepted reports before comparing the receipts.

**Practice setup.** As the local owner, create a fresh `Checkout QA` project in **Agent Studio → Projects**. Choose **Task Forces → Designer → Add example team**. Use the local example so you can rehearse without a model account. Its replies are simulated. This exercise verifies scheduling and approvals; actual price checks require a staging checkout and test evidence.

#### Set up two stages

Open **Task forces** in the Designer, select the example engineering team, open **Team workflow** and choose **Hybrid**. The team defines the stages and you supply the individual tasks. Select each stage, set its **Id** and press Enter. Fill in the other fields as follows.

| Field | First stage | Second stage |
| --- | --- | --- |
| Id | `test` | `verify` |
| Pool | Engineers | QA |
| What to do | Exercise price changes | Verify receipts |
| Acceptance criteria | Record the displayed, confirmed and charged amounts. | Match both receipts to the last confirmed price. |
| I approve this stage's result myself | Checked | Unchecked for practice |

Check that **verify** depends on **test**. The arrow points from `test` to `verify`. Save the design.

![The two stages and the Verify receipts criteria for the QA pool](guide/images/checkout-stages.png)

#### Assign two parallel checks and one QA task

Choose **Launch a mission** and enter `Check that a stale catalog price cannot silently change at checkout.` Choose **I write the task graph → Edit as JSON**. Replace the contents with this plan and select **Use this**.

```json
{
  "tasks": [
    {"id": "up", "pool": "engineers", "stage": "test", "dependsOn": [],
     "title": "Price rises from $20 to $25", "criteria": "Confirm $25 before charge."},
    {"id": "down", "pool": "engineers", "stage": "test", "dependsOn": [],
     "title": "Price falls from $25 to $20", "criteria": "Confirm $20 before charge."},
    {"id": "qa", "pool": "qa", "stage": "verify", "dependsOn": [],
     "title": "Compare both receipts", "criteria": "Match each receipt to the confirmed amount."}
  ]
}
```

The empty `dependsOn` lists leave task ordering to the stage connection. Studio adds both engineering prerequisites to QA. If the plan is rejected, check the stage IDs and the pool IDs against the saved team.

![The manual plan with the price increase assigned to an available engineering slot](guide/images/checkout-plan.png)

#### Verify the approval rule

1. Choose **Launch mission**. Open **Board → Task graph**. Wait for `up` and `down` to reach **Submitted**. The QA task must remain **Blocked**.
2. Open one engineering task, inspect the attempt and choose **Accept** for the rehearsal. Close the task. QA should still be blocked because the other report is pending.
3. Accept the second practice report. QA can now start. Open its attempt to inspect the underlying workflow run.

![Both engineering tasks submitted for review while QA waits for both approvals](guide/images/checkout-blocked.png)

![The completed rehearsal with both engineering tasks and QA accepted](guide/images/checkout-complete.png)

#### Apply the plan to a staging release

Use [Task Forces](#task-forces) to replace the example workers with frozen workflows that can access your staging environment. Use test orders and a payment simulator. Enable human approval on **verify** as well. Give each engineer a distinct product or test account so simultaneous price changes cannot interfere.

| Scenario | What the engineer should capture | When to withhold approval |
| --- | --- | --- |
| Price rises | Display $20, update to $25, confirm $25, capture the $25 receipt. | A charge occurs before confirmation or the receipt differs. |
| Price falls | Display $25, update to $20, confirm $20, capture the $20 receipt. | The old amount is charged or shown on the receipt. |

Require the build identifier, test order reference and a report location QA can open. A useful report line looks like `Evidence: staging build 184, test order UP-07, displayed $20, confirmed $25, receipt $25`. A line alone cannot prove the test passed. Compare the referenced record with the report and request changes for missing or conflicting evidence. Record the release decision only after both cases agree with their receipts.

## Agents (monitor)

Track active sessions across projects and find agents waiting for your input.

> **Example: Check an ongoing test run.** While an agent is testing a change, open **Agents** and locate its session by project. Compare its current activity with your request. Open the conversation to check the full test output before accepting the result.

The **Agents** icon of the activity bar watches OpenCode, Codex and Claude Code sessions — also those you started in
a terminal or another tool — and tells you when one needs you.

- **Folders** (sidebar): the wiki folders, plus any local folder you add (**+ add folder**) or a folder on a machine
  (**+ on a machine…**; its sessions are read there over ssh). The sessions found in the checked folders (and their
  sub-folders) are listed; check the ones to monitor.
- **Add a session by its id** when you cannot tell sessions apart by their titles: choose OpenCode, Codex or Claude
  Code, paste the id (`ses_…` / the UUID), optionally give it a name to show.
- **The main page** shows every monitored session with its state: **needs you** (red, first, counted on the Agents
  icon and in the browser tab title; optional browser notification), **working**, **error**, **stalled**, **idle**,
  **not found**. "Needs you" means: a question / approval request is pending, a tool call has been waiting without
  progress (usually a permission prompt in a terminal), or the agent's finished turn ends with a question. It
  refreshes every few seconds; **Refresh all** re-reads everything. Tick sessions' boxes for **Delete selected**:
  after a confirmation they are deleted **permanently** from OpenCode / Codex / Claude Code (their history is gone),
  not only from this monitor.
- **When a session needs you:** **notify me** shows a browser notification; **🔔** picks a sound — *Chime*, *Bell*,
  *Ping*, *Beep beep*, *Marimba*, *Alert*, or **My own sound…** (an audio file of up to 1 MB, kept in this browser) —
  with a volume slider and **▶** to try it. *No sound* is the default.
- **Star** (☆ on a row): starred sessions, of any provider, get their own **★ Starred** group, first on the page and
  in the sidebar list; starred app sessions also come first in the session pickers.
- **Click a session** to put it on stage (80 % of the page): its conversation (tool calls optional), live while it
  runs, and a box to **continue it** — the message runs the provider's CLI on that session in its folder
  (`opencode run --session`, `codex exec resume`, `claude -p --resume`). **Open in terminal** opens the provider's own
  interactive UI on the session in a terminal tab — the place to answer permission prompts.
- **Send inputs to a session.** Use **Add files…** and **Write input…** to combine pictures, notes and documents.
  Put the items in order with **↑** and **↓**. Check the session and machine before sending: for a remote session,
  the inputs go to the agent on that machine. Both **Quick Reply** and the conversation accept up to 32 items
  (16 MiB total): PNG, JPEG or WebP pictures up to 5 MiB each and UTF-8 documents up to 128 KiB each.
  The monitor may save pictures and large documents as files on the session's machine. Those copies remain
  after the send. Reloading the page discards unsent inputs.
- **Rename** (✎ on a row, or **Rename** on stage): for an OpenCode session it changes OpenCode's own title (through
  `opencode api PATCH /api/session/<id>`, OpenCode v2 with its background server), so OpenCode and every other client
  show the new name too. For Codex, Claude Code and OpenCode v1 (no rename command) it sets the name shown in this
  app; empty goes back to the session's own title.
Sessions are read where the agents keep them: `opencode session list` / `opencode export`, `$CODEX_HOME/sessions`,
`$CLAUDE_CONFIG_DIR/projects` (default `~/.claude`). `[agents.claude] bin` sets the Claude Code executable.

### Picking up work across several agents

> **Example: Return after lunch.** In **By status**, answer a blocked agent under **Needs you**, then inspect a completed task under **Ready for review**. Acknowledge the reviewed update and check that its finished session moves to **Idle**.

Open **Agents → By status** to decide where to spend your attention. Start with **Needs you** for questions or problems,
check **Ready for review** for finished sessions with new updates, and leave **Working** sessions to run.
Once you acknowledge the updates, a finished session moves to **Idle**. Unavailable sessions appear under
**Not found**. **Parked** is for tasks you want
to set aside. Parking a session changes how you organize it; the agent can still run.

Read the card for the goal, progress, current activity and next step. These are short extracts from the agent's
conversation, generated locally as the monitor refreshes. **Refresh all** checks again on demand. No extra model
calls are needed. Open the conversation for the complete answer, especially when the agent hasn't stated a next
step. **Changes** shows recent updates and, for an open workspace, a shortcut to review its uncommitted changes.
That diff covers the whole folder, including edits by others. Use **Reply** to answer directly on the card or
**Terminal** to open the provider's interactive session. In **Context…**, enter your own goal or clear it to
restore the automatic one. You can also edit and save notes in the open conversation's **Context** section.

**New since your last visit** starts with the latest request and what followed it. Opening a conversation marks
the updates as seen but keeps them on screen until you choose **Got it**. You can also use **Mark seen** on a
card or **mark all seen** for every monitored session, including those hidden by filters. Scanning the dashboard
doesn't mark conversations as read. Search by name, goal, notes or tags, filter by priority, or select **new only**
to see sessions with updates. Expand **Today** to see activity across
monitored sessions since midnight UTC. Both lists are condensed; open the session for the full history.

For example, if three agents are investigating a slowdown, open **Context…** on each card, give them the same
task group, *Import performance*, and **Save**. Choose **By project** to see them together (stars come first in
their own group). Click a tag such as *benchmark* or *release* to find work across groups. Give the release blocker high
priority. In the benchmark session, link the profiler as a dependency and add a personal note such as
“Compare with Tuesday's baseline before merging.” Use a related-session link for a parallel investigation
that doesn't block the benchmark. These links help you check progress and switch conversations; they don't
schedule agents. Notes stay separate from the agent conversation and survive automatic summary updates.

## After a reload or closing the browser

See which tabs, reading positions and running tasks you can return to when you reconnect.

> **Example: Resume reading after a browser restart.** Open two documents, scroll to the checklist in the second one and close the tab. Reopen the workspace in the same browser. Check the active document and reading position before continuing.

The window comes back as you left it: the folders and document tabs, the active document with its reading
position and open discussion, the **Terminal** or **Diff** view (and which diff), an open **PR tab** with its
*Overview* / *Files* sub-tab, and where long views were scrolled (PR overview and files, the diff, the file tree,
Reviews). Text typed but not sent yet is kept too: replies in the discussions panel, *Ask about this document*,
folder chats and the PR conversation box. This is stored in the browser (per browser and named workspace);
discussions, reading positions and settings are on the server, and so is the layout — folded panels stay folded
(and unfolded ones open), with their sizes, for your account in every browser. A closed tab stays closed.

Each browser tab keeps its own place: reloading a tab shows the activity, view and sub-page that tab showed (for
example Agent Studio with the open project, component and its *Library* / *Catalog* tab, the Insights or Reviews
sub-tab, the open PR), even if another tab or device of your account went elsewhere since. A new tab, or the
browser opened again, starts where you were last in any tab.

## Reading documents

Navigate long documents by heading and find text within the current file.

> **Example: Find the release steps.** Open `architecture.md` and choose **Release checklist** in the outline. Compare the checklist with the **Checkout** section by selecting each heading. The reader jumps to the chosen section in the same tab.

![Product catalog document with Checkout and Release checklist in the outline](guide/images/reader.png)

- **Tabs**: every document you open gets a tab above the reader (like the terminal tabs); opening one that is
  already open switches to it, and a new tab opens right after the current one. Click a tab to switch (also across
  folders); close it with `×` or a middle-click — closing the active tab opens its neighbour. Drag tabs to reorder.
  Right-click a tab for **Close**, **Close Others**, **Close to the Left / Right**, **Close All** and **Copy Path** (**Copy Link** on a PR tab).
  Tabs are remembered in this browser. Two files with the same name show their parent folder (or the folder name
  when the same path is open in two wikis). Switching away from unsaved edits asks first.
- The tree lists every file with a kind icon (folder, Markdown, image, PDF, Word, PowerPoint, Visio diagram,
  notebook, code, script, data, text, archive, binary; a small arrow marks symlinks, a broken-link icon marks dangling ones). Git status badges show
  `untracked` / `modified` / `clean`.
- The reader opens **Markdown**, **any text or source file** (C/C++, Python, YAML, XML, JSON, shell…, shown as
  numbered code), **Word**, **PowerPoint**, **Visio**, **PDF** (browser viewer) and **images** (click for actual
  size).
- **Word, PowerPoint and Visio** (`.docx`, `.pptx`, `.vsdx`) have two views, switched with **Layout | Text** in
  the document header (your choice is remembered):
  - **Layout** (default) shows the original: pages, slides and diagrams exactly as their authors made them,
    rendered once by LibreOffice on the server and shown in the browser's PDF viewer (zoom, page navigation,
    search). The first opening of a file takes a few seconds; afterwards it opens at once until the file changes.
    **Download the original** fetches the file itself.
  - **Text** shows selectable text — Word as a document, PowerPoint one card per slide (title, bullets, tables,
    pictures, speaker notes), Visio one section per page with its shapes' text. Selecting text, discussions,
    review marks and diff comments work here like on Markdown. **Ask about a passage…** in the Layout view and
    opening a discussion from the panel switch to Text.
  - Older and OpenDocument formats (`.doc`, `.ppt`, `.pps(x)`, `.vsd`, `.rtf`, `.odt`, `.odp`, `.odg`) have the
    Layout view only; like PDFs, discussions on them are about the whole document (**Ask about this document**).
  - Layout needs LibreOffice on the server (see DEPLOYMENT.md); without it the Text view still works.
- Links to sections (`#heading`, `other.md#heading`) scroll inside the reader; heading ids follow GitHub's rules.
- Your reading position is saved when you stop scrolling for a second and restored next time; nothing is marked
  reviewed by scrolling.
- When a file changes on disk (agent, terminal, Git), a banner offers **Refresh**; your position is kept.
- **↻** (file tree, diff view) re-reads from disk. Its icon spins until the refresh is done, at least one full turn.
  Normally not needed: the file watcher keeps the tree up to date. If the watcher starts with a “Too many
  open files” error, the app automatically checks that folder every few seconds instead. Restart the server
  after freeing up file watchers to resume native notifications. If a folder cannot be listed (server
  unreachable), the tree keeps the earlier listing with a **Retry** link.
- **Refresh one folder**: hover a folder (or a root folder) in the tree and click its **↻**. Only that folder and
  the folders open inside it are re-read. Expanding a folder always re-reads it too.
- Row actions (↻, ±, lock, ✕) appear on hover at the right end of the row, so file names keep their full width;
  a click anywhere else on a row opens the file or expands/collapses the folder.
- **Read | Discuss** in the document header: *Read* is a plain viewer — selecting text only shows a small copy icon;
  *Discuss* opens the question box on selection. **Ask about selection** works in both modes.

## Asking about a passage

Select text to give an agent the exact context for a question.

> **Example: Check a cache policy.** In **Discuss**, select “The service caches responses for 30 minutes.” Ask “How could a price change affect checkout during those 30 minutes?” Press Enter. Click the highlighted sentence to reopen the answer later.

![A question about the highlighted cache policy, ready to send](guide/images/question.png)

1. In *Discuss* mode select a few words, a sentence or several lines. After a short pause the question box appears
   next to the selection (the copy icon on the quote copies it; Ctrl/⌘+C works too).
2. Type the question, pick a session (default: the document's session) and press **Enter**.
3. A discussion is created for exactly that passage; the answer streams into the discussions panel. Highlights mark
   discussed passages; click one to reopen its discussion.

Anchors survive edits: if the passage moves, the discussion follows; if the text changed or became ambiguous, the
discussion is flagged *orphaned* / *ambiguous* and keeps the original quote — use **Reanchor manually** to attach it
to the new text. **Mark reviewed** marks a passage reviewed; it turns *needs review* when that text changes.

**Asking about text, a page, a slide or a picture (PDF, Word, PowerPoint, Visio).** PDFs and the *Layout* view
of Office files are shown by the app's own viewer, which fills the reading area (zoom with − / Fit / +; *Fit*
fits pages to the width and whole slides to the window):
- **Select text** on a page → **Ask about selection** (the page number goes with the question).
- **Ask about this page** / **Ask about this slide** above each page sends an image of it to the agent.
- **Select area**, then drag a rectangle around a figure, diagram or table → only that part is sent as an image.
- A page with discussions shows *n discussions* (click to open); clicking a page/slide discussion in the panel scrolls to it. The panel
  names them (*📑 Slide 3*, *🔲 Area of page 2*) and shows the attached image.

In the *Text* view, hover a picture for **Ask about this image** and, in PowerPoint, a slide for **Ask about this
slide** (a normal anchored discussion on the whole slide's text). Selecting text works as everywhere.

**Asking about the whole document.** The discussions panel has a question box at the top (*Ask about this
document…*, also in Flat mode; **＋ New question** from an open discussion brings you back to it). Type and press
Enter: the agent reads the whole file. **Ask about this document** in the document header does the same. Works for
every format the reader opens — Markdown, text/source, PDF, Word, PowerPoint, Visio (also in Layout view) and
**images** (PNG, JPEG, GIF, WebP, BMP, AVIF), whose picture is attached to the question so the agent sees it. Such discussions are listed as *📄 whole document*, highlight
nothing, and never become *orphaned* when the file changes; replies stay about the whole document.

## Discussions panel

Revisit answers alongside their source passages and ask follow-up questions in the same thread.

> **Example: Follow up on a risk.** Reopen the discussion on the cache policy. In its reply box ask “Which step in the release checklist would catch that?” Send it and check that the reply stays with the original quote and question.

![The Discussions panel beside the document with a question ready to send](guide/images/html.png)

Every question and answer — in discussions, chats, PR Development tasks, diff comments and the Agents monitor —
shows its date and time in **UTC+8** (e.g. `2026-11-12 15:03:21 UTC+8`): when you asked, and when the answer started.

- **Individual** — one discussion at a time: quoted passage, session (and its model), messages, **View diff**
  (changes since the discussion started), reply box.
- **Flat** — all discussions of the document as one chronological stream, grouped by passage; the reply box
  continues the selected discussion (default: newest). Useful when your questions are related.
- Failed answers keep your question; **Retry** with the same or another session. **Cancel** stops a running turn.
- **Links to what the agent refers to.** In discussions and chats the agent is asked to link every document, section,
  page or lines it refers to — of the document discussed or any other — with the file's absolute path and the place
  (`#Section heading`, `#page=7` for a PDF page or a slide, `#L120-L140` for lines); an absolute path it writes as
  `code` is a link too. Clicking one opens the file and jumps there, like *go to definition* in a code editor: in
  its folder of the window (the app switches folders), or in **Local files** when it is elsewhere on the server.
  When the path is not where the agent says, the file is looked up by its name in the open folders; if several
  files match, you choose which to open. An answer with several links shows **References (n) ▾**: the list of the
  places it cites, to pick one first. Ctrl/⌘-click keeps the browser's own behaviour.

### HTML answers (the MD | HTML switches)

> **Example: Compare two prices visually.** Choose **HTML** in the document question box. Ask “Show a table comparing the catalog price with the checkout price before and after a price change. Use $20 and $25.” Send it and check the two prices in the rendered answer.

![HTML selected beside the question about catalog and checkout prices](guide/images/html.png)

Answers come in one of two forms: **Markdown** (text, the default) or **HTML** (a page shown in the conversation).

- **Each conversation has its form.** Next to **Send**, every box where you ask an agent has a small **MD | HTML**
  switch: the form of *that* conversation's answers (a discussion, a chat, a side question, a PR Development
  task…). A conversation keeps its form for all its later answers, also after a reload or from another browser,
  until you switch it in its reply box; switching one conversation changes no other.
- **New conversations start with your default.** Account menu → **Answer form: Markdown | HTML** (*default for new
  conversations*). It is kept on the server for your sign-in (the access token, or each GitHub / Google login has
  its own) and applies to conversations started from then on; those that exist keep their form. The switch of a
  box that starts a conversation (the question about a document, a selected passage, a new chat…) shows the
  default; change it there before sending to start that conversation in the other form.
- **Each answer can be seen in the other form.** A completed answer has its own small **MD | HTML** toggle in its
  header, showing which form you see. Switch it and the agent **rewrites that answer** in the other form (a page
  for a text answer, text for an answer with a page): *Rewriting the answer as HTML…* shows the progress, then the
  rewrite replaces the answer on screen. The rewrite keeps what the answer says, its links and citations; it runs
  in a session of its own, read-only, and adds nothing to the conversation (its messages, its agent session and
  later questions all keep the answer as it was written). It is kept: switching back and forth again shows it at
  once, with no new run, and the form you chose for that answer is still shown after a reload. If a rewrite fails,
  **Retry** runs it again (or **Show it as written**). This toggle changes only how you see that answer, never
  the conversation's form.
- **Choose who rewrites it.** The **⟳** button next to the toggle opens the agent picker (**Agent Preferences** →
  *Renderings*): pick the agent, model, reasoning level or extra instructions for this rewrite, then **Rewrite as
  HTML / Markdown** (or **Rewrite again** to replace a kept rewrite). When no *Renderings* preference picks the agent
  CLI, the agent and model that gave the answer rewrite it (a preference for an agent that is no longer installed is
  skipped); the picker shows the agent the rewrite will actually use, also right after you save a preference from it. A line *Rewritten by* under the rewrite shows
  the agent and model that ran. Only one rewrite of an answer runs at a time: ⟳ and **Rewrite again** wait while
  either form is being rewritten, even when it is hidden. If a new rewrite cannot start (e.g. its agent is not
  available), the kept rewrite and the form shown stay as they were. **Retry** on a failed rewrite uses the agent
  chosen for it, also after a reload, unless you pick another with ⟳ first.

With **HTML**, an answer that has a shape comes as a page instead of a long text: options to compare side by
side, a flow or an architecture as a diagram, numbers as a table or a chart, a report on work done, a plan with
its steps. A short answer stays text: the agent is told to use a page only when it explains better than a
paragraph would.

- The answer starts with a few sentences (the conclusion), then the page is shown in the conversation under
  its title. While the agent is still writing it you see *Writing the page…*; the page appears when the answer is
  complete.
- The agent is asked to show rather than tell, using the richest form the content supports: **interactive**
  first (controls that drive a diagram or a chart, a small simulation), then **animated** (anything that happens in
  an order: a request through the system, an algorithm's steps, before → after), then a **static picture** (an
  SVG diagram or chart), and text only for what has no visual form. Animations come with a player: play / pause,
  step back and forward, a step slider. A player starts by itself once it is on screen, unless your system asks
  for reduced motion.
- **Select a part of the page** to ask about it, as for a text answer: a small bar appears under the selection.
  In a chat it offers **Ask in chat** (the part goes, quoted, into the chat's reply box: type your question below
  it and send) and **Ask in side chat** (a question in the side questions panel). In a discussion it offers
  **Quote in reply** (the same, in that discussion's reply box) and **Ask about this** (a question added to the
  discussion with the part quoted). The question box has the **MD | HTML** switch too: for a question added to a
  discussion it is that discussion's form; a side question starts with its chat's form (and keeps it when the box
  does not say otherwise), and a new discussion
  (Repo Insights, AI Radar, PR Overview) with your default — change it there for that answer's conversation.
- The page can be interactive: tabs, folding sections, sliders, things to pick. Buttons in it can **prepare your
  reply** (for example *Use option B*): the text is put in your reply box, and nothing is sent until you press
  Send, so you can change it first.
- Links to files in the page open in the app like the links of a text answer. A web link is not opened by the
  page: the app shows its address above the page, and you open it from there in a new tab.
- The page is shown at its full height, so the conversation's scroll bar is the only one (a page taller than
  20000 px, or one that sizes itself by the window, scrolls inside its frame).
- **Expand** shows the page over the whole window (Esc closes it), **Source** shows its HTML, **Download** saves
  it as one `.html` file you can open or share.
- The page follows the light / dark scheme of your system and uses the app's look.
- The page is closed off from the app: it cannot read your session or your files, call the app, open windows,
  or load or send anything over the network. It is a document, not a part of the app. (A page you download is an
  ordinary HTML file: open it as you would any file an agent wrote.)
- Where the app itself reads the answer (agent PR reviews, *Summarize into a document*, diff comments), answers
  stay Markdown whatever the switch says. Later questions in the same conversation get the content of earlier
  pages as text, so you can go on with "make step 3 smaller" in either form.

**HTML files of the wiki.** An `.html` file of a wiki folder (a distilled page, for one) opens **Rendered**: the
page in the same closed-off frame as an HTML answer, with the app's stylesheet and helpers, scrolling in the
reader. Its relative links open those files of the folder; web links are shown above it for you to open.
**Source** shows its HTML, where you select passages to ask about (as in any text file) and **✎ Edit** it.

**The instructions are a skill.** What the agent is told about pages is the skill
`backend/app/agent_skills/html-answers/SKILL.md` in the app's folder, with the page's stylesheet and helper
script (`base.css`, `base.js`) next to it. Edit it to change how pages are written; the next question in HTML mode
uses the edit, with no restart. To get such pages outside the app too, copy the folder `html-answers` into a
skills folder of your agent (for OpenCode `~/.config/opencode/skills/`, or `.opencode/skills/` of a project) and
ask for an HTML answer: the agent writes the page to an `.html` file and gives you its path (its last section,
*Outside Wiki Agent Workspace*, says how; the app does not send that section).

## Agent preferences

Choose default agents, models and instructions for tasks such as drafting commit messages.

> **Example: Customize commit drafts.** Open **Account → Agent preferences…** and find **Commit messages**. Add “Use one imperative sentence” to the instructions. Next time you choose **Draft with agent**, check the suggested message before committing.

![Agent preferences lists tasks including Commit messages on the left](guide/images/preferences.png)

Open the account menu and choose **Agent preferences…** to decide which agent runs a task. For example, you can
use a review team for pull requests, a single agent with higher reasoning for investigations and a faster model
for commit messages. Start by choosing the feature. Check the effective settings before you save a change.

Settings apply from broadest to most specific:

1. **All features** (global) supplies the starting choices across features. Its agent, model and reasoning level
   are the same setting as **Default agent and model…**: a change in either dialog shows in the other.
2. **Feature** changes the defaults for one kind of work, such as reviews.
3. **This project** changes that feature for the current workspace.
4. **This session** changes that feature for one conversation (offered when the dialog or the picker belongs to a
   session). An existing session also keeps its own agent, model and level over the three scopes above; only a
   session preference or an action changes them. A saved session preference stays: it applies to every later
   request of that session for the feature until you reset it; an action's choice is for its request only.
5. **Action** changes one request without changing the saved defaults.

Every field (agent system, agent, model, reasoning level, instructions) is **inherited**, **cleared** or **set**.
*Inherit* (or the field's **inherit** link) takes what the broader scopes give; the menu shows that value. Clearing
is a choice of its own and stays even when a broader scope changes later: *A single agent (no agent system)*, *The
configured default* agent, *The agent's default* model, *The model's default* level, or **clear** for inherited
instructions. *All features* cannot clear a field: leave it empty there. **Reset** forgets every field of the open
scope, so it inherits everything again. The effective summary names the scope each value comes from, and *Inspect
sources* lists what each scope saves.

Instructions typed in a scope **replace** the inherited ones; they are not added to them. They are sent to the agent
after the task's own prompt, so keep private reminders in your notes.

Choosing another agent drops the model and reasoning level of that scope, and a model chosen in a broader scope is
never passed to a different agent: choose the model and level again. Choosing another model drops the inherited
reasoning level, even one the new model offers: set the level in the same scope to keep it. The editor warns when an
inherited level is not offered by the model.

In an action's agent picker, a change applies to that request only (**use preferences** undoes it). **Keep it as the
default for:** *this session*, the feature or *this project* saves the change in that scope: later requests use it,
and the picker shows your preferences again. In an existing conversation, open **This session** in the picker
to **edit** or **reset** its saved choices. Resetting restores the session's own agent and model. It leaves past
answers unchanged.

For a pull request, choose the review settings before starting the review. Choose a single agent and its model
and reasoning level, or select an agent system where offered. Leave a team's model settings inherited to keep
each member's own configuration. A run-specific override leaves the saved system design intact. A result's
configuration describes the run that produced it; changing preferences later does not change that history.

**Example: use a team just for reviews.** Choose **Pull request reviews**, select the feature scope, choose your
agent system and save. Leave the individual agent, model and level inherited to use the team's own choices.
To use a different model across the team for one review, open the action picker, select the provider that
offers that model, then choose the model and reasoning level. Check the summary before starting the review.

An existing native session in the Agents monitor stays with the provider that created it. Published workflows
and Task Force roles keep their pinned model profiles. Editor completions use the editor's separate configuration.

Discussions started outside a wiki page use your *Wiki chats* preferences for the wiki folder they are kept in: a
to-do's **💬 Ask the agent**; in Repo Insights and AI Radar, **Ask about all of it** / **Compare them** / **Ask about
it**, a question about selected text, and **💬 Explain** on the selected item; a person's **✨ Summary** and **💬
Explain** on their selected post; and **Summarize key changes** of a connected local checkout (the repository's agent
wiki). The agent button beside each of these actions changes the agent for the next discussion it starts only: once it
has started, or when you turn to another item, post, report, person, to-do or repository, the button shows your
preferences again. The ask box of the discussions panel and its replies have their own agent button. Later discussions
of the same material continue the session of its earlier ones, so a *This session* preference saved from the button
applies to them. Each answer shows the agent and model it ran with.

PR Development (its discussions, drafts and fixes) and Agent Studio's Designer discussion run a single agent: their
agent buttons offer no agent systems, and a request naming one is refused (an *All features* agent system is not
used there). The *Agent Studio* preference picks the agent of a Designer discussion's first answer only: later
answers keep the discussion's agent and model until you choose another. Where a composer also has the model menu,
choose the agent and model in one of the two (the request is refused when both name one).

**Discussions and chats.** Every composer of a wiki discussion, a folder chat, a Local or machine chat, a side
question and a diff question has the agent button: the ask box, a question about selected text, replies, a new chat's
first message and the box of **Ask in side chat**. Its choice goes with that message only; switching to another
discussion, document or chat shows your preferences again (*Wiki discussions*, *Wiki chats*, *Local files chat*,
*Machine chat* or *Diff questions*, for the folder the conversation is kept in; in a Local chat after **Continue a
session…**, that session's). How the answer is chosen:

- An agent system answering the discussion goes on answering its replies (and retries), also the team of a pull
  request review or of a diff question. An agent or model chosen in the button applies to every agent of the team;
  *A single agent (no agent system)* answers with one agent instead. A team chosen in your preferences, including
  *This session*, answers the next reply too, where agent systems can answer.
- A reply in a **new session** starts with the agent and model your feature or project preference names (else the
  discussion's current one). Choosing a session for a reply makes that session's agent answer.
- **Retry** runs in the session of the answer that failed, with the agent it was asked for; choosing another session
  for the retry runs that session's agent and model instead.
- A model chosen for one message runs in a session of its own: the discussion goes on with it, but it does not
  become the document's default session, so other discussions keep your preferences.

## Agent sessions and models

Choose a model for a conversation and decide when to start with fresh context.

> **Example: Try a different model for a new topic.** Start a new session, choose an available model and ask “Summarize the checkout rules in three bullets.” Switch back to the earlier session to continue the original investigation with its own history.

![The Account menu includes Default agent and model](guide/images/account.png)

- **Default agent and model** (account menu → **Default agent and model…**): the agent, model and reasoning level
  every **new** session starts with — wiki discussions and chats, Local files and PR Development chats, reviews,
  previews, commit messages, … unless an **Agent preferences** feature or project scope chooses another for that
  task. It is the *All features* scope of Agent preferences: the two dialogs edit the same setting. Sessions that
  already exist keep their agent and model (and so do the discussions that use them); a question or session can
  still pick another. *From the configuration* goes back to `agents.default_provider` with each agent's own default
  model.
- **Agents**: OpenCode, Codex and **Google Antigravity** (its `agy` CLI) — each one installed and logged in on the
  server is offered wherever you pick an agent (**+ New session** buttons, the agent / model menus of the dialogs,
  PR Development, Local files chat). Antigravity streams its answer as it writes it; its conversations can be linked
  like the others'.
- Each document has a default session (top bar). The first question creates one with the default provider, or with
  the agent and model your agent preferences resolve to when the feature's or project's preference (or the
  question's own agent choice) names one. A discussion goes on with the agent and model its message chose: follow-ups
  continue in that session;
  **+ New session** makes a fresh one for future discussions; the session dialog can also **link an existing
  provider session** (e.g. the terminal conversation that wrote the page).
- **Model**: every session has a model and reasoning effort for its future turns — choose them in the session
  dialog, in the discussion's session box, or in the flat composer. OpenCode and Antigravity list their real models
  (Antigravity's reasoning levels: low … max); for Codex the configured default, profiles and common ids are offered,
  or type any id. Past answers keep their model. OpenCode's levels go from none to max, but each model has only
  some of them (GPT models: none … xhigh; Claude: low … max). When OpenCode runs as a server, the effort menu shows
  only the chosen model's levels. Switching to a model that lacks the chosen level resets the level to the default.
  If a turn still asks for a level the model lacks, the turn does not fail ("Variant unavailable"). The answer uses
  the model's default level instead, and a note in the answer says so. In Machines, your browser remembers the model
  you pick for each chat. Follow-ups keep using it until you choose another model or click **default**.
  Beside an answer’s timestamp, **Model** shows the model reported by the provider; **Requested model** shows the
  settings recorded for that turn when no provider report is available. **Reasoning** shows its level, or says
  when the provider’s default level was not reported. Changing the picker does not relabel earlier answers.
- Single-agent turns on the same session run one after another ("waiting for session"). Different sessions can run
  in parallel. A team uses its members’ own sessions and doesn’t wait for the discussion’s session.
- **Follow-ups are short**: the agent keeps its own conversation, so a reply sends only your new message when the
  agent already has the discussion — its last turn ran in the same session, no other discussion used that session
  since, and the file is unchanged. Otherwise (another discussion in between, another model or a new session, the
  file changed) the reply carries the whole context again: the passage, the earlier messages and the rules. PR
  Development turns, Control Center chats and Repo Insights chats always send the whole context, because each turn
  carries fresh data (the editor's current file and selection, the latest app or repository data).
- **Images in answers**: every agent answer (wiki chats, discussions, Insights, Local files and PR Development chats,
  …) shows the images it points at — Markdown images, links or `code` paths to `.png`, `.jpg`, `.gif`, `.webp`,
  `.svg`, … files on the server (absolute paths, or wiki paths) or on the web, and ```` ```svg ```` blocks (drawn, the
  source folded under them). Click a picture (PNG, GIF, SVG …) to open it in a dialog in the same window (also in documents and PR text), with zoom, closed with Esc or ×; Ctrl/⌘-click opens it the browser's way. A link whose file doesn't load stays
  a plain link. SVGs are always shown as images, so their scripts never run.
- **Fold buttons on every resize bar**: hover a bar between two panels and a small **‹ / › / ▾** button appears on
  it; it folds the panel next to it. Where the panel on the other side can be folded too, the bar has a
  second button pointing the other way (between the document and the discussions, the side list and the document, the explorer and the code, the
  code and the agent panel, the file editor and the chat in Local files, the conversation and the side column of a
  PR, the command list and the output in Build & test, the session list and the session in Agents, the list and the report / summary / highlights in Repo Insights —
  whose list can now also be resized and folded — and the report and its discussions). The buttons appear where the
  pointer is on the bar, and the bars are a little wider to grab. The panels: the side list, the discussions / side-question panels, the agent panel, the
  explorer, the outline, the PR side column, the command list and PR Development's bottom panel.
- **Fold the middle column**: in the wiki reader and in a PR review, **⇤** in the discussion panel's header folds
  the document / PR so the discussions take its width; the strip on the left (or **⇥**) brings it back. In PR
  Development, **Editor** in the toolbar folds the editor (the open files, with the Terminal / Build & test panel under them) — the explorer stays — so
  the agent panel takes the width; the **‹ Editor** strip brings it back. Both are remembered for your account, like
  every fold: also the PR conversation, the Build & test output, the Agents session view and the Repo Insights / AI
  Radar material folded from their bars.
- **Diagrams in answers**: ```` ```mermaid ```` blocks (sequence, state, flowchart, class … diagrams) are drawn
  wherever Markdown is shown — answers, documents, PR text — with the source folded under them, and open in the same
  dialog. Agents are told they can draw them, so you can ask for example "draw the sequence of `torch.xpu.manual_seed`".

### Several API keys

> **Example: Recognize a provider quota change.** If your administrator configured two keys and the first reaches its quota, check the turn's activity for the switch to key 2. If work already started, inspect what finished before asking the agent to continue.

You can give the agents several API keys; when the provider rejects the one in use (not authorized, expired token,
quota, billing, throttling), the **server** switches to the next one by itself — a broken key cannot run an agent,
so nothing here depends on the agent. If the agent had not answered or acted yet, the turn runs again with the new
key and its activity says *"API key 1 … cannot run agents: switched to API key 2 …"*; if it had, the turn ends with
that note and your next question uses the new key. A failed key is skipped for `key_retry_minutes` (30 by default).
When no other key is usable, the turn fails and says so (no endless retries). Settings: [CONFIGURATION.md](CONFIGURATION.md#agents).

- **Key files** — for OpenCode v2, whose background service reads the key from a file (`"apiKey":
  "{file:~/.config/bedrock.token}"` in its `opencode.json`). Put each key in its own 0600 file and name the command
  that puts a key in use; it gets the key on stdin:

  ```toml
  [agents]
  key_files = ["~/.config/bedrock-keys/key1.token", "~/.config/bedrock-keys/key2.token"]
  key_switch_command = "bedrock-token-refresh"   # checks the key, writes ~/.config/bedrock.token, reloads OpenCode
  key_target = "~/.config/bedrock.token"
  key_models = ["bedrock-runtime-"]              # only Bedrock models' failures switch keys
  ```

  A key the command refuses (e.g. Bedrock rejects it) counts as failed and the next one is tried. Your own OpenCode
  TUI uses the same file, so it switches too. The server does not switch back to key 1 by itself while another key
  works.
- **Key scripts** — for CLIs that read the key from their environment (Codex, OpenCode v1): `env_script =
  ["~/key_a.sh", "~/key_b.sh"]`, one script per key. Not for OpenCode server mode (`opencode serve` keeps the
  environment it was started with).

Account menu → **Default agent and model…** → **API keys** shows each key (its file's name, never its value), the
one in use and the failed ones with their error (and *readable by others* for a key file that is not 0600); **Use**
puts a key in use by hand (for key files: runs the switch command, and shows its error if it refuses), **Reset**
clears the results and goes back to key 1. It works while no agent can run.

**Switch automatically when a key fails** is on by default. Changes take effect immediately and survive restarts.
Turn it off to keep the current key after a provider rejection. A switch already in progress can still finish,
but the server will skip the automatic retry. You can still switch manually, including with **Find a working key**.

Each file shows the last result since startup or reset. *Switch accepted* means the switch command accepted that
file. A provider rejection or unsuccessful switch marks it *failed*. After the retry delay, *last attempt failed*
remains visible until a new result. The open dialog refreshes the countdown every minute or when the delay expires,
whichever comes first. *Status unknown* means there is no recorded result, even if the file is in use.
Opening the dialog and adding files to the pool do not run the switch command.

With key files, also:

- **Add to pool** — paste one or more full server paths, one per line, or choose nearby files from the list.
  The files join the pool in order after the configured `key_files`, ready for automatic failover. This saves them
  immediately without running the switch command. Duplicates are skipped. If a path is invalid, fix it and submit
  the whole list again. Files marked *added here* stay in the pool after a restart.
- **Use file** — add a single file and switch to it immediately. To activate a pooled file later, click **Use**
  beside it. If the switch command refuses it, it stays in the pool as failed
  and the automatic switching tries it again later.
- **Remove** takes a file out of the pool immediately, including a file listed in `key_files`. This survives
  restarts and leaves the file and configuration intact. Removing the active key does not revoke it or switch
  credentials. Click **Use** beside another key to switch. To restore a removed file, use **Add to pool**.
- **Find a working key** — checks the key in use with the switch command and, when it does not work (or the key in
  use is not one of the files, e.g. one put in `bedrock.token` by hand), tries the other keys of the pool in turn —
  those that did not fail recently first — until one is accepted, and puts that one in use. Every refused key is
  marked failed with its error.

## Editing a file yourself

Make precise changes in the built-in editor and save them to the file.

> **Example: Add a release check.** Open `architecture.md`, choose **Edit**, and add “Check the final receipt total” to the checklist. Save with **Ctrl+S** (Mac: **⌘S**). Return to reading mode and confirm the new bullet appears once.

![The Markdown source editor with Save and Done above the document](guide/images/edit.png)

**✎ Edit** in the document header (Markdown and any text/source file; Word, PowerPoint and PDF are read-only) opens an editor
in place of the rendered view.

- **Ctrl/⌘+S** or **Save** writes the file; **Done** (or Esc) goes back to reading. *wrap* toggles soft wrapping
  (off shows line numbers); for Markdown, *preview* shows the rendered result side by side. Tab / Shift+Tab indent and
  outdent (the file's own indentation style is kept), and the file's line endings (LF/CRLF) are preserved.
- Saving is safe against concurrent changes: if the agent, your terminal or Git changed the file after you started,
  the save is refused and you choose **Overwrite with mine**, **Discard mine, reload**, or **Copy my text**. A banner
  warns as soon as such a change happens while you edit.
- Every save is recorded as a version, so **View diff** and the Diff view show it, discussions re-anchor to the new
  text and reviewed passages flag *needs review* if their text changed. Nothing is committed.
- Locked files cannot be edited. Leaving with unsaved changes (another document, another folder, closing the tab)
  asks first.

## Editing through the agent

Describe a change in plain language and preview the proposed edits before applying them.

> **Example: Simplify a policy safely.** Choose **Preview change** and ask “Rewrite the cache policy in plain language. Keep the 30-minute limit.” Review the diff and choose **Apply** only if the limit and meaning are intact.

![Preview change with a request to preserve the cache limit](guide/images/preview.png)

- Ask explicitly ("please change …") in a discussion; the agent edits with its own configured permissions. The
  banner, **View diff** and the version history show exactly what changed. Nothing is committed automatically.
- **Preview change** (top bar) asks the agent to work in an isolated copy and shows a diff first; **Apply** writes it
  only if the file is still unchanged. The agent button beside **Generate preview** picks the agent, model, reasoning
  level and extra instructions for this preview (default: your *Edit previews* preference, or the provider of the
  session chosen in the list); with nothing chosen, the model of the document's session is kept, and clearing the
  model uses the provider's default. The preview shows the agent and model that actually ran. A team can preview
  too: every agent of the team, including those of nested teams, must be able to work in the isolated copy. A team
  is refused before anything is copied if any of its agents is an OpenCode server (`opencode serve` works in its own
  folder, not the copy), runs on another machine, or has a CLI that cannot isolate. A team does not need the
  default agent to be available. The team is checked once, and that version runs even if you edit it, or change the
  default agent its members without their own agent use, while the copy is made. If the checked team can no longer
  be used, the preview is refused (or fails) rather than running an unchecked team. With **Default provider** chosen,
  the agent button starts from the document's session when the preview will keep its model, so it shows what will
  run, and follows preferences you save from it. A warning appears when the agent that will run cannot preview,
  e.g. a default agent that is OpenCode in server mode. When a team runs, each of its agents is checked as the
  preview starts instead.

## Locks

Mark files or folders as read-only in the app to prevent accidental edits.

> **Example: Keep approved notes unchanged.** Lock the release notes folder before asking for a summary. Check for the lock icon and keep any draft in a separate folder. The lock covers app edits; terminal commands can still change the original files.

![A locked architecture document with its lock badge and editing controls disabled](guide/images/lock.png)

`🔒` next to a file/folder in the tree, or **Lock** in the top bar (also for a whole folder root). A lock makes the
path read-only *for the app and app-driven agents*: preview Apply, relink, history deletion and commits are refused;
the agent is told the path is locked (Codex runs read-only, Antigravity in plan mode); if a change happens anyway during a turn it is reported
as a *lock violation* for you to review: a notice in every open window of the app names the file, and the answer's
progress shows it too. The change is never reverted for you; review it in **Diff** and revert it with Git if unwanted.
Your terminal is never restricted.

## Diff review

Compare file versions line by line to spot unintended additions, deletions or edits.

> **Example: Check a new document.** After adding `architecture.md`, open **Diff** against HEAD in your Git workspace. Expand the file and check the green additions for the cache policy and release checklist. A new file should appear entirely as additions.

![The new architecture document appears as green additions](guide/images/diff.png)

Open with **Diff** in the top bar (the current document), `±` on a changed file/folder, or `±` on a folder root (all
uncommitted changes of that folder).

- Choose **base** (HEAD, a branch, a recent commit) and **target** (working tree or a commit); **Unified** or
  **Side by side** layout; optionally *Markdown only*. Untracked drafts appear as additions. Word and PowerPoint
  files are compared by their text (slide titles, bullets, table cells, notes), never as raw bytes.
- **Viewed** checkbox per file (collapses it, counted in the header); it clears itself when the file changes again.
- Select lines to comment: click a line, shift-click or drag for a range. Then either
  - **Add to review** (Enter) — stash for the review (next section), or
  - **Ask now** — start a discussion immediately; the answer streams inline under the line, you can reply inline,
    and **Open discussion** jumps to the full thread.
- **Ask agent** on a file's header asks about all of that file's changes (like GitHub's per-file ask): the
  question and the file's diff go to the agent; the discussion appears at the top of the file in the diff and
  in the document's discussions.
- **Ask now**, **Ask agent** and every inline reply have an agent button: the agent, model, reasoning level and extra
  instructions of that one question (default: the *Diff explanations* preferences over the session the discussion
  runs in; it shows what will run).


## Reviews (stash, then submit)

Collect comments on several passages and send them to an agent together for revision.

> **Example: Send two corrections together.** Select the cache limit and add “Cite the configuration setting” to the review. Add “Include a receipt check” on the checklist. Open **Review (2)**, verify both comments and submit. Inspect each verdict and any resulting file changes.

![A comment on the cache policy line ready to add to the review](guide/images/review.png)

Like a GitHub pull-request review:

1. **Add to review** stashes comments; dashed markers show them in the diff and **Review (n)** in the header counts
   them. Edit or delete them in the review tray; add an overall note.
2. **Submit review** sends all comments to the agent in **one** turn. For each comment it decides **address** (makes
   the change), **reply** (answers or disagrees, no edit) or **skip** (with a reason). Locked files are never edited.
   It runs the agent the tray's agent button shows: by default a new review session on the *Diff explanations*
   preferences (the comments' discussions then go on in it), or the session chosen next to **Submit review**.
3. Each comment becomes a discussion carrying the verdict; the diff shows *addressed / replied / skipped* badges and
   the tray's *Last review* summarises the outcome.

## Committing, pushing, pull requests

Record selected changes in Git, share your branch and request a review.

> **Example: Commit only the policy change.** Open **Diff → Commit…** and tick only `architecture.md`. Enter `Document checkout price confirmation` and commit. Check that unrelated edits remain in the diff. Use **Push** separately when you are ready to publish.

![Commit panel with one file selected and a message describing the change](guide/images/commit.png)

**Commit…** in the Diff header:

1. Tick the changed files to include (all are pre-selected; locked files are excluded).
2. **Draft with agent** writes a commit message from the actual diff of those files; edit it as you like. The agent
   button next to it chooses the agent, model, reasoning level and extra instructions for this draft (default: your
   *Commit messages* preference). A draft started from a chosen session runs in that session's conversation, and a
   different model chosen for the draft applies to that draft only. A different agent cannot continue that
   conversation: the draft runs in a new conversation of that agent, and the chosen session is left unchanged. The
   chips show the agent of the draft now in the box: a draft that fails does not take them over, and they clear after **Commit**.
3. **Commit** — only the ticked files, with your Git identity. Nothing is pushed.
4. **Push** — to `origin` (sets the upstream on the first push). The app never force-pushes; if the remote moved on,
   pull/rebase in the terminal first.
5. **Create pull request** — for GitHub remotes with the `gh` CLI logged in, from the current branch (create a feature
   branch in the terminal first if you are on the default branch).

## Recent work

Reopen recently visited files without having to remember their folder paths.

> **Example: Reopen a checklist.** After reading several documents, choose **Recent** and find `checklist.md`. If two entries share the name, check the folder before opening the release version.

![Recent work with a filter above the list of documents](guide/images/recent.png)

**Recent** lists documents you worked on in **all folders**, newest first (folder name shown when you have several):
where you were, discussions and the last message. Opening an entry switches to that folder and restores the
document, position and open discussion. Filter by text; **hide** entries (history kept, *show hidden* to see them),
or **delete** a document's app history (discussions, versions, position — the file itself is untouched).

## Terminal

Run shell commands in a project folder and inspect the output alongside your files.

> **Example: Check a branch before editing.** Open a terminal in a Git folder and run `git status --short --branch`. The first line identifies the branch. Check any following lines for existing changes before starting your edit.

Real shells in tmux on the server, in as many tabs as you like; new terminals start in the active folder. Closing the
browser only detaches; reattach later and everything is still running, even across server restarts. **tmux
history** shows the server-side scrollback. Tabs whose shell exited show *(exited)*: dismiss them with `×` or
**Clear exited**; closing a live terminal asks first. **Close terminal** ends the tmux session: its shell and
programs get SIGHUP (as when an SSH connection closes) and nothing is left running, except programs started to
outlive the shell (`nohup`, `setsid`). New tabs are named with the lowest free number (close *Terminal 2* and the
next new tab is *Terminal 2* again); double-click a tab to rename it. **▾** next to **+** opens a terminal on one of
the machines of the Machines view instead (an ssh login there, still kept by this server's tmux).

**Keys the browser keeps for itself.** In a normal browser tab, Chrome/Edge/Firefox never pass a few shortcuts to the
page — Ctrl+T, Ctrl+W, Ctrl+N, Ctrl+Tab and similar open/close tabs and windows instead. Three ways to send them:

- **⛶ Full screen** (terminal toolbar): in Chromium-based browsers (Chrome, Edge) full screen also *captures the
  keyboard*, so Ctrl+T, Ctrl+W, Ctrl+N… go straight to the terminal. Press and **hold** Esc to leave full screen.
  Firefox and Safari don't support keyboard capture.
- **Keys ▾**: one-click Ctrl+T/W/N/Q/R/L/J/K, Ctrl+C/D/Z, Ctrl+B (tmux prefix), Esc, Tab, Shift+Tab, arrows,
  PgUp/PgDn, Home/End — also handy on touch keyboards.
- **Ctrl** / **Alt** (sticky): click, then type any key — it is sent with that modifier once (Ctrl, T = Ctrl+T;
  Alt, x = Alt+x).

**Copying text out of the terminal.** A short *Copied N characters* note confirms every copy.

- **Drag** with the mouse (or double-click a word, triple-click a line): tmux selects the text and copies it to
  your clipboard when you release the button. Drag past the top/bottom edge to scroll while selecting.
- **Shift+drag** (Option+drag on macOS): a plain browser selection, independent of tmux — useful inside full-screen
  programs. It is copied on release, and **Ctrl+Shift+C** (⌘C), **Ctrl+C while text is selected**, or the **Copy**
  button copy it again. Without a selection Ctrl+C is the usual interrupt.
- Programs that set the clipboard themselves (vim/neovim with OSC 52, OpenCode, `printf '\e]52;c;…'`) also reach
  your clipboard. They can write it, never read it.
- **tmux history** → **Copy all** copies the whole server-side scrollback; you can also select part of it there.
- On plain `http://` (not localhost) browsers only allow clipboard writes right after a click or key press. If a
  copy is refused, the note offers **Copy now**; the toolbar **Copy** button also re-copies the last terminal copy.

## Repo Insights

Catch up on activity in a GitHub repository over a chosen date range.

> **Example: Catch up on a dependency.** Select a repository and open **Daily**. Pick a day with new entries and read **What's new**. Choose one linked pull request and compare its description with the summary before sharing it.

![Daily summary with new items highlighted and a discussion panel on the right](guide/images/insights.png)

The chart icon in the activity bar. It shows what happened in GitHub repositories over a day, week, month, quarter, year or any dates.

- **Repositories** (left): pytorch/pytorch, vllm, transformers, sglang, flashinfer, cutlass, triton by default; add any `owner/repo`; drag one (or `Alt+↑` / `Alt+↓`) to reorder them.
- Each repository has the tabs **Reports**, **Daily**, **XPU highlights** and **Chat**; reports, daily summaries and highlight days are grouped by year (fold a year you don't need).
- **Summarize**: pick a period (Week, Month, Quarter, Year or *Dates*), the sources (Issues & PRs, Commits, RFCs, XPU highlights), an optional focus preset (*XPU (Intel GPU)*) and free-text focus, and **🆕 new vs** — what counts as new: everything before the period (the default), only the day / week / month / quarter / year before, everything before a date, or from a date on. The report has fixed sections (Highlights, Changes by area, Issues and PRs, RFCs, XPU watch, Trends, Numbers) with links. Progress shows while it runs; a report cut short by a server restart says *Interrupted*: make it again.
- **What's new**: when a daily summary or report has additions, a single section just below its title summarizes them and lists each once with its links. It includes extensions (➕), which don't count toward unread totals. Older daily summaries and reports get the same layout when opened, with a summary by count and name. When comparing reports, each has its own section.
- **Discussing a report**: **Ask about all of it** (or select a part and **Discuss this** → **Start discussion**) opens a discussion with the agent in the panel on the right, with the report (or daily summary, or highlights) as its material. Ticking several reports and **Discuss** opens them together (**Compare them**). **Reference folders** in the header are extra folders on the server the agent reads in every discussion about this repository and in its chats; a new discussion can add its own.
- **Chat** tab: conversations with the agent about the repository's whole Insights data (it reads the daily summaries, reports, highlights and fetched issues / PRs); quick prompts start one (*Summarize this period* for the **Period** chosen, *Top topics, 30 days*, *Open RFCs*); **＋ New chat** starts another.
- **How it is built**: one summary of issues and PRs per UTC day (kept in `summary/<owner>/<repo>/`; days without one are fetched from GitHub in one go and made); periods over two weeks are rolled up week by week (finished weeks are cached in `blocks/`); commits come from the connected checkout (⎇ in PR Review) or an app-owned blobless clone in `repos/`, fetched before each report; RFCs are the RFC repositories' issues/PRs plus issues labelled or titled as RFCs (per repository in ⚙).
- **Unread badge**: a red badge on the Repo Insights icon counts the new things (🆕 / ➕) you haven't marked read yet,
  and each repository in the list shows its own count. **Badge:** at the top of the list chooses what is counted —
  *daily + reports* (the default), *daily* (daily summaries only), *reports*, or *off*; the choice is kept in this
  browser. The counts refresh every minute and as soon as you mark something read.
- **Where an extension started**: a thing marked ➕ is an extension of something seen before, and its *(extends X)* is a
  link — click it to open the daily summary of the day X first appeared, scrolled to the line naming it (marked in
  yellow), with when it was first seen and what it is above; **← Back** returns to what you were reading.
- **New things, read or unread**: 🆕 counts on reports, days, years and categories are the new things not read yet; click a NEW badge in a report or summary to mark it read, or *Mark all read* there. To mark many at once, tick the box of a whole category (Daily, Weekly …), of a year, or *Select all* at the top of the Reports or Daily list (single items too), then **Mark read** (or **Mark unread**).
- **Discuss a whole category or year**: hover a category header (Daily, Weekly …) or a year inside it in the Reports list and click **💬**: all its finished reports open together, with their discussions in the panel on the right (**Compare them**, or *Discuss this* on a selection). Up to 40 reports at once; for a larger category, use a year.
- **Daily** tab: every day's summary; *Make* fills a range now. **XPU highlights** tab: scored items of any dates in two views — **Per day** (like Daily: the days are listed on the left, newest first, and the chosen day's highlights show on the right; items an earlier day already had are marked *seen before*, and *only new each day* hides them — the daily runs' windows overlap) and **All, no duplicates** (each item once with the newest score and "on N days"); *Score now* scores a range.
- **Regenerate** appears beside the open day in **Daily**. It rebuilds that day even if a summary exists. Busy days are processed in smaller batches. Repo Insights checks the links against the day's issues and PRs, retries missing items, and keeps the verified sections if combining them loses links. If coverage still fails, the previous summary stays available.
- **⚙ Settings**: the folder, the model endpoint (OpenAI-compatible; the key is stored in `<state_dir>/insights-secrets.json`, mode 0600, never sent to the browser), which tasks use the endpoint or the app's agent, the highlight threshold, per-repository sources / RFC rules / XPU highlights, and **every day at HH:MM** (UTC+8; off by default): the previous UTC day's summary and highlights, with up to a week caught up after downtime. A daily run that fails is tried again after 30 minutes, 2 hours and 6 hours (then the next day; the settings show why it waits) while the other repositories go on, and what its summary had finished is kept for the next try. Items the model provider's safety filter refuses are left out of the day's summary and listed under *Not summarized*. **Reports when a period ends** — *weekly*, *monthly*, *quarterly*, *yearly* (each off by default): once a week (Mon–Sun), month, quarter or year has ended, its report is made by itself, after the repository's time of day and — when its daily run is on — once the daily summary of the period's last day is in (the report reuses the day summaries). Only the latest finished period is made, once (turning *yearly* on in November makes last year's report at once); a failed one is not retried by itself (make it again with **Summarize**). Daily runs go first, then the reports, one at a time and only with enough GitHub quota; the settings show what is due.
- **Who does each task — the agent**: a task on the model endpoint keeps it (your agent preferences do not move it).
  A task on *the app's agent* has an **agent picker**: what it leaves unset (agent, model, reasoning level, agent
  system, extra instructions) comes from your agent preferences for **Analysis**, and for the work of the schedule
  (daily runs, reports when a period ends, AI Radar's daily fetch) from **Background tasks**, always one agent (an
  agent system chosen for the task is not used there). **Make** (daily summaries) and **Summarize** (a report) have a
  picker too: a choice there is for that run only and runs all of its tasks on the agent. An agent that cannot run is
  refused when you save or start, not later. A summary, a report and a running job show what each task ran with
  (*Made by …*; never a key).

## AI Radar

Discover new papers, models and software releases based on your interests and save items for later.

> **Example: Save a paper for later.** Open **Daily new** and find a paper related to your work. Check the original abstract, star the item and open **Starred** to find it again when preparing your reading list.

The 📡 icon in the activity bar: what is new in AI and deep learning. It fetches papers (arXiv, Hugging Face Daily
Papers), trending Hugging Face models and datasets (Spaces too, if you turn them on), GitHub releases of the main
frameworks and new popular repositories, lab blogs (RSS feeds, or pages whose new posts are watched) and the AI
stories of the Hacker News front page; then the model writes a short **digest of only what is new** for your
interests. A **•** on the icon means a new digest.

- **Sidebar**: the pages (**Reports**, **Daily new**, **Trends**, **Items**, **Starred**, **Chat**, **People** — yours
  only, see below —, **Settings**),
  **Fetch & digest** (fetch every enabled source now, then write today's digest), the schedule, and the **Days**
  fetched — a day with a digest opens it, the others their items.
- **Daily new**: the day's digest, with its topics (🆕 for a topic no earlier digest had; click one for its items).
  **🆕 new vs** says what it was compared with — names already known lose their 🆕. Mark new things read as in Repo
  Insights. **All items** lists the day's items; **Rewrite** writes the digest again from the same items.
- **Items**: every item of a day (‹ › for the day before / after), with a filter box and the kind, source and topic;
  sort by *The digest's picks first* (marked **Top**), *Most upvoted / starred* or *Newest*; *Unread only*, *Show
  "not interested"*, and **Mark shown read**. On each item: **☆** stars it (into the **Starred** reading list), **○**
  / **●** marks it read or unread, **🚫** means not interested (it is hidden, and later digests rank such things
  lower); **💬 Explain** asks the agent about it in the panel on the right.
- **📖 Read** (or a click on a title or a digest's link) opens a read-only copy in the app's reader — a paper as its
  PDF, a post, model card, README or release as text — where you select any part to discuss it with the agent; a pull
  request opens in the PR view. `Ctrl/⌘`-click opens the original page instead.
- **Reports** sum up a week, month, quarter, year or any dates from the daily digests, with an optional focus: the
  technical trends (new, rising, fading, and why), creative ideas, what was genuinely new and what is worth reading in
  full. **Ask about it** or select a part (**Discuss this**) for a discussion in the panel on the right.
- **Trends**: the topics of the digests week by week, as *new*, *rising*, *fading* or *steady*, with when each was
  first and last seen.
- **Chat**: conversations with the agent about everything AI Radar fetched and digested (it reads the items, digests
  and reports, and can open the papers and posts), with quick prompts such as *Trends, 30 days* or *Papers to read*.
- **Settings**: your interests (your stars and "not interested" marks count too); the schedule — **Every day at**
  (07:30 UTC+8, off by default) fetches and writes the day's digest, then, once a period has ended, its report
  (*weekly* and *monthly* on, *quarterly* and *yearly* off); who writes the digests (the model endpoint of Repo
  Insights, or the app's agent, on your agent preferences as in Repo Insights; a new report can choose its own agent, and
  a digest or report shows what made it); the data folder; and the sources — turn each on or off, tune it (arXiv categories, release
  repositories, minimum stars or points …), see its last fetch, fetch it now, remove one you added, or **Add source** (an RSS / Atom feed, or a page of links with the path its posts start with).
- **People** 🔒 (only when you are signed in with GitHub as the account the server's `gh` uses — the same owner as PR
  Review): follow people, not only projects. **+ Person** takes a name, a note and their profiles:
  - **GitHub** (their login, e.g. `ezyang`, or their profile address `https://github.com/ezyang`): their public activity through the app's GitHub login — new repositories, releases of
    their repositories, pull requests and issues they open, repositories they star (nothing of private repositories).
  - **X / Twitter, Facebook, LinkedIn, Bluesky, Mastodon, YouTube, a blog or any other site**: a **feed** (RSS / Atom)
    or a public **page** whose new links are watched (its first fetch only notes what is there). X, Facebook and
    LinkedIn have no public feeds: use a bridge — RSSHub (`https://rsshub.app/twitter/user/<handle>`, or your own
    RSSHub instance) or a nitter instance (`https://<nitter>/<handle>/rss`); **Suggest feed** fills an address from the
    handle for you to edit (Bluesky, Mastodon and YouTube have feeds of their own). A profile without a feed or a page
    is read from its public page instead: **LinkedIn** — the posts and articles its public profile shows (only theirs,
    not the others' posts the page lists); **X** — the public timeline X's embedded timelines use (X often refuses it
    with "too many requests", shown as the profile's error, and tried again at the next fetch); a **blog** or site —
    its new links on the same site (its first read only notes what is there). The profile's row says "read from its
    page". Nothing logs in to these sites and no paid API is used, so **Facebook** and the other sites that show
    nothing to a visitor stay links until you give a feed or a page.
  - **🔍 Find all their profiles** (at the top of the form: type one of their accounts, a GitHub login such as
    `ezyang` or the address of their site or a profile such as `ezyang.com`), or **🔍 Find profiles** next to the
    GitHub login, sets the person up from it. It reads their GitHub profile (found from the links of their site when
    you start from the site) and adds the other profiles *they published themselves*: the website and X account of
    their GitHub profile, its social accounts, and what their own sites link — `rel="me"` links, links to a profile
    with one of their handles (`twitter.com/ezyang`, `linkedin.com/in/ezyang` …) and their blog on the site's domain
    (`blog.ezyang.com`); up to four sites are read. It fills the name and the note (bio, company, location) when they
    are empty, and a feed where the site has one: the site's own RSS / Atom feed, Bluesky, Mastodon, Tumblr, YouTube
    channels, Medium and Reddit. Each added profile says where it was found and how it will be read; Facebook stays a
    link until you give a bridge's feed. Nothing is guessed from the name, and profiles of others the site links (co-authors,
    friends) are left out, so someone who links no profile gets none, and an old homepage can list accounts they no
    longer use. Check the list, remove what you don't want, then **Follow** / **Save**.

  The people are fetched with **Fetch & digest** and the schedule (turn a person off to skip them), or with **⟳ Fetch
  now** on one person / **Fetch all**. Each person has a timeline (newest first: the network, the date, the summary),
  with ☆ / ○ marks, *Unread* and *Starred* filters, **Mark shown read**, each profile's last fetch and error, and
  **💬 Explain** for a discussion with the agent that only you can open. **✨ Summary** (*last 7 / 30 / 90 days*) asks
  the agent, in that same private panel, to summarize what the person did and posted across all their profiles: the
  themes, the notable work with links, what may matter to you, and which profiles are not monitored (so you know what
  the summary leaves out). For their **X** and **Facebook** accounts, which the app can't read without logging in, the
  agent also searches the web for their posts of those days and lists what it finds apart, under *Found by search*,
  each post marked **found by search** with its link, its date and how sure the agent is. Search results can be old,
  incomplete or about someone else, so treat them as leads. This needs an agent with a web search tool (OpenCode's,
  or Codex's live search, which the app turns on for these turns); without one the agent says so. The rest of the
  summary works from the items already fetched, so **⟳ Fetch now** first for the latest. These private discussions
  are answered by a single agent: the agent dropdown next to **💬 Explain** and **✨ Summary** lists no teams or Studio
  workflows, and a team or workflow chosen in the discussion itself is refused with a message (a team's or workflow's
  runs are kept outside the discussion, where they would not be private). A team set for all Wiki chats in **Agent
  preferences** answers your other chats and is skipped here. **Edit** and **Remove** (which deletes their items and
  marks) are on the person's page.

  **Private**: other logins (the access token, other allowed GitHub or Google accounts) see no People page and the
  API refuses them. The people and their posts are not in AI Radar's items, counts, digests, reports or chats, and are
  never sent to the digest model — unless you tick **Include in the daily digests** for a person (off by default; their
  new items then go to the model and into the digests, which every login sees). They are kept in
  `<state dir>/radar-people/` (outside the radar's data folder and any wiki folder) and are left out of the backup
  export, together with the discussions of their posts and the summaries. Restoring a backup keeps the people you
  follow, but these discussions are not restored: they were never in it
  ([Backup and restore](OPERATIONS.md#backup)). Private means hidden in the app: another login can still read these
  files from a terminal (see [Signing in](#signing-in)).

## To-do list

Track follow-up tasks and set dates for upcoming work.

> **Example: Schedule a release check.** Enter `Verify checkout prices on staging`, choose the release date under **Due** and add the task. Search for `checkout` to find it. Mark it complete after comparing the catalog and receipt prices.

![The to-do list with a checkout verification task and due date controls](guide/images/todo.png)

The checklist icon in the activity bar: the new things of Repo Insights and AI Radar you want to follow up, and your
own to-dos. Its red badge counts the to-dos that are overdue.

Every to-do starts with a deadline seven calendar days away, including items added in bulk. Choose another date
under **Due** when adding a manual to-do or editing any to-do. On upgrade, undated items get a week from the
upgrade date; existing dates stay as set. An unfinished item becomes overdue the day after its deadline in your
browser’s time zone. Click **⚠ N overdue** in the top bar to see all overdue items, earliest deadline first,
regardless of current filters. Completing or rescheduling an item for today or later clears it from the count.

- **Adding**: next to every NEW badge in a Repo Insights report or daily summary (also in reports opened together),
  and in an AI Radar digest (daily, or an earlier weekly one) or report, **＋ To-do** adds that new thing to the list
  (with the line it appeared in and where it was seen: each report of several opened together is its own source);
  **＋ All to to-do** in the bar above the text adds every new thing there that is not in the list yet. A new thing is
  in the list once per repository (or once for AI Radar), even if another day or report names it again; its button
  then reads **✓ To-do** (or **✓ Done**) and opens it in the list. Adding a to-do does not mark anything read. **New
  to-do…** at the top of the list adds one of your own. A to-do just added or opened from its button is always shown:
  the filters that would hide it are cleared.
- **Following up**: each to-do has a status (**Open**, **In progress**, **Done** — or tick its box in the list), a
  priority (**High**, **Normal**, **Low**), notes, a due date (past it, an *overdue* badge shows and the to-do goes to
  the top) and a GitHub user it is assigned to *in this list* (their avatar links to their GitHub page; when the server
  is signed in to GitHub, the field suggests logins). That assignee is only yours: GitHub is not told unless you make
  an issue of the to-do. The title and notes are saved when you leave the field, and always before the agent is asked
  or an issue is made; if saving fails, that is not done and an error says so. Choosing another to-do or adding a new
  one also saves first: if that fails, the to-do stays open with what you typed and the error. This browser tab keeps
  unsaved title and note edits across reloads in session storage until saved. Closing the tab discards its draft. (A
  failed change of the status, priority or due date only shows its error: it does not stop the agent or an issue.)
- **Finding**: the sidebar filters the list by status, priority, assignee (or nobody) and where it came from, with
  counts; **⚠ N overdue** at its top shows only the overdue ones (click again for all). Above the list, a search box
  finds to-dos by their title, notes, line, repository, source or assignee, and the order can be the default (overdue,
  then priority, then due date), due date, priority, newest, last changed or title. These, and the widths and folds of
  the To-do list's columns, are remembered apart from Repo Insights'. If the list cannot be loaded, it says so, with
  **Retry**.
- **Open it ↗** goes back to the summary, report or digest the to-do came from, scrolled to the new thing. When that
  was deleted, the to-do says *no longer there* instead (it keeps the line it came from).
- **💬 Ask the agent** starts a discussion in the panel on the right, with the to-do (status, priority, assignee, due
  date, notes, issue) and the whole summary, report or digest it came from as material: by default it asks where it
  stands and what to do next. Each further question is one more discussion there; they are also listed in Agent
  sessions.
- **Create issue…** (only for the server's owner signed in with GitHub, like PR Review): shows what will be published
  before anything is: the repository (by default the to-do's Repo Insights repository), the title, the GitHub
  assignee of the issue (by default the to-do's assignee; empty: nobody) and the text, made from the to-do's line,
  notes, source, priority and due date. Edit any of them (**Preview** shows the text as GitHub will; **Reset from the
  to-do** writes it again), then **Create issue** opens it on GitHub and links it to the to-do. Changing the issue's
  assignee leaves the to-do's own as it is, unless you tick **Also assign the to-do…**. GitHub only assigns people who
  have access to that repository; otherwise the issue is made unassigned and a warning says so. Only one issue is made
  at a time for a to-do: a second **Create issue** meanwhile (another tab, a double click) is refused, and while it is
  being made (*Its issue is being made…*, updated by itself) the to-do cannot be deleted or linked by hand. **Unlink**
  forgets the link (the issue stays on GitHub).
- **When GitHub's answer is lost** (a timeout, an unclear GitHub error, the server stopping half-way — after 10
  minutes a to-do still *being made* counts as this), it is not known whether the issue was made, so it is never made
  again by itself. A matching title alone cannot identify the issue. The to-do shows *Not known whether it
  was made*, with: **Check GitHub** (lists the issues made there since by the server's account, the one with the same
  title marked *same title*, each with **Link this**), **Search it on GitHub ↗**, a box to **Link** any issue's
  address, **Make it again…** (asks first, then opens the form with what was sent last time and **Create it again**)
  and **Forget it** (no issue was made, or none is wanted: **Create issue…** is offered as usual). When GitHub clearly
  refuses (e.g. no access, the repository does not exist), nothing was made and you can simply try again.
- The overdue badge is kept up to date with a small request every minute (the whole list loads only while the To-do
  list shows).
- The to-dos are kept in the app's database (`todos`), so they are in the backup export.

## Keyboard

Look up shortcuts for common actions such as searching a document or saving edits.

> **Example: Compare repeated terms.** In the reader, press **Ctrl+F** (Mac: **⌘F**) and type `checkout`. Press Enter to advance, Shift+Enter to go back and Esc to return to the document at the chosen match.

| Where | Key | Action |
| --- | --- | --- |
| Anywhere (not a terminal / code editor) | Ctrl/⌘+Shift+F | Search the contents of every open folder |
| | Alt+← / Alt+→ | Back / forward (after following a link) |
| Reader | Ctrl/⌘+F | Find in document (again: the browser's own find) |
| Find bar | Enter / Shift+Enter · Esc | Next / previous match · close |
| Any question / reply / comment box | Enter | Send (diff comment box: *Add to review*) |
| | Ctrl/⌘+Enter, Shift+Enter | New line / paragraph |
| | Esc | Close the box (keeps nothing sent) |
| Selection box | Ctrl/⌘+C | Copy the selection |
| Editor | Ctrl/⌘+S · Esc · Tab / Shift+Tab | Save · back to reading · indent / outdent |
| Terminal | Ctrl+T, Ctrl+W, Ctrl+N… | Reserved by the browser: use ⛶ Full screen (Chrome/Edge), **Keys ▾** or sticky **Ctrl** |
| | drag · Shift+drag | Copy via tmux (on release) · browser selection (copied on release) |
| | Ctrl+Shift+C (⌘C) · Ctrl+C with a selection | Copy the selection (Ctrl+C without one interrupts) |
| | Ctrl+V / Ctrl+Shift+V | Paste |
| Diff | click / shift-click / drag | Select one line / a range |

IME composition (e.g. Chinese input) never sends on Enter.

## Mobile

Switch between files, reading and discussions on a phone.

> **Example: Check a policy on your phone.** Choose the file under **Wiki**, then select the cache policy in **Document**. Tap **Ask**, enter your question and send it. Read the answer under **Discussion** and tap **Document** to return to the passage.

![The phone reader with Wiki, Document and Discussion tabs along the bottom](guide/images/mobile.png)

The layout switches to bottom tabs (Wiki · Document · Discussion · Terminal · Chats); with Reviews in the sidebar
and a pull request open they read Reviews · PR #123 · Discussion (n), and each shows its pane full screen. Select text natively and use the
**Ask** / copy buttons in the bar that appears, or **Ask about selection** in the header.
