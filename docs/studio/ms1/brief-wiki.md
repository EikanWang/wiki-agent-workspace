# Author brief A: evidence review (store `author-wiki`)

This brief is for the independent author of trial A (U02, handoff `docs/Author_Trial.md`, Trial A). Build
everything with the Agent Studio controls, starting from a new, empty project. You may type inputs, typed values,
predicates, instructions and thresholds in the inspector and the component editors.

You may not:

- import a graph or paste a program
- call the API or use the command line
- edit a source file
- ask the implementer for help

## The question

Determine whether release **R2** supports Windows and whether its CI verification is established. Answer with a
document in which every factual sentence cites a current source revision. Any question that cannot be answered
must be listed as unresolved.

## What you have

- **The store `author-wiki`.** It has the same catalog as every store: `core` and every capability pack of the
  build. This trial needs `core` and `wiki`; you choose what to use. These packs contain types, the
  read-only source tools `wiki.read@1` and `wiki.search@1`, the trusted gate tasks (Open, Assess, Project, Collect,
  Decide), an End that renders sealed evidence, an Approval Wait and the local test provider
  `provider.wiki-double@1`. Nothing in the store is a graph or a role.
- **The project's source collection.** The operator loads it after you create the project. Two local documents:
  the release summary (`E12`) and the R1 CI log (`E13`). The observer may append new revisions during the trial.
  Runs only read the collection.

## What to build

1. **Four roles as Agents:** Researcher, Checker, Writer and Reviewer. Give each one a Model, its own Skill (the
   Skill's front matter sets what the test provider does for that role) and only the tools it needs, through a
   Policy. A tool that a role's Policy does not allow must fail with `access_denied`.
2. **A workflow that runs the roles in a bounded Loop.** It searches and reads sources, assesses each source,
   writes claims that cite source revisions, reviews them, and stops at a review gate (a breakpoint or an
   Approval Wait) before the final answer.
3. **Two feedback paths:**
   - wording problems go back to the Writer only
   - evidence problems go back to research
4. **Termination limits.** A Loop limit and an activation budget. Name the result you return when the limit is
   reached.
5. **An End** that releases the document with explicit gaps.

## Scenarios run by the observer

| ID | Scenario |
|---|---|
| W-A | Correction. The summary and an R2 CI log are appended just before final review. |
| W-B | A wording-only defect, then a mixed defect. |
| W-C | Withheld CI log with unchanged searches, and an empty-coverage variant. |
| W-D | A missing verdict, a borrowed read, an old approval and a forbidden source. |
| W-E | Repeat limit lowered to one. |

For each scenario, explain from the debugger why the Writer did or did not run, which claim cites which revision,
and which binding or limit you changed.

## Also show (cross-cutting, `docs/Author_Trial.md`)

- Reuse one child workflow at two call sites and change a binding at one site only.
- Break at one call inside outer Round 2, fail an assertion after commit, then continue.
- Fork a recorded Round with a changed value.
- Read usage per attempt.
- Create a Model, Tool, Policy, Skill, Data type, Agent and Workflow, and reopen each one.

Some of the cross-cutting controls are not in this candidate: conversion of a leaf to a child workflow, adoption
previews, and step into, over and out. See `receipts/known-gaps.md`. Record where you could not proceed.
