# 04 · Data Node Editor

Every visible data node opens an editor. The selected object and current authority determine what can change. A structure, a measured result and a downstream mapping have different owners. Use [Shared](../contracts/Shared.md) and the [profile project](../fixtures/profile/README.md) as the first implementation target.

## Four editing contexts

| Selected object | Allowed author action | Durable effect |
|---|---|---|
| Schema draft | Add, nest, move, rename, deprecate and type fields. Set units, required status, constraints and permitted extension locations. | New type revision on explicit save and adoption. Show affected producers and consumers. |
| Input or example | Enter a value, append an item, attach a document or import a structured example. | Versioned input or sample. A new run can bind the selected version. |
| Measured, generated or reviewed output | Inspect the original. Choose **Create simulation copy** or submit a correction with a reason. | Separate value and provenance. A correction needs fresh checks. A simulation is ineligible for live validation or publication. |
| Consumer mapping | Select field IDs, item IDs or allowed paths per input. Preview actual projected values. | A new caller binding on commit. Other consumers keep their own selections. |

An operator correcting bad evidence submits a replacement to the authorized producer. That operation invalidates affected current approvals per Wiki §5. Historical snapshots remain available under current access controls. A simulation never invalidates the source observation.

## Views in one inspector

- **Structure.** Use a nested field tree and property panel. Every field has a stable ID, display label, type, cardinality, required or optional status, nullable flag, constraints and visibility. Units apply to measured numbers. Preview schema changes against saved examples. A new field does not make an existing producer capable of supplying it.
- **Values.** Choose the editor from the type table. Show source, mode, version and invalid cells inline. Support table paste, insert and remove for editable collections, search and sorting without changing item identities. Validate a batch before committing it. Provide a raw structured view backed by the same draft. Keep invalid text for repair and prevent a partial structured update.
- **Mapping.** Display independent selections per consumer. Show actual projected values, field count and any unit, missing-port or permission error. The preview and dispatch use the same server-side projection. An input cannot silently acquire a field when a source or collection grows.
- **History.** Compare two revisions or iterations by stable ID. Show added, removed and changed values, type changes and origin. Offer a new simulated run with selected overrides. Keep output edits separate from the run input. To inject an intermediate result use an allowed fixture adapter at that producer.
- **Lineage.** Show authorized upstream operations, input versions, producer path and downstream use, including child boundary mappings. Hide private values and restricted relationship metadata.

## Type-directed editors

| Type | Authoring control | Key rule |
|---|---|---|
| Scalar | Numeric box with unit, Boolean, text or enum selector | Zero, false, null and absence retain distinct meanings. |
| Record | Field tree or property form | Fixed fields have stable IDs. Nest records where the corresponding type permits them. |
| Collection | Typed rows with a unique item key, filters and a detail view | Bind by key. Sorting, insertion or pagination cannot change the selected identity. |
| Map | Key, declared value type and value | Permit dynamic keys only within a declared extension field. Reject duplicate keys. |
| Document | Text, Markdown or code editor with safe preview | Keep source bytes, language or media type and version. Treat prose and code as data. |
| Artifact | Authorized picker, metadata and bounded preview for traces, images, PDFs or binary files | Bind an immutable reference and digest. Check read access at use. Fetch content only when requested and authorized. |

Combine types in one object. A KernelProfile can hold one latency, a counter collection, an extension map, a Markdown analysis and a trace reference. A collection can grow without changing the number of logical nodes. A typed field is a schema change. An additional row in a declared collection is a value change. A new measurement creates another immutable data version.

## Graph presentation and permissions

Collapsed shows a name, type and permitted summary. Expanded shows pinned fields and draggable output handles. Full Editor exposes the five views. Pinning changes layout. Connecting an exposed field creates a checked projection under the consumer's binding or a visible registered projection task. Collection order is never an address.

