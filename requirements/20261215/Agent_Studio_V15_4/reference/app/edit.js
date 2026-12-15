/* Pure draft transformations. Run snapshots and undo history belong to the caller. */
(() => {
  'use strict';
  const own = Object.hasOwn;
  const copy = value => structuredClone(value);
  const fail = message => { throw Error(message); };
  function identifier(key) {
    if (typeof key !== 'string' || !/^[A-Za-z_][A-Za-z_0-9]*$/.test(key) ||
        ['__proto__', 'prototype', 'constructor'].includes(key)) {
      fail('Expected a safe identifier. Check port and node names.');
    }
    return key;
  }
  function fresh(table, base) {
    identifier(base);
    if (!own(table, base)) return base;
    let serial = 2;
    while (own(table, base + serial)) serial++;
    return base + serial;
  }
  function item(table, id, kind) {
    if (!table || !own(table, identifier(id)) || table[id]?.id !== id) fail('Missing ' + kind + ' ' + id);
    return table[id];
  }
  function node(graph, id) {
    identifier(id);
    const matches = graph.nodes.filter(n => n.id === id);
    if (matches.length !== 1) fail('Missing or ambiguous node ' + id);
    return matches[0];
  }
  function entry(p, gid, id) {
    const project = copy(p);
    const graph = item(project.graphs, gid, 'graph');
    return [project, graph, node(graph, id)];
  }
  const remap = (obj, fn) => Object.fromEntries(Object.entries(obj).map(([k, v]) => fn(k, v)));
  const grid = i => ({x: 52 + i * 282, y: 110});

  // Work uses local IDs. External endpoints keep the first selected call's ID.
  function wrap(p, graph, work, name, bindings, outputs, keepCallerChecks) {
    const head = work[0], tail = work.at(-1);
    const ids = new Set(work.map(n => n.id));
    const local = Object.fromEntries(work.map(n => [n.id, true]));
    const incoming = fresh(local, 'input'), out = fresh(local, 'result');
    const gid = fresh(p.graphs, 'workflow'), aid = fresh(p.agents, 'composite');
    const values = remap(bindings, k => [identifier(k), null]);
    const input = {id:incoming, name:'Call inputs', kind:'input', ...grid(0), inputs:{}, values, routes:{next:head.id}};
    const result = {id:out, name:'Return', kind:'result', ...grid(work.length + 1), inputs:outputs, routes:{}};
    const wrapper = {
      id:head.id, name, kind:'agent', agent:aid, x:head.x ?? 52, y:head.y ?? 110,
      inputs:bindings, routes:copy(tail.routes)
    };
    if (keepCallerChecks) {
      for (const key of ['bp','check','bpRound','checkRound']) {
        if (own(head, key)) wrapper[key] = head[key];
        delete head[key];
      }
    }
    for (const [i, n] of work.entries()) {
      Object.assign(n, grid(i + 1));
      // The callback uses the prepared boundary key for every crossing data edge.
      n.inputs = remap(n.inputs ?? {}, (k, value) => [k, typeof value === 'string' ? value : incoming + '.' + value.boundary]);
    }
    tail.routes = {next:out};
    p.graphs[gid] = {id:gid, name, nodes:[input, ...work, result]};
    p.agents[aid] = {id:aid, name, graph:gid};
    graph.nodes = graph.nodes.flatMap(n => n.id === head.id ? [wrapper] : ids.has(n.id) ? [] : [n]);
    return p;
  }

  function convert(project, gid, nid) {
    const [p, graph, n] = entry(project, gid, nid);
    if (n.kind !== 'agent') fail('Choose a Single Agent to convert.');
    const a = item(p.agents, n.agent, 'Agent');
    if (!a.skill || a.graph) fail('Already a Workflow Agent. Open its graph to edit it.');
    const skill = item(p.skills, a.skill, 'Skill');
    const keys = skill.params.map(identifier);
    if (new Set(keys).size !== keys.length || Object.keys(n.inputs ?? {}).some(k => !keys.includes(k))) {
      fail('Repair the input signature before converting this Agent.');
    }
    // Keep all parameters distinct even if two caller ports share one producer.
    const bindings = Object.fromEntries(keys.map(k => [k, own(n.inputs ?? {}, k) ? n.inputs[k] : '']));
    const outputs = remap(skill.outputs, k => [identifier(k), nid + '.' + k]);
    if (!Object.keys(outputs).length) fail('Define Skill outputs before converting.');
    n.inputs = remap(bindings, k => [k, {boundary:k}]);
    return wrap(p, graph, [n], n.name || a.name || n.id, bindings, outputs, true);
  }

  function linear(graph, ids) {
    if (!Array.isArray(ids) || !ids.length || new Set(ids).size !== ids.length) fail('Select one connected chain.');
    const selected = new Set(ids);
    for (const id of ids) {
      const n = node(graph, id);
      if (!['agent','loop','parallel'].includes(n.kind) || Object.keys(n.routes).length !== 1 || !n.routes.next) {
        fail('Select only connected Agent, Loop or Parallel nodes with a single next route.');
      }
    }
    const entrances = new Set();
    for (const n of graph.nodes) {
      if (!selected.has(n.id)) {
        for (const to of Object.values(n.routes ?? {})) if (selected.has(to)) entrances.add(to);
      }
    }
    if (entrances.size !== 1) fail('The selection needs one external entry node.');
    let id = [...entrances][0];
    const ordered = [];
    while (selected.delete(id)) {
      const n = node(graph, id);
      ordered.push(n);
      id = n.routes.next;
    }
    if (selected.size || ids.includes(id)) fail('The selection must form one linear path to an external exit.');
    node(graph, id);
    return ordered;
  }
  function extract(project, gid, ids, name) {
    const p = copy(project), graph = item(p.graphs, gid, 'graph');
    const work = linear(graph, ids), members = new Set(ids);
    const bindings = {}, outputs = {}, published = new Map(), seen = new Set();
    const outside = graph.nodes.filter(n => !members.has(n.id));
    const outputsOf = producer => globalThis.Flow.outputs(p, graph, producer);
    const source = ref => {
      if (typeof ref !== 'string' || ref.split('.').length !== 2) fail('Complete the data bindings before extracting.');
      const [id, port] = ref.split('.');
      if (!outputsOf(node(graph, id)).includes(identifier(port))) fail('Unknown data output ' + ref);
      return id;
    };
    for (const n of work) {
      const required = globalThis.Flow.params(p, n);
      if (required.length !== Object.keys(n.inputs ?? {}).length || !required.every(key => own(n.inputs ?? {}, key))) {
        fail('Complete the input signature of ' + n.id + ' before extracting.');
      }
      for (const [k, ref] of Object.entries(n.inputs ?? {})) {
        const from = source(ref);
        if (members.has(from)) {
          if (!seen.has(from)) fail('The selection reads a later step at ' + ref);
          continue;
        }
        // Preserve aliases. Distinct crossing bindings with the same name
        // receive unique keys in stable control order.
        const key = fresh(bindings, k);
        bindings[key] = ref;
        n.inputs[k] = {boundary:key};
      }
      seen.add(n.id);
    }
    const crossing = [];
    for (const n of outside) {
      for (const [k, ref] of Object.entries(n.inputs ?? {})) {
        if (typeof ref === 'string' && members.has(ref.split('.')[0])) {
          source(ref);
          crossing.push([n, k, ref]);
        }
      }
    }
    // The last step gets first choice of output names. Do not export unconsumed
    // private data just because a user selected its producer.
    for (const n of [...work].reverse()) {
      for (const [,, ref] of crossing) {
        if (!ref.startsWith(n.id + '.') || published.has(ref)) continue;
        const key = fresh(outputs, ref.split('.')[1]);
        outputs[key] = ref;
        published.set(ref, work[0].id + '.' + key);
      }
    }
    for (const [n, k, ref] of crossing) n.inputs[k] = published.get(ref);
    return wrap(p, graph, work, String(name || '').trim() || 'Extracted workflow', bindings, outputs, false);
  }

  function fork(project, gid, nid) {
    const [p,, site] = entry(project, gid, nid);
    function duplicate(table, key, kind) {
      const source = item(table, key, kind);
      const id = fresh(table, key + 'Copy');
      table[id] = {...copy(source), id, name:(source.name || source.id) + ' copy'};
      return table[id];
    }
    if (site.kind === 'loop') {
      site.graph = duplicate(p.graphs, site.graph, 'graph').id;
    } else if (site.kind === 'agent') {
      const next = duplicate(p.agents, site.agent, 'Agent');
      if (!!next.skill === !!next.graph) fail('An Agent must bind exactly one Skill or graph.');
      if (next.skill) next.skill = duplicate(p.skills, next.skill, 'Skill').id;
      else next.graph = duplicate(p.graphs, next.graph, 'graph').id;
      site.agent = next.id;
    } else fail('Select an Agent call or Loop to fork.');
    return p;
  }

  function rename(project, gid, nid, oldPort, newPort) {
    const [p, graph, n] = entry(project, gid, nid);
    identifier(oldPort); identifier(newPort);
    if (!['input','data'].includes(n.kind) || !own(n.values, oldPort)) fail('Select an existing data field.');
    if (oldPort === newPort) return p;
    function rekey(obj) {
      if (own(obj, newPort)) fail('Port ' + newPort + ' already exists. Choose another name.');
      return remap(obj, (k, v) => [k === oldPort ? newPort : k, v]);
    }
    n.values = rekey(n.values);
    if (n.check?.trim()) {
      try { globalThis.Expr.check(n.check, Object.keys(n.values)); }
      catch { fail('Update the assertion on ' + nid + ' before renaming this field.'); }
    }
    for (const target of graph.nodes) {
      for (const [k, ref] of Object.entries(target.inputs ?? {})) {
        if (ref === nid + '.' + oldPort) target.inputs[k] = nid + '.' + newPort;
      }
    }
    if (n.kind === 'input') {
      for (const owner of Object.values(p.graphs)) for (const call of owner.nodes) {
        const parallel = call.kind === 'parallel' && Object.values(call.arms).includes(gid);
        if (parallel && !Object.values(call.arms).every(g => g === gid)) {
          fail('Both Parallel arms share an input signature. Rebind both arms before renaming.');
        }
        if (parallel || (call.kind === 'agent' && own(p.agents,call.agent) && p.agents[call.agent].graph === gid)
                     || (call.kind === 'loop' && call.graph === gid)) {
          call.inputs = rekey(call.inputs);
          if (call.kind === 'loop' && call.carry) call.carry = rekey(call.carry);
        }
      }
    }
    return p;
  }
  globalThis.Edit = Object.freeze({convert, extract, fork, rename});
  if (typeof module !== "undefined" && module.exports) module.exports = globalThis.Edit;
})();
