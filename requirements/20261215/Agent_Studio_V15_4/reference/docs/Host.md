# Run an exported project from Node.js

The [command-line runner](../runner.cjs) uses the same validator, expression evaluator and scheduler as the workbench. A host can supply a single leaf's outputs while the graph continues to control routing, invocation and debugging.

Use Node.js 20 or newer. From the directory containing `runner.cjs`, run an exported project or a supplied example. One JSON document goes to standard output. Use fresh filenames for redirected traces.

```sh
node runner.cjs examples/eligibility.json > local-run.json
node --test tests/runner.test.cjs
```

The example returns Recruit with local and regional counts of 5 and 7. Inspect `project`, `events`, `current`, `status`, `quality`, `reason` and `result`. Exit code 0 requires both completion and passed checks. A pause, wait, failure, failed check or host error yields a nonzero exit code. A setup failure includes `hostError` and may have no project.

## Replace a Skill implementation without changing the graph

In a copy of the eligibility project, set the roster Skill to **Agent handoff**, keep the same parameters and outputs, and enter the instruction “Return the total people and the nonnegative shortfall.” Export the project as `handoff.json`. Alternatively, generate that exact edit once with the following command.

```sh
node -e "const p=require('./examples/eligibility.json');Object.assign(p.skills.totals,{mode:'handoff',instructions:'Return the total people and the nonnegative shortfall.',outputs:{people:'',remaining:''}});require('node:fs').writeFileSync('handoff.json',JSON.stringify(p),{flag:'wx'})"
node runner.cjs handoff.json
```

With no adapter, expect a waiting trace and exit code 1. The pending `request` has an ID, Agent ID, Skill ID, role, instructions, named inputs and a list of output names. In the first invocation the inputs are staff 4, reserve 1 and required 6.

For a local demonstration, save the following as `roster.cjs`. It needs no credentials or external services.

```js
module.exports = async function roster(request) {
  if (request.agent !== 'coordinator' || request.skill !== 'totals') {
    throw Error('Unexpected binding');
  }
  const {staff, reserve, required} = request.inputs;
  const people = staff + reserve;
  return {people, remaining: Math.max(0, required - people)};
};
```

```sh
node runner.cjs handoff.json --adapter ./roster.cjs > host-run.json
```

Expect the same final decision and counts as the local run. The two invocations use separate request IDs and different reserve values. Compare the bound inputs and returned outputs. Event numbers differ because the host records the waits.

## Host contract and limits

- Select a trusted CommonJS file explicitly with `--adapter`. The runner never uses an adapter path from project data. It performs no network calls. The module runs with ordinary Node.js process privileges. Treat project instructions as data and authorize each binding inside the adapter.
- The function receives a copy of one request. Return a JSON object with exactly the requested output names, synchronously or through a Promise. The runner echoes the pending ID to the engine. A thrown error or rejected Promise signals failure and allows the configured retries. An invalid response stops with a pending request and a host error. The host owns timeouts and idempotency for external work.
- Reserve standard output for the trace. The runner directs ordinary console diagnostics to standard error. Keep secrets out of projects, requests, results and logs. The trace contains the complete project and event payloads.
- The CLI stops on human approval, a breakpoint or a failed assertion. A Skill adapter cannot answer those controls through the response API. The JSON trace is a record of one process. Start a new run to try a new adapter. Use the live workbench for interactive step and resume.
