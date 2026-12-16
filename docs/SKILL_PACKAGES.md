# Skill packages: the package editor

**Agent Studio → Skill packages** is where you write and review *Skill packages*: a folder with a `SKILL.md`
(YAML frontmatter with `name` and `description`, then a Markdown body) and whatever files the Skill needs next to it
(references, scripts, assets). The editor works on **drafts**. It never writes the folder or archive a draft came
from, and it never runs, renders or fetches anything a package contains.

The server side is [backend/app/skill_packages.py](../backend/app/skill_packages.py), the UI is
[frontend/src/components/SkillPackageEditor.tsx](../frontend/src/components/SkillPackageEditor.tsx). The tests are
[tests/backend/test_skill_packages.py](../tests/backend/test_skill_packages.py) and
[tests/frontend/skills.spec.ts](../tests/frontend/skills.spec.ts). The day-to-day description of the app is in the
[user guide](USER_GUIDE.md); workflows that bind Skills are described in [WORKFLOWS.md](WORKFLOWS.md).

## Contents

- [What a draft is](#what-a-draft-is)
- [Origin, token and snapshot](#origin-token-and-snapshot)
- [The editor](#the-editor)
- [Operations](#operations)
- [Text edits keep the bytes you did not touch](#text-edits-keep-the-bytes-you-did-not-touch)
- [Saving and conflicts](#saving-and-conflicts)
- [Check](#check)
- [Export](#export)
- [Bound Skills](#bound-skills)
- [Publishing a revision](#publishing-a-revision)
- [Limits](#limits)
- [Safety rules](#safety-rules)
- [HTTP API](#http-api)

## What a draft is

A draft is the editor's own copy of one package, kept as raw bytes under `<state dir>/skill-packages/<draft id>/`.
You get one in four ways:

| Action | What it makes |
| --- | --- |
| **+ New** (name, description) | A draft with an empty origin and a first saved version that holds `SKILL.md`. |
| **Import…** with a path | A copy of a package folder, or of a `.zip` archive, on the server. |
| **Import…** with a file | A copy of a `.zip` archive uploaded from your browser. |
| **Create draft** on a bound Skill | A copy of the package an Agent node of a workflow binds (see [Bound Skills](#bound-skills)). |

An import is refused as a whole, with the server's code and message, when the package is not safe to copy. Nothing is
created and the editor stays where it was.

| Code | Reason |
| --- | --- |
| `unsafe_path` | A path is absolute, has `..`, a backslash, a drive letter or a control character, or is longer than 240 bytes. |
| `unsafe_link` | The package contains a symbolic link. Links are never followed. |
| `path_collision` | Two paths differ only by case, a path is both a file and a folder, or a name appears twice in an archive. |
| `unsupported_entry` | Not a readable archive, an encrypted entry, a special file, or an archive without one package root. |
| `package_too_large` | More files or bytes than the [limits](#limits) allow. |
| `import_not_found` | The path is not absolute, or there is no such folder or archive. |

The name of the imported folder (or the single top-level folder of an archive) becomes the package root. An archive
that does not record Unix modes is imported with every file not executable, and the draft's origin carries a note
that says so.

## Origin, token and snapshot

The strip under the editor's title always shows three identities and the number of unsaved operations.

| Read-out | Meaning | Changes when |
| --- | --- | --- |
| **origin** | The identity of the tree the draft was made from (an empty tree for New). Every diff is against it. | Never. |
| **draft token** | The generation of the draft. A save must name the current token. | Every save that changes something. |
| **saved snapshot** | The identity of the saved version you are working on. | Every save that changes something. |
| **unsaved changes: n operations** | Your [operations](#operations) that are not saved yet. | You edit, undo or save. |

An identity is a SHA-256 over the package root name and the sorted list of (path, byte length, content SHA-256,
executable flag). Two packages with the same identity have the same files, byte for byte, with the same modes.
A Check result and an export belong to one snapshot identity, never to "the draft".

## The editor

The view has three panes.

- **Files** (left): every file of the working tree with its marks: `A` added, `M` modified, `R` renamed (an added
  file whose content is that of a removed one), `x` executable, `bin` binary. Files of the origin that are gone are
  listed struck through with `D` and a **Restore** button. **+ File** adds a file (empty, or an upload), **Root…**
  renames the package root.
- **Source** (middle): the selected file. Text is edited in place. A binary file (one with a NUL byte or invalid
  UTF-8, or larger than 2 MB) is not shown as text: you see its size, its SHA-256, its first bytes in hex and the
  line "binary – preserved byte for byte". It can still be replaced by an upload, moved, removed, and its executable
  flag can be changed. The file's bar has the **executable** box, **Move…**, **Replace…**, **Restore** and **Remove**.
- **Tabs** (right):
  - **Preview**: the selected Markdown file through the app's sanitising renderer, made inert (see
    [Safety rules](#safety-rules)); the frontmatter of `SKILL.md` as a table.
  - **Diff**: the working tree against the origin, per file, with line hunks for text.
  - **Diagnostics**: what the server finds in the working tree; a click on a place selects it in the source.
  - **Review**: the unsaved operations (each can be taken back), the **Metadata** block (editable: it is the
    frontmatter of `SKILL.md`, changed in the source), the **Host information** block (read-only: origin kind, path
    and transport, identities, host, limits; none of it is a file of the package) and the saved versions.
  - **Export**: the Check result of the saved snapshot and, when it passed, the export form.

Header buttons: **Save**, **Undo** (the last unsaved operation), **Check**, **Reopen** (the saved version again),
**Return to workflow** (for a draft made from a bound Skill) and **Close**.

**Private material.** Files that look like credentials, history or traces (`.env`, `*.pem`, `*.key`, `id_rsa*`,
`credentials*`, `*.trace`, `*.har`, anything under `.git/`, `.ssh/`, `.aws/`, …) are named in a banner above the
panes with the severity the server gives them. The banner blocks nothing by itself: you decide whether the file
belongs to the Skill.

**Unsaved changes.** Opening another draft, making or importing one, Reopen, Return and Close ask first when
operations are unsaved: **Save**, **Discard** or **Cancel**, in a dialog of the app. The browser asks as well before
the page is closed or reloaded. If the view is left some other way, the operations stay in the page's memory, the
list marks the draft `unsaved`, and they are back when the draft is opened again.

## Operations

Between two saves the working tree is yours: a list of operations against the saved snapshot, kept in the browser.
The server applies the list in memory to show the tree, the diff and the diagnostics
(`POST …/working`, which writes nothing) and applies it for real only on Save.

| Operation | Made by | Fields |
| --- | --- | --- |
| `edit` | Typing in the source | `path`, `edits`: byte ranges `start`, `end`, `expected`, `replacement` |
| `create` | **+ File**, or an upload under a new path | `path`, `content` or `contentBase64`, `executable` |
| `replace` | **Replace…** (upload) | `path`, `contentBase64` |
| `rename` | **Move…** | `from`, `to` |
| `remove` | **Remove** | `path` |
| `mode` | The **executable** box | `path`, `executable` |
| `restore` | **Restore** | `path` (the origin's file again, removed or changed) |
| `root` | **Root…** | `name` |

An operation the server refuses (`unsafe_path`, `path_collision`, `no_such_file`, `edit_stale`, `package_too_large`,
…) is shown with its code and message and is not added to the list.

**Move and Remove show what they break first.** Before either is applied, the editor asks the server for the working
tree with and without the operation and lists the references in the package's Markdown files that would point at
nothing afterwards (file, line, column, target). Nothing is rewritten for you; you confirm or cancel.

**Undo** takes the last operation back; the Review tab can take back any one of them (the server refuses it if a
later operation needs it).

## Text edits keep the bytes you did not touch

The source box shows CRLF line endings as plain line breaks, but it never sends the whole file back. For each edited
file the editor keeps the text as saved and derives **one** `edit` operation from it and what you typed:

1. The lines you did not change are skipped; inside a changed line, the unchanged start and end are skipped too.
2. Each remaining range is sent as UTF-8 byte offsets into the saved file, with the bytes expected there and the
   replacement. The server refuses a range that does not match (`edit_stale`), overlaps another, or cuts a
   character.
3. A line break you type gets the file's dominant line ending: CRLF when the file has more CRLF than bare LF,
   otherwise LF. A line ending you did not touch is never rewritten, so a file with mixed endings keeps them.

Typing on in the same file replaces that file's trailing `edit` operation instead of adding one. A no-op (you typed
the saved text back) removes it.

## Saving and conflicts

**Save** sends the draft token and the operations. The server writes the new blobs and the snapshot first and then
switches the draft with one rename, so a reader sees the complete old or the complete new version.

If the draft was saved from somewhere else in the meantime (another tab, another device), the save is refused with
`draft_conflict` and nothing is written. The editor keeps your text and your operations exactly as they are and shows
a bar with two ways on:

- **Reload (discard mine)** loads the newer saved version and drops your unsaved operations.
- **Save as separate draft** makes a new draft with the same origin whose saved version is the snapshot you were
  working on plus your operations, and opens it. The first draft stays as it was saved elsewhere.

## Check

**Check** examines the saved snapshot. It is disabled, with the hint "save first", while operations are unsaved. The
result is stored with the snapshot identity. Errors block the export; warnings (unknown frontmatter keys, a long
body, private material) do not.

A snapshot passes when the package root is a portable Skill name (1–64 lowercase letters, digits and single hyphens),
`SKILL.md` exists, is UTF-8 text and starts with valid YAML frontmatter, `name` is valid and equals the package root,
`description` has 1–1024 characters, the optional keys have the right type, and every local link of `SKILL.md` names
a file of the package and stays inside it. A draft that fails can still be edited and saved.

### Host tests (not offered)

The Export tab also shows the order this host supports: **check → host test → publish → approve → adopt**. The host
test step is struck through, because this host offers no candidate-release host tests. It has no approved
candidate release of the draft and no isolated runner to run one before publication
(`backend/app/skill_verification.py`). **Run host test…** asks anyway and shows the refusal
(`VERIFICATION_UNAVAILABLE`), which names what is missing. Asking writes nothing: no release, revision, run, check or
file. Opening a package, a draft or a bound Skill, checks its bytes against the identity its binding pins. It does
not run the package, and it does not show which package an invocation loaded; a run's invocation record does.

## Export

Export is offered only for a saved snapshot whose stored Check passed. The Export tab lists exactly the files that
will be written (path, bytes, SHA-256, executable) and takes a format and a target.

| Format | Target | Result |
| --- | --- | --- |
| `directory` | An absolute path of an existing folder on the server | The new folder `<target>/<package root>` |
| `zip` | An absolute path of a file that does not exist yet | That archive, with the package root as its top folder |

**Download .zip** gives the same archive to the browser. The server reads the export back and compares its identity
with the snapshot before it gets its final name. Its refusals are shown as they come:

| Code | Reason |
| --- | --- |
| `not_checked` | The snapshot has no stored Check. |
| `check_failed` | The stored Check has errors. |
| `target_exists` | The target exists, or is the draft's own origin. Nothing is overwritten, ever. |
| `bad_target` | The target is not absolute, its parent folder does not exist, or it is inside the editor's storage. |
| `export_lossy` | The target file system cannot keep the bytes or executable flags; export a `.zip` instead. |
| `export_failed` | The target could not be written. |

## Bound Skills

An Agent node of a workflow binds one Skill. Opened from that node, the editor shows it **read-only**:

- The **Binding** block: host, workflow, revision, node path, graph schema, registry release, handler, role, Skill
  reference, digest, outcomes and what follows each, the contract as you are authorised to see it, and the source
  access state. It is what the workflow host resolved; it is not part of the package and cannot be edited.
- The **Package** block: the files of the bound package, readable, not editable.

When the source access is `denied` or `unavailable`, or the host returns no package, the state is shown and nothing
else: no file list, no content, no Create draft.

**Create draft** copies the package into a draft of your own, naming the binding and the digest you were shown; the
host refuses it if the binding has changed. The workflow keeps the Skill it has: a draft is never bound to anything.
**Return to workflow** goes back to the workflow the Skill was opened from, from the read-only view and from the
draft made from it.

## Publishing a revision

A draft made from the bound Skill of a native (schema 3 / 4) Agent node can be published as the next revision of
that Skill: **Publish revision** under the Skill in the component library, after a successful Check of the saved
snapshot. The host stores exactly the checked bytes, names them `<skill>@<n>` and registers the release that binds
the node's role to it. Publishing changes no workflow: a caller gets the new revision only when it is adopted
there, also in the component library. See [the component library](WORKFLOWS.md#the-component-library). Any other
draft has no Skill and role to be published for; export it instead.

## Limits

Configured in the `[skill_packages]` table of the configuration file (see [CONFIGURATION.md](CONFIGURATION.md) for
where that file is):

| Key | Default | Meaning |
| --- | --- | --- |
| `max_files` | 2000 | The largest number of files of one package (import, archive and working tree). |
| `max_bytes` | 52428800 (50 MB) | The largest total size of one package, and of an uploaded archive. |

```toml
[skill_packages]
max_files = 2000
max_bytes = 52428800
```

The limits in force are shown in the Host information block. Other fixed limits: a path has at most 240 bytes, a file
larger than 2 MB is treated as binary, and one request carries at most 5000 operations.

## Safety rules

- **The original is never written.** An import copies; an export refuses an existing target and the draft's origin.
- **Files are bytes.** Nothing decodes and re-encodes a file, converts line endings or changes a mode unless you made
  that operation. Binary files and files you did not edit are byte-identical in the export.
- **Nothing in a package is executed.** Scripts are text or bytes to the editor. Check reads; it does not run.
- **Nothing is fetched.** The preview loads no image, frame, stylesheet or font. An image, local or remote, is shown
  as a line of text with its target. HTML in the source is shown as text. A remote link is a plain link with
  `rel="noreferrer noopener"` that opens only when you follow it; a link to a file of the package selects that file;
  any other link is inert text.
- **No links, no paths out.** Symbolic links, absolute paths and `..` are refused on import and in every operation.
- **Private material is flagged, not hidden.** You see it before you export it.
- **Bound Skills are read-only**, and a source you may not read is not shown.

## HTTP API

Under `/api/v1/skill-packages`. Errors are `{"error": {"code", "message", "details"}}`. Reading needs the session;
everything that writes also needs the CSRF header.

| Method and path | Body or query | Returns |
| --- | --- | --- |
| `GET /drafts` | | `drafts` (id, name, createdAt, savedAt, token, snapshot, files, origin, changed), `host`, `limits` |
| `POST /drafts` | `kind`: `new` (`name`, `description`), `import` (`path`), `archive` (`name`, `base64`), `bound` (`host`, `workflow`, `revision`, `nodePath`, `digest`) | 201, the draft |
| `GET /drafts/{id}` | | The draft: summary, `tree`, `originTree`, `diff`, `diagnostics`, `references`, `check`, `snapshots` |
| `DELETE /drafts/{id}` | | `deleted` |
| `GET /drafts/{id}/file` | `path`, `snapshot` or `origin=true` | `path`, `bytes`, `sha256`, `executable`, `binary`, `text`, `hex` |
| `POST /drafts/{id}/working` | `base`, `ops`, `file` | `base`, `head`, `token`, `stale`, `tree`, `diff`, `diagnostics`, `references`, `dirty`, `file`; writes nothing |
| `POST /drafts/{id}/save` | `token`, `ops` | The draft and `unchanged`; 409 `draft_conflict` with `token`, `snapshot`, `savedAt` |
| `POST /drafts/{id}/fork` | `base`, `ops` | 201, the new draft (same origin, `origin.forkedFrom`) |
| `POST /drafts/{id}/check` | `snapshot` | `snapshot`, `identity`, `checkedAt`, `ok`, `errors`, `warnings`, `files`, `current` |
| `GET /drafts/{id}/verification` | — | the host's order of test and publication: `order[]` (`step`: check, host test, publish, approve, adopt; `offered`, `done`, `reason`), `available` (false: this host offers no candidate-release host tests), `missing[]`, `reason`, `opening` (opening a package is not verifying an invocation) |
| `POST /drafts/{id}/verification` | — | 409 `VERIFICATION_UNAVAILABLE` with `missing[]` and `order[]`; nothing is written |
| `POST /drafts/{id}/export` | `snapshot`, `format`, `target` | `snapshot`, `identity`, `format`, `target`, `files` |
| `GET /drafts/{id}/archive` | `snapshot` | The checked snapshot as a `.zip` download |
| `GET /bound` | `host`, `workflow`, `revision`, `path` (node path joined with `/`) | `binding`, `package` (or null), `diagnostics` |
| `GET /bound/file` | the same, and `file` | The same shape as `GET /drafts/{id}/file` |

In the UI a draft is the selection `skp:<draft id>` in Agent Studio → Skill packages, and a bound Skill is
`skp:bound:<base64url of {"host", "workflow", "revision", "nodePath", "returnTo"}>`. Another part of the app opens
either one with the window event `waw:open-skill-package` (detail `{id}`); `boundSkillId()` in the editor's module
builds the second form.
