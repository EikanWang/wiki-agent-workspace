const el = selector => document.querySelector(selector);
const button = el('button');
async function api(path, options) {
  if (storeId && path.startsWith('/api/probes')) {
    options = {...options, headers:{...options?.headers, 'X-Studio-Store':storeId}};
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok && data.error === 'store_changed') {
    historyKey = pending = null;
    el('#health').textContent = 'The active database changed.';
    throw Error('The active database changed. Reload before submitting another request.');
  }
  if (!response.ok && response.status === 404 && pending?.id) {
    try {
      if (localStorage.getItem(historyKey) === pending.id) localStorage.removeItem(historyKey);
    } catch {}
    pending = null;
    throw Error('Saved run unavailable. Verify the store before starting a new request.');
  }
  if (!response.ok) throw Error(data.error);
  return data;
}
let historyKey, pending, storeId;
const field = el('#value');
function clearOutput(message) {
  el('#result').textContent = '–';
  el('ol').replaceChildren();
  el('#log').textContent = message;
}
function busy(value) {
  button.disabled = field.disabled = value || !historyKey;
  button.textContent = pending?.id ? 'Retry status' : pending ? 'Retry request' : 'Run probe';
}
function error(e) {
  clearOutput((pending?.id ? pending.id+' / ' : '')+e.message);
  if (!historyKey && !storeId) el('#health').textContent = 'Startup failed. Check the service and reload.';
}
field.oninput = () => {
  pending = null;
  clearOutput('Run the probe to see this input’s result.');
  busy(!historyKey);
};
async function read(id) {
  for (let i = 0; i < 80; i++) {
    const run = await api('/api/probes/' + id);
    field.value = run.value;
    el('#log').textContent = run.id + '  /  ' + run.state;
    el('ol').replaceChildren(...run.events.map(e => {
      const row = document.createElement('li');
      row.textContent = e.kind;
      return row;
    }));
    el('#result').textContent = run.result ?? '–';
    if (run.state === 'completed') return;
    await new Promise(done => setTimeout(done, 120));
  }
  throw Error('Still queued. Check run ' + id + ' again.');
}
async function init() {
  busy(true);
  const h = await api('/health');
  storeId = h.store;
  historyKey = 'm0-' + storeId;
  el('#health').textContent = 'Ready  /  Database revision ' + h.schema + '  /  ' + h.store.slice(0,8);
  let previous;
  try { previous = localStorage.getItem(historyKey); } catch {}
  try {
    if (/^[0-9a-f]{32}$/.test(previous)) {
      pending = {id:previous};
      await read(previous);
      pending = null;
    }
  } finally { busy(false); }
}
el('form').onsubmit = async e => {
  e.preventDefault();
  if (button.disabled) return;
  busy(true);
  clearOutput(pending?.id ? 'Checking run…' : 'Submitting…');
  try {
    pending ??= {key:crypto.randomUUID(), value:field.valueAsNumber};
    if (!pending.id) {
      const {id} = await api('/api/probes', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pending)});
      pending = {id};
      try { localStorage.setItem(historyKey,id); } catch {}
    }
    await read(pending.id);
    pending = null;
  } catch (e) { error(e); } finally { busy(false); }
};
init().catch(error);