Use explicit allowed fields. A consumer that truly needs every row must opt into a declared collection with a fixed item schema, finite item and byte limits, and authorized visibility for each row. Fail a required overflow with a size diagnostic. Apply no silent truncation. A consumer may request a registered page or summary explicitly. Never treat a new field, document attachment or unknown key as automatically authorized model input.

Changing type, required status, unit, allowed values or visibility triggers compatibility preview. An incompatible consumer remains pinned until repaired. If an optional selected item is absent, omit it and report the absence in the authorized inspector. If required, fail validation before the call. A required port bound to an inaccessible value fails closed. An actual role or scope denial must not be disguised as an empty collection.

**Verify** [DAT-01 through DAT-08](../acceptance/Product.md), CAN-08 to CAN-11 in [Native](../contracts/Native.md) and the profile fixture. Use the real assembled input, not the displayed count, as evidence.

## Editing and dispatch boundaries

Use one versioned draft for the form, table and raw views. Track a base generation and stable field IDs. A raw edit that cannot round-trip through the typed model stays in the draft with diagnostics. Do not discard an unknown field, substitute a default for explicit null or commit a valid prefix of a failed paste. A concurrent save from another inspector returns a conflict without erasing either source. A schema, sample or mapping change has its own owner and new revision. Preview the changes together before adoption.

The preview identifies the source version, type revision, consumer site, projected field or item IDs in selection order, projection revision and active policy. Before dispatch, reload the exact run pins, validate permissions and resolve the input snapshot once. A newer compatible source never replaces that snapshot. A permission change invalidates the preview and clears inaccessible cached cells. A denied value cannot leak through an alias, exported layout, default, child outcome, collection count or error message.

Validate the full producer record inside its trusted boundary, then apply the consumer's authorized projection in mapping order. Check unit constraints by item ID as well as by type. An invalid unselected measurement can invalidate the record. A valid private field can be omitted from the projected view without granting its reader access to the full record. An explicitly requested field denied by policy blocks that binding. Use the [profile validation cases](../fixtures/profile/README.md) in preview and at dispatch.

For DAT-07 use a separate sample of 100 authorized Counter rows with distinct keys. Keep the published profile fixtures intact. Select one key, reorder the table and bind its value to a second consumer. Assert that the source collection and original consumer projection remain unchanged. Only the new binding alters executable identity. Repeat with a missing key, a denied field and a stale draft save.

## Optional input and evolving data checks

Bind an optional numeric field with default 7. Exercise the same binding in the editor preview, at dispatch and in the recorded input inspector.

| Observation | Expected behavior |
|---|---|
| The field is absent from a completed, authorized record | Resolve 7 once. Show the default and its contract revision as the origin. |
| The field is present with value 0 | Preserve 0 and its source version. |
| The field contains explicit null | Preserve null for a nullable field. Reject a non-nullable binding. |
| The bound producer is still running | Show pending. Wait for the selected producer before freezing this input. |
| Access to a required projection is denied | Block the read. Never show 7 as a substitute or reveal concealed field names. |
| A new field appears after the consumer binding was saved | Keep the existing projection until reviewed adoption. Replay retains its original field IDs and versions. |

Repeat the absent and zero cases after converting the consumer to a Workflow Agent. Inspect the parent and Step 1 to confirm they use the same effective value and the recorded origin crosses the boundary.

## Inspection mode

Open a recorded value by version, including a prior iteration's input. Use [the shared selection](08-Inspection.md) to walk producer, consumer, parent call and feedback connections. An edit can only open a separate draft or simulation. Never change the selected historical observation.

## V13.0 integration | Editable data

Expose field-level evolution in the right inspector. Require projections for cross-scope reads. Show immutable versions plus carry, derivation and consumer links at the selected commit.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 implements editable data definitions, typed projections, immutable values and artifact storage using the project database and private file roots.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Preserve stable port IDs and explicit mappings across conversion. Seal named outputs once and preserve missing, null and projected values.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
