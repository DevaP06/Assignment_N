// MockFlow UI. No build step. All server text goes through textContent, never innerHTML.
const SAMPLES = {
  rail: ['Rail reservations', 'Create trains with name string and seats integer. Create bookings with passenger string and train_id referencing trains. Creating a booking reserves exactly one seat immediately and starts PENDING. Action confirm moves PENDING to CONFIRMED. Action cancel moves either PENDING or CONFIRMED to CANCELLED and restores one seat. No other transitions.'],
  library: ['Library loans', 'Create books with title string and copies integer. Create loans with reader string and book_id referencing books. Borrowing consumes one copy upon creation. Loans start BORROWED. Action return moves BORROWED to RETURNED and restores one copy. No other transitions.'],
};
const SOURCE = {
  base: ['Nugen base model', 'ok'], aligned: ['Nugen aligned model', 'ok'],
  sample: ['Bundled sample, no model call', 'warn'], manual: ['Edited by hand', 'warn'],
};
const $view = document.getElementById('view');
const state = { health: null, catalog: null, description: '', modelId: '', review: null, playground: null };

// ---------- helpers
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props ?? {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...children.flat(9).filter((c) => c != null && c !== false));
  return el;
}
const tag = (text, kind = '') => h('span', { class: `tag ${kind}` }, text);
const pretty = (v) => JSON.stringify(v, null, 2);
const short = (id) => id.slice(0, 8);
const time = (iso) => new Date(iso).toLocaleTimeString();

class ApiFailure extends Error {
  constructor(error) { super(error.message); this.error = error; }
}
async function api(path, options) {
  let res, data;
  try {
    res = await fetch('/api' + path, options && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options) });
    data = await res.json();
  } catch {
    throw new ApiFailure({ code: 'SERVER_UNREACHABLE', message: 'The MockFlow server did not respond. Check that it is still running.' });
  }
  if (!res.ok) throw new ApiFailure(data.error ?? { code: 'ERROR', message: `HTTP ${res.status}` });
  return data;
}
function errorNote(e) {
  const err = e?.error ?? { code: 'UI_ERROR', message: String(e) };
  return h('div', { class: 'note bad', role: 'alert' }, h('b', {}, err.code), ' ', err.message,
    err.issues && h('ul', {}, err.issues.map((i) => h('li', {}, h('code', {}, i.path), ' ', i.message))),
    err.provider_detail && h('p', { class: 'small wrap' }, `Nugen said (HTTP ${err.provider_status}): ${err.provider_detail}`));
}
let toastTimer;
function toast(text) {
  document.getElementById('toast').textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (document.getElementById('toast').textContent = ''), 2200);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied'); } catch { toast('Copy failed. Select the text instead.'); }
}
function show(step, wide, ...nodes) {
  $view.className = wide ? '' : 'narrow';
  $view.replaceChildren(...nodes);
  document.getElementById('crumbs').replaceChildren(...['Describe', 'Review', 'Run'].map((s) =>
    h('span', { 'aria-current': s === step && 'step' }, s)));
}
const provenance = (d) => {
  const [label, kind] = SOURCE[d.source] ?? [d.source, ''];
  return h('span', { class: 'row' }, tag(label, kind), d.prompt_version?.endsWith('+repair1') && tag('After one repair', 'warn'), d.model_id && h('code', { class: 'wrap' }, d.model_id),
    d.latency_ms != null && h('span', { class: 'dim small' }, `generated in ${(d.latency_ms / 1000).toFixed(1)} s`));
};

