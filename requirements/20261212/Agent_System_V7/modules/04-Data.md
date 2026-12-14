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
