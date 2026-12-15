# Verification record · 14 December 2026

**Scope** — Agent Studio V14, browser prototype and reference package. These results do not establish production acceptance.

## Reproducible local checks

| Command at package root | Observed result |
|---|---|
| `node --test tests/*.test.cjs` | 80 passed, 0 failed, 0 skipped. Node.js 24.24.0. |
| `node runner.cjs examples/eligibility.json` | Completed. Recruit, localCount 5, regionalCount 7. |
| `python3 -B build.py` | Rebuilt the four JSON projects and the self-contained HTML. The HTML matched the private deployment source byte for byte. |
| `python3 -B baseline/checks/verify_handoff.py` | 16 baseline checks passed with Python 3.12.16. These cover only the earlier distribution. |

The inherited archive had SHA-256 `38fd7dc1e727880d20a8d0e30fff941c4f70ec29fd7e7e25a41b6347998aef27`. Its extracted contents were compared to the originals. The top-level checksum list covers all payload files except itself.

## Observed in a desktop browser during development

- **Blank project.** Authored the 17 example in the editor, entered a converted child through the breakpoint, added another step, captured the failed check at 63 and restored 53 by editing one return binding. The second operation still computed 63. Reopening the earlier run preserved its own result.
- **Manual handoff.** Replaced the second computation with an Agent handoff. Supplied the named string value `"fifty-three"` in the response dialog. The child step recorded the text while the original wired return stayed numeric.
- **Repeated Agent.** In Batch processing, the second site in Round 2 paused with five items. The inspector showed the output changing from seven in Round 1 to three in Round 2.
- **Approval and nested execution.** Built an approval from a blank project, rejected it, added a Single Agent on the affirmative path and approved the next run. Opened the carton example, inspected the nested occurrence R2.2 and returned to the original project's two runs within the same tab.

The browser checks were interactive, on a local preview. The automated suite targets the shared authoring, expression, execution and adapter modules. It does not automate the full browser or establish compatibility with every device. Two explicit regressions cover the three-run story and Round-scoped conversion.

## Open evidence

No live LLM, external Wiki, GPU measurement, production permission boundary, real concurrent execution, fault-tolerant backend, multi-user session or migration from the local project format was certified. Adapter tests use deterministic responses. The product team must gather the evidence defined in [Unified Product](Unified_Product.md) and [the inherited acceptance plan](../baseline/V13/acceptance/Plan.md).