// ---------- builder
async function builder() {
  const out = h('div', { class: 'stack' });
  const list = h('div', {}, h('p', { class: 'dim' }, 'Loading mocks…'));
  const count = h('span', { class: 'dim small' });
  const text = h('textarea', { id: 'desc', rows: 6, maxlength: 2000, value: state.description, placeholder: 'Name the records, their fields, what refers to what, and which actions are allowed.',
    oninput: () => { state.description = text.value; sync(); } });
  const picker = h('select', { id: 'model', onchange: () => { state.modelId = picker.value; sync(); } });
  const refresh = h('button', { onclick: loadModels }, 'Refresh models');
  const go = h('button', { class: 'primary', onclick: () => generate() }, 'Generate');
  const warnings = h('div', { class: 'stack' });
  let busy = false;

  function sync() {
    count.textContent = `${text.value.length} / 2000`;
    go.disabled = busy || !text.value.trim() || !picker.value;
    refresh.disabled = busy || !state.health?.key_configured;
    text.readOnly = busy;
  }
  function drawModels() {
    const models = state.catalog?.models ?? [];
    if (!models.some((m) => m.model_id === state.modelId)) {
      state.modelId = (models.find((m) => m.preferred && m.source === 'aligned') ?? models.find((m) => m.preferred) ?? models[0])?.model_id ?? '';
    }
    const empty = !state.health?.key_configured ? 'No API key configured' : state.catalog?.refreshed_at ? 'No ready models found' : 'Refresh to load models';
    picker.replaceChildren(...(models.length
      ? models.map((m) => h('option', { value: m.model_id }, `${m.model_name} (${m.source})`))
      : [h('option', { value: '' }, empty)]));
    picker.value = state.modelId;
    warnings.replaceChildren(...(state.catalog?.warnings ?? []).map((w) => h('p', { class: 'note warn' }, w)));
    sync();
  }
  async function loadModels() {
    busy = true; refresh.textContent = 'Checking Nugen…'; sync(); out.replaceChildren();
    try { state.catalog = await api('/models?refresh=true'); } catch (e) { out.replaceChildren(errorNote(e)); }
    busy = false; refresh.textContent = 'Refresh models'; drawModels();
  }
  async function generate(rejected) {
    if (busy) return;
    busy = true; sync(); out.replaceChildren();
    const started = Date.now();
    const tick = () => (go.textContent = `${rejected ? 'Repairing' : 'Generating'}… ${Math.round((Date.now() - started) / 1000)} s`);
    tick();
    const timer = setInterval(tick, 1000);
    try {
      const draft = await api(rejected ? '/drafts/repair' : '/drafts', { description: text.value, model_id: picker.value, ...(rejected && { raw: rejected }) });
      if (draft.clarification) {
        out.replaceChildren(h('div', { class: 'note warn stack', role: 'status' },
          h('b', {}, 'The model needs a decision from you'), h('p', {}, draft.clarification),
          h('p', { class: 'small' }, 'Add the answer to your description, then generate again.'), provenance(draft)));
        text.readOnly = false; text.focus();
      } else {
        openReview(draft);
      }
    } catch (e) {
      const raw = e.error?.raw;
      out.replaceChildren(errorNote(e), h('p', { class: 'dim small' }, 'Your description is unchanged. Generate again when ready; nothing retries automatically.'),
        raw ? h('details', {}, h('summary', {}, 'Raw model output'), h('pre', {}, raw)) : '',
        raw ? h('div', { class: 'row' }, !rejected && h('button', { onclick: () => generate(raw) }, 'Ask the model to fix it'),
          h('button', { onclick: () => openReview({ text: raw, error: e }) }, 'Fix this JSON by hand')) : '');
    } finally {
      clearInterval(timer); busy = false; go.textContent = 'Generate'; sync();
    }
  }
  async function useSample(id, button) {
    button.disabled = true;
    try { openReview(await api('/drafts/validate', { blueprint: (await api('/samples'))[id] })); }
    catch (e) { out.replaceChildren(errorNote(e)); button.disabled = false; }
  }

  show('Describe', false,
    h('div', { class: 'stack' }, h('h1', {}, 'Describe the backend you are waiting for'),
      h('p', { class: 'dim' }, 'Nugen drafts a blueprint from your description. You review it, then run it as a local API.')),
    h('section', { class: 'panel stack' },
      h('div', { class: 'row spread' }, h('label', { for: 'desc' }, 'Description'), count), text,
      h('div', { class: 'row' }, h('span', { class: 'dim small' }, 'Fill in an example:'),
        Object.values(SAMPLES).map(([name, desc]) => h('button', { class: 'slim', onclick: () => { if (busy) return; text.value = state.description = desc; sync(); } }, name))),
      h('div', { class: 'row' }, h('label', { for: 'model' }, 'Model'), picker, refresh, go),
      state.health && !state.health.key_configured && h('p', { class: 'note warn' }, 'Live generation is off: set NUGEN_API_KEY in the .env file and restart the server. The sample blueprints below work without a key.'),
      warnings, out),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Or skip the model'),
      h('p', { class: 'dim small' }, 'Sample blueprints were written by hand and are labeled that way everywhere.'),
      h('div', { class: 'row' }, Object.entries(SAMPLES).map(([id, [name]]) => {
        const b = h('button', { onclick: () => useSample(id, b) }, `Use sample blueprint: ${name}`); return b;
      }))),
    h('section', { class: 'panel stack' }, h('h2', {}, 'Your mocks'), list));

  drawModels();
  try {
    if (state.health?.key_configured && !state.catalog) { state.catalog = await api('/models'); drawModels(); }
    const { items } = await api('/mocks');
    list.replaceChildren(items.length
      ? h('div', { class: 'tablebox' }, h('table', {}, h('thead', {}, h('tr', {}, ['Name', 'Blueprint from', 'Launched', 'ID'].map((t) => h('th', {}, t)))),
        h('tbody', {}, items.map((m) => h('tr', {}, h('td', {}, h('a', { href: `#/mock/${m.mock_id}` }, m.name)),
          h('td', {}, tag(...(SOURCE[m.source] ?? [m.source]))), h('td', {}, new Date(m.created_at).toLocaleString()), h('td', { class: 'mono' }, short(m.mock_id)))))))
      : h('p', { class: 'dim' }, 'None yet. Launch a blueprint and it will stay here, including after a restart.'));
  } catch (e) { list.replaceChildren(errorNote(e)); }
}

