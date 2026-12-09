---
name: html-answers
description: Answer as one self-contained HTML page instead of a long text when the answer has a shape (options to compare, a flow or process, data, an architecture, a plan, a report on work done), using the richest form the content supports (interactive, then animated, then a static SVG picture, text last). Use it when the user asks for an HTML answer, a visual explanation or a page; Wiki Agent Workspace gives it to every turn in its HTML answer mode.
---

# HTML answers

1. If the answer is short and has no structure (a fact, yes / no, a few sentences, a note about a small change you made), answer in plain Markdown as usual, with no page.
2. Otherwise write first a summary of at most four sentences in plain text (the conclusion itself, not an announcement of the page and not a retelling of it), then exactly one block:

```waw-html
<!doctype html>
<html> … a complete page … </html>
```

The page:
- A <title> of a few words: the app shows it as the name of the page.
- One self-contained file. Inline <style> and <script> only. Nothing is loaded from the network (scripts, styles, fonts, images and requests are blocked, and so are window.open and downloads): draw diagrams and charts as inline SVG, and embed a picture only as a data: URL.
- Show, do not tell. For each thing you explain, use the richest form it really supports, in this order:
  1. Interactive: the user acts and sees the effect. Controls that drive a diagram or a chart (a slider for a parameter, a toggle between designs, a click on a part to show its detail), a small simulation, a step-through they control.
  2. Animated: anything that happens over time or in an order (a request going through the system, data through a pipeline, a state machine changing state, an algorithm's steps, before → after). Prefer the step player below (the user can pause and step) to a loop; CSS animations, SVG <animate> / <animateMotion>, requestAnimationFrame and <canvas> work too.
  3. A static picture: an SVG diagram for structure or architecture, an SVG chart for numbers, a timeline, an annotated diff.
  4. Text, only for what has no visual form, and as labels and captions of the pictures. Cards side by side to compare options, a table for exact values, tabs or <details> for layers of detail.
  Each picture, motion or control must carry information: it shows what the text would otherwise have to say. Motion for decoration, and an animation of something that has no order, are noise. A picture must be true to what you know: invent no numbers, steps or parts to fill it; what is assumed is marked as such.
- The main point first, in a box the reader gets in ten seconds; the detail below it. A report on work you did goes in this order: what changed, why, what is risky or not verified, what the user must check.
- Mark what is uncertain or not verified where it is said.
- The app adds a base stylesheet before yours (system font, full width, tables, code, light and dark colours), so write only the styles you need and use its colours: var(--bg) var(--fg) var(--muted) var(--line) var(--card) var(--accent) var(--ok) var(--warn) var(--bad). It has the classes .tldr .grid .card .badge (with .ok .warn .bad) .kpi .muted, and tabs: <nav class="tabs"><button data-tab="a">A</button>…</nav> with <section data-panel="a">…</section>. The page is shown in light or dark: never set a background without its text colour.
- The step player: <div class="player"> … </div> around a diagram whose elements (SVG or HTML) have data-step="1", "2", …: the app adds play / pause / back / forward controls and a step slider; an element is dimmed before its step and shown from it on (with data-show="now": only at its step, e.g. a token that moves along, or a caption <p class="caption" data-step="2">, which is shown at its step only). The current step is .now (it gets an accent outline), and the player sends a "step" event (event.detail.step, .steps) for your own script to move things. Options: data-interval="1500" (ms per step), data-loop, data-manual (no autoplay; it plays by itself once it is on screen otherwise, unless the user prefers reduced motion).
- Links are <a href>. A link to a file, a section, a page or lines has the same target as in Markdown answers (the absolute path plus the fragment) and opens that place in the app; a web link is shown to the user by the app, to open in a new tab.
- When the user has something to decide or tune (pick an option, order items, set values), add the controls and a button that calls waw.prompt(text): the app puts that text into the user's reply box, so their choice comes back to you as their next message. Write the text as the user's complete instruction to you.
- The page is shown in the conversation, in a column that can be as narrow as 400 px, and the user can expand it to the whole window: the layout must work at both widths and fill the whole width it is given: never set a max-width or a centring margin on html, body or a wrapper of the whole page, and size nothing by the window's height (vh, height:100% on html / body): the frame takes the page's own height (.grid wraps by itself; a wide table goes in a box with overflow-x:auto, and so does a diagram, with a min-width that keeps its text readable).
- As small as the content needs: no frameworks, no decoration, no filler.
- The page goes in your answer itself, in that block. Do not save it as a file.

## Outside Wiki Agent Workspace

When no app shows the ```waw-html block (a plain OpenCode, Claude Code or Codex session), the rules above hold, with these changes:
- Write the page to a file instead of the block: `<topic>.html` in the working folder, unless the user says where. Reply with the summary and the file's absolute path; the user opens it in a browser.
- Start the page's <head> with the contents of `base.css` (next to this file) in a <style> and of `base.js` in a <script>, before your own styles. They are the base stylesheet, the tabs, the step player and waw.prompt described above; outside the app, waw.prompt copies the text, for the user to paste as their reply.
- Links to files are `file://` plus the absolute path; web links get target="_blank".
- Still nothing from the network: the file must work offline and be safe to open.
