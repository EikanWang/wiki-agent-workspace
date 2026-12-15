#!/usr/bin/env node
'use strict';
// The command line owns the adapter path. The graph supplies only data.
const fs = require('node:fs');
const path = require('node:path');
const {Console} = require('node:console');
require('./app/expr.js');
const Flow = require('./app/flow.js');

function loadAdapter(file) {
  const resolved = fs.realpathSync(path.resolve(file));
  if (!/\.(cjs|js)$/.test(resolved) || !fs.statSync(resolved).isFile()) {
    throw Error('Expected a trusted local .cjs or .js adapter file.');
  }
  const fn = require(resolved);
  if (typeof fn !== 'function') throw Error('The adapter must export one function.');
  return fn;
}

async function main(argv) {
  let run, problem;
  // A never-resolving Promise alone does not keep Node alive.
  const idle = () => {
    process.exitCode = 1;
    process.stdout.write(JSON.stringify({...run,hostError:'Adapter stopped without a reply.'}) + '\n');
  };
  process.once('beforeExit', idle);
  // Reserve stdout for one JSON document, including when an adapter uses console.log.
  global.console = new Console(process.stderr, process.stderr);
  try {
    const [file, flag, adapterPath] = argv;
    if (!file || file.startsWith('--') ||
        !(argv.length === 1 || (argv.length === 3 && flag === '--adapter' && adapterPath))) {
      throw Error('Usage: node runner.cjs PROJECT.json [--adapter TRUSTED.cjs]');
    }
    const project = JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/, ''));
    run = Flow.start(project);
    Flow.move(run, 'run');
    let adapter;
    const sent = new Set();
    while (adapterPath && run.status === 'waiting' && run.request) {
      const {id} = run.request;
      if (sent.has(id)) throw Error('The adapter request is still pending.');
      sent.add(id);
      adapter ??= loadAdapter(adapterPath);
      let reply;
      try {
        const outputs = await adapter(structuredClone(run.request));
        reply = {id, outputs};
      } catch {
        // Only an explicit adapter failure should spend the node's retry budget.
        reply = {id, error:'The host adapter reported failure.'};
      }
      Flow.move(run, 'run', reply);
    }
  } catch (error) {
    problem = error.message || 'Unable to execute the project.';
  }
  process.off('beforeExit', idle);
  const trace = run || {project:null,events:[],current:null,result:null,
                        status:'failed',quality:'failed',reason:problem};
  if (problem) trace.hostError = problem;
  const ok = !problem && trace.status === 'completed' && trace.quality === 'passed';
  process.exitCode = ok ? 0 : 1;
  process.stdout.write(JSON.stringify(trace) + '\n');
}
main(process.argv.slice(2));