// ---------- review
function openReview(draft) {
  state.review = draft;
  if (location.hash === '#/review') review(); else location.hash = '#/review';
}
function resourceCard(r, bp) {
  const wf = r.workflow, cap = r.capacity;
  const parent = cap && r.fields[cap.ref].slice(4);
  const exits = new Set(wf?.transitions.map((t) => t.from));
  return h('section', { class: 'panel stack' }, h('h3', {}, r.name),
    h('table', {}, h('tbody', {}, Object.entries(r.fields).map(([f, t]) => h('tr', {}, h('td', { class: 'mono' }, f),
      h('td', { class: 'dim' }, t.startsWith('ref:') ? ['reference to ', h('code', {}, t.slice(4))] : t))))),
    wf ? h('div', { class: 'stack' }, h('div', { class: 'row small' }, 'Starts as', tag(wf.initial)),
      h('table', {}, h('thead', {}, h('tr', {}, ['From', 'Action', 'To'].map((t) => h('th', {}, t)))),
        h('tbody', {}, wf.transitions.map((t) => h('tr', {}, h('td', {}, tag(t.from)), h('td', { class: 'mono' }, `${t.action} →`),
          h('td', {}, tag(t.to), !exits.has(t.to) && h('span', { class: 'dim small' }, ' final'))))))) : h('p', { class: 'dim small' }, 'No workflow'),
    cap && h('div', { class: 'effect' },
      h('p', {}, h('b', {}, 'On create'), `: takes one unit of ${parent}.${cap.counter}. At zero, creation fails with 409.`),
      h('p', {}, h('b', {}, `On ${cap.release_on}`), `: returns that unit, once.`),
      wf.transitions.some((t) => t.action !== cap.release_on) && h('p', { class: 'dim small' }, 'Other actions leave the count alone.')));
}
function review() {
  const d = state.review;
  if (!d) { location.hash = '#/'; return; }
  const out = h('div', { class: 'stack' }, d.error && errorNote(d.error));
  const original = d.text ?? pretty(d.blueprint);
  const editor = h('textarea', { class: 'code', rows: 22, spellcheck: 'false', 'aria-label': 'Blueprint JSON', value: original, oninput: sync });
  const check = h('button', { onclick: revalidate }, 'Validate edits');
  const launchBtn = h('button', { class: 'primary', onclick: launch }, 'Launch locally');
  const hint = h('span', { class: 'dim small' });
  function sync() {
    const dirty = editor.value !== original;
    launchBtn.disabled = dirty || !d.draft_id;
    check.disabled = !dirty && !!d.draft_id;
    hint.textContent = dirty ? 'Validate your edits before launching.' : '';
  }
  async function revalidate() {
    let blueprint;
    try { blueprint = JSON.parse(editor.value); } catch (e) { out.replaceChildren(errorNote({ error: { code: 'INVALID_JSON', message: e.message } })); return; }
    check.disabled = true;
    try { openReview(await api('/drafts/validate', { blueprint })); toast('Blueprint is valid'); }
    catch (e) { out.replaceChildren(errorNote(e)); sync(); }
  }
  async function launch() {
    launchBtn.disabled = true;
    try { location.hash = `#/mock/${(await api('/mocks', { draft_id: d.draft_id })).mock_id}`; }
    catch (e) { out.replaceChildren(errorNote(e)); sync(); }
  }
  const json = h('details', { class: 'panel', open: !d.blueprint }, h('summary', {}, 'Blueprint JSON'), h('div', { class: 'stack' }, editor, h('div', { class: 'row' }, check, hint)));
  show('Review', true,
    h('div', { class: 'row spread' }, h('div', { class: 'stack' }, h('h1', {}, d.blueprint?.name ?? 'Fix the blueprint'), d.source ? provenance(d) : ''),
      h('div', { class: 'row' }, h('button', { onclick: () => (location.hash = '#/') }, 'Back'), launchBtn)),
    out,
    d.blueprint ? h('div', { class: 'review' }, h('div', { class: 'stack' }, d.blueprint.resources.map((r) => resourceCard(r, d.blueprint))),
      h('div', { class: 'stack' }, h('section', { class: 'panel stack' }, h('h2', {}, `${d.preview.routes.length} endpoints`),
        h('table', {}, h('tbody', {}, d.preview.routes.map((r) => h('tr', {}, h('td', {}, h('span', { class: `verb ${r.method}` }, r.method)), h('td', { class: 'mono wrap' }, r.path)))))), json)) : json);
  sync();
}

// ---------- playground
async function playground(id) {
  show('Run', true, h('p', { class: 'dim' }, 'Loading mock…'));
  let mock, records, logs;
  try {
    [mock, records, logs] = await Promise.all([api(`/mocks/${id}`), api(`/mocks/${id}/records`), api(`/mocks/${id}/logs`)]);
  } catch (e) { show('Run', false, errorNote(e), h('a', { href: '#/' }, 'Back to your mocks')); return; }
  if (location.hash !== `#/mock/${id}`) return;

  const resources = Object.fromEntries(mock.blueprint.resources.map((r) => [r.name, r]));
  const counters = {}; // resource -> fields that are capacity counters
  for (const r of mock.blueprint.resources) if (r.capacity) (counters[r.fields[r.capacity.ref].slice(4)] ??= new Set()).add(r.capacity.counter);
  const lastId = Object.fromEntries(Object.entries(records).map(([k, v]) => [k, v.at(-1)?.id]));
  let route = mock.routes[0], before = null, busy = false;

  const endpoints = h('ul', { class: 'endpoints' });
  const url = h('div', { class: 'url' });
  const record = h('select', { id: 'record', onchange: () => { lastId[route.resource] = record.value; drawUrl(); } });
  const recordRow = h('div', { class: 'row' }, h('label', { for: 'record' }, 'Record'), record);
  const body = h('textarea', { id: 'body', class: 'code', rows: 7, spellcheck: 'false' });
  const bodyRow = h('div', { class: 'stack' }, h('label', { for: 'body' }, 'JSON body'), body);
  const send = h('button', { class: 'primary', onclick: () => run() }, 'Send request');
  const response = h('div', { class: 'stack', 'aria-live': 'polite' }, h('p', { class: 'dim' }, 'Send a request to see the response.'));
  const inspector = h('div', { class: 'stack' });
  const logBox = h('div', { class: 'tablebox' });
  const refreshBtn = h('button', { class: 'slim', onclick: () => refresh().then(() => toast('Up to date')).catch((e) => toast(e.message)) }, 'Refresh');

  const concrete = () => route.path.replace('{id}', lastId[route.resource] ?? '{id}');
  function drawUrl() {
    url.replaceChildren(h('span', { class: `verb ${route.method}` }, route.method), ' ', mock.base_url + concrete());
    send.disabled = busy || (route.path.includes('{id}') && !lastId[route.resource]);
  }
  function template() {
    if (route.kind !== 'create') return '{}';
    return pretty(Object.fromEntries(Object.entries(resources[route.resource].fields).map(([f, t]) =>
      [f, t === 'string' ? `sample ${f}` : t === 'integer' ? 1 : t === 'boolean' ? true : lastId[t.slice(4)] ?? `create ${t.slice(4)} first`])));
  }
  function select(next) {
    route = next;
    body.value = template();
    body.rows = Math.max(2, body.value.split('\n').length + 1);
    drawRequest();
  }
  function drawRequest() {
    endpoints.replaceChildren(...mock.routes.map((r) => h('li', {}, h('button', { 'aria-pressed': String(r === route), onclick: () => select(r) },
      h('span', { class: `verb ${r.method}` }, r.method), r.path))));
    const needsId = route.path.includes('{id}');
    recordRow.hidden = !needsId; recordRow.style.display = needsId ? '' : 'none';
    bodyRow.style.display = route.method === 'POST' ? '' : 'none';
    const rows = records[route.resource];
    record.replaceChildren(...(rows.length ? rows.map((r) => h('option', { value: r.id }, [short(r.id), label(route.resource, r), r.status].filter(Boolean).join(' · ')))
      : [h('option', { value: '' }, `No ${route.resource} yet`)]));
    record.value = lastId[route.resource] ?? '';
    drawUrl();
  }
  const label = (res, rec) => { const f = Object.entries(resources[res].fields).find(([, t]) => t === 'string'); return f ? rec[f[0]] : ''; };

  function drawState() {
    const old = {};
    for (const rows of Object.values(before ?? {})) for (const r of rows) old[r.id] = r;
    inspector.replaceChildren(...mock.blueprint.resources.map((r) => {
      const rows = records[r.name], fields = Object.keys(r.fields), actions = [...new Set(r.workflow?.transitions.map((t) => t.action))];
      const cell = (rec, f) => {
        const isCounter = counters[r.name]?.has(f), changed = before && old[rec.id] && old[rec.id][f] !== rec[f];
        const target = r.fields[f]?.startsWith('ref:') && r.fields[f].slice(4);
        const to = target && records[target].find((x) => x.id === rec[f]);
        return h('td', { class: isCounter ? 'counter' : '' }, h('span', { class: changed ? 'changed' : '' },
          f === 'status' ? tag(rec[f]) : to ? (label(target, to) || short(to.id)) : String(rec[f])));
      };
      return h('div', { class: 'stack' }, h('div', { class: 'row' }, h('h3', {}, r.name), h('span', { class: 'dim small' }, rows.length)),
        rows.length ? h('div', { class: 'tablebox' }, h('table', {}, h('thead', {}, h('tr', {}, ['id', ...fields, r.workflow && 'status', actions.length && 'actions'].filter(Boolean).map((t) => h('th', {}, t)))),
          h('tbody', {}, rows.map((rec) => h('tr', { 'data-id': rec.id }, h('td', { class: 'mono' }, short(rec.id)), fields.map((f) => cell(rec, f)), r.workflow && cell(rec, 'status'),
            actions.length > 0 && h('td', {}, h('span', { class: 'row' }, actions.map((a) => h('button', { class: 'slim', disabled: busy, onclick: () => {
              lastId[r.name] = rec.id;
              select(mock.routes.find((x) => x.resource === r.name && x.action === a));
              run();
            } }, a))))))))) : h('p', { class: 'dim small' }, 'No records yet.'));
    }));
    logBox.replaceChildren(logs.items.length ? h('table', { class: 'log' }, h('thead', {}, h('tr', {}, ['Time', 'Request', 'Status', 'ms'].map((t) => h('th', {}, t)))),
      h('tbody', {}, logs.items.map((l) => h('tr', {}, h('td', { class: 'dim' }, time(l.created_at)), h('td', { class: 'mono wrap' }, h('span', { class: `verb ${l.method}` }, l.method), ' ', l.path.replace(`/m/${id}`, '').replace(/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/g, (x) => short(x))),
        h('td', {}, tag(l.error_code ? `${l.status_code} ${l.error_code}` : l.status_code, l.status_code < 400 ? 'ok' : 'bad')), h('td', { class: 'mono dim' }, l.elapsed_ms.toFixed(1))))))
      : h('p', { class: 'dim small' }, 'No requests yet.'));
  }
  async function refresh() {
    const next = await Promise.all([api(`/mocks/${id}/records`), api(`/mocks/${id}/logs`)]);
    before = records;
    [records, logs] = next;
    for (const [k, rows] of Object.entries(records)) if (!rows.some((r) => r.id === lastId[k])) lastId[k] = rows.at(-1)?.id;
    drawState(); drawRequest();
  }
  async function run() {
    if (busy) return;
    busy = true; send.disabled = true; send.textContent = 'Sending…';
    const { method, resource, kind } = route, path = concrete(), t0 = performance.now();
    try {
      const res = await fetch(mock.base_url + path, method === 'POST' ? { method, headers: { 'Content-Type': 'application/json' }, body: body.value } : {});
      const text = await res.text(), ms = Math.round(performance.now() - t0);
      let data; try { data = JSON.parse(text); } catch { data = text; }
      if (kind === 'create' && res.ok) lastId[resource] = data.id;
      response.replaceChildren(h('div', { class: 'row' }, h('span', { class: `status ${res.ok ? 'ok' : 'bad'}` }, res.status),
        tag(res.ok ? 'Success' : data?.error?.code ?? 'Error', res.ok ? 'ok' : 'bad'), h('span', { class: 'dim small wrap' }, `${method} ${path.replace(/[0-9a-f-]{36}/, short)} in ${ms} ms`)), h('pre', {}, pretty(data)));
      busy = false;
      await refresh();
    } catch (e) {
      response.replaceChildren(errorNote(e instanceof ApiFailure ? e : { error: { code: 'NO_RESPONSE', message: 'The mock did not respond. Check that the server is still running.' } }));
    } finally {
      busy = false; send.textContent = 'Send request'; drawUrl();
    }
  }

  show('Run', true,
    h('div', { class: 'row spread' }, h('div', { class: 'stack' }, h('h1', {}, mock.name), provenance(mock)),
      h('div', { class: 'row' }, h('div', { class: 'url' }, mock.base_url), h('button', { onclick: () => copy(mock.base_url) }, 'Copy base URL'),
        h('a', { href: `/api/mocks/${id}/openapi.json`, download: `mockflow-${short(id)}.openapi.json` }, 'OpenAPI for Postman'))),
    h('div', { class: 'play' },
      h('section', { class: 'panel stack' }, h('h2', {}, 'Endpoints'), endpoints),
      h('div', { class: 'stack' },
        h('section', { class: 'panel stack' }, h('h2', {}, 'Request'), h('div', { class: 'row' }, url, h('button', { onclick: () => copy(mock.base_url + concrete()) }, 'Copy URL')), recordRow, bodyRow, h('div', {}, send)),
        h('section', { class: 'panel stack' }, h('h2', {}, 'Response'), response)),
      h('div', { class: 'stack' },
        h('section', { class: 'panel stack' }, h('div', { class: 'row spread' }, h('h2', {}, 'Records'), refreshBtn), inspector),
        h('section', { class: 'panel stack' }, h('h2', {}, 'Recent requests'), logBox))));
  drawState(); select(route);
}

// ---------- routing
async function render() {
  const hash = location.hash;
  if (!state.health) {
    const el = document.getElementById('keystate');
    try { state.health = await api('/health'); el.textContent = state.health.key_configured ? 'Nugen key configured' : 'No Nugen key'; }
    catch { el.textContent = 'Server offline'; }
  }
  const mock = hash.match(/^#\/mock\/([\w-]+)$/);
  if (mock) await playground(mock[1]);
  else if (hash === '#/review') review();
  else await builder();
  $view.focus({ preventScroll: true });
  scrollTo(0, 0);
}
addEventListener('hashchange', render);
render();
