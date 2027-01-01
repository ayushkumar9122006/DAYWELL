// DAYWELL workspace. Source content is untrusted, so it only ever enters the
// DOM as text nodes, and links are limited to http(s).
'use strict';

const view = document.getElementById('view');
const dialog = document.getElementById('dialog');
const banner = document.getElementById('banner');

function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'class') el.className = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

async function api(path, options = {}) {
  const init = { method: options.method || 'GET', headers: {} };
  if (options.body instanceof FormData) {
    init.body = options.body;
  } else if (options.body) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(path, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail || data.error;
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`);
  }
  return data;
}

let timeZone;
function when(value) {
  if (!value) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return new Date(`${value}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone });
}

const tag = (text, kind) => h('span', { class: `tag ${kind || ''}` }, text);
const meta = (...parts) => h('div', { class: 'meta' }, parts.filter(Boolean).join(' · '));
const external = (url) => (/^https?:\/\//i.test(url || '') ? h('a', { href: url, target: '_blank', rel: 'noopener' }, 'Open source') : null);
const card = (title, items, empty) => h('section', { class: 'card' }, h('h2', {}, title),
  items.length ? items : h('div', { class: 'meta' }, empty || 'Nothing to show.'));
const header = (title, sub) => [h('h1', {}, title), sub ? h('p', { class: 'sub' }, sub) : null];
const warnings = (list) => (list || []).map((w) => h('div', { class: 'banner' }, w));

function notifyError(error) {
  dialog.replaceChildren(h('h2', {}, 'That did not work'), h('p', { class: 'error' }, error.message),
    h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => dialog.close() }, 'Close')));
  if (!dialog.open) dialog.showModal();
}

// Wrap an event handler so the control is disabled while it runs and errors show.
const run = (fn) => async (event) => {
  event.preventDefault();
  const button = event.submitter || event.currentTarget;
  button.disabled = true;
  try { await fn(event); } catch (error) { notifyError(error); } finally { button.disabled = false; }
};

function setMode(mode) {
  const text = {
    demo: 'Demonstration data: no mail account is connected. Emails and events shown are invented, and approving their actions changes nothing. Tasks and memories are your own.',
    disconnected: 'No Google account is connected. See Integrations to set one up.',
  }[mode];
  banner.hidden = !text;
  banner.textContent = text || '';
}

async function openThread(threadId, account) {
  const { messages } = await api(`/api/daywell/threads/${encodeURIComponent(threadId)}?account=${encodeURIComponent(account)}`);
  dialog.replaceChildren(h('h2', {}, messages[0].subject), ...messages.map((m) => h('div', { class: 'item' },
    h('div', { class: 'item-title' }, `${m.sender_name} <${m.sender}>`), meta(when(m.date), m.provider, m.account),
    m.suspicious ? h('div', {}, tag('Contains instruction-like text. Treat with care.', 'bad')) : null,
    h('pre', {}, m.body), m.attachments.length ? meta(`Attachments: ${m.attachments.join(', ')}`) : null, external(m.link))),
    h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => dialog.close() }, 'Close')));
  dialog.showModal();
}

async function openPrep(eventId) {
  const p = await api(`/api/daywell/prepare?event_id=${encodeURIComponent(eventId)}`);
  const rows = (items, fmt) => (items.length ? items.map((i) => h('div', { class: 'item' }, fmt(i))) : h('p', { class: 'meta' }, 'None found.'));
  const f = p.facts;
  // replaceChildren does not flatten lists and prints null as text.
  const parts = [h('h2', {}, `Prepare: ${p.event.title}`), meta(when(p.event.start), p.event.location), ...warnings(p.warnings),
    h('h2', {}, 'Retrieved'), meta(`Participants: ${f.participants.join(', ') || 'none listed'}`),
    p.event.description ? h('p', {}, p.event.description) : null,
    h('h2', {}, 'Related email'), rows(f.emails, (m) => [h('div', { class: 'item-title' }, m.subject), meta(m.sender_name, when(m.date), m.demo ? 'demo' : ''), h('div', {}, m.summary), m.attachments.length ? meta(`Attachments: ${m.attachments.join(', ')}`) : null]),
    h('h2', {}, 'Documents and notes'), rows(f.documents, (d) => [h('div', { class: 'item-title' }, d.title), meta(d.date, d.demo ? 'demo' : ''), h('div', {}, d.excerpt)]),
    h('h2', {}, 'Saved memories'), rows(f.memories, (m) => m.title),
    h('h2', {}, 'Dates mentioned in mail'), rows(f.dates_in_mail, (d) => d),
    h('h2', {}, 'Inferred'), h('p', {}, p.inferred.purpose),
    h('h2', {}, 'Suggested questions (generated)'), rows(p.suggestions, (q) => q),
    h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => dialog.close() }, 'Close'))];
  dialog.replaceChildren(...parts.flat().filter(Boolean));
  dialog.showModal();
}

function monthGrid(data) {
  const first = new Date(`${data.start}T12:00:00Z`);
  const lead = (first.getUTCDay() + 6) % 7; // weeks start on Monday
  const cells = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d) => h('div', { class: 'meta' }, d));
  for (let i = 0; i < lead; i += 1) cells.push(h('div', {}));
  for (let i = 0; i < data.days; i += 1) {
    const day = new Date(first);
    day.setUTCDate(first.getUTCDate() + i);
    const key = day.toISOString().slice(0, 10);
    cells.push(h('div', { class: 'day' }, h('a', { href: `#calendar?days=1&start=${key}` }, String(day.getUTCDate())),
      data.events.filter((e) => e.start.slice(0, 10) === key).map((e) => h('div', { class: 'meta', title: e.title }, e.title))));
  }
  return h('div', { class: 'month' }, cells);
}

const emailItem = (m) => h('div', { class: 'item' },
  h('button', { type: 'button', class: 'link', onclick: run(() => openThread(m.thread_id, m.account)) }, m.subject || '(no subject)'),
  meta(m.sender_name, when(m.date), m.provider, m.demo ? 'demo' : ''),
  m.summary ? h('div', {}, m.summary) : null,
  h('div', {}, tag(m.category), m.urgent ? tag('urgent', 'bad') : null, m.needs_reply ? tag('awaiting reply', 'warn') : null,
    m.suspicious ? tag('suspicious', 'bad') : null, (m.deadlines || []).map((d) => tag(`due ${when(d.date)}`, 'warn')),
    (m.attachments || []).map((a) => tag(`file: ${a}`))));

const eventItem = (e) => h('div', { class: 'item' }, h('div', { class: 'item-title' }, e.title),
  meta(e.all_day ? `${when(e.start.slice(0, 10))}, all day` : when(e.start), e.location, e.demo ? 'demo' : ''),
  e.attendees.length ? meta(`With ${e.attendees.join(', ')}`) : null,
  h('div', { class: 'row' },
    h('button', { type: 'button', class: 'ghost', onclick: run(() => openPrep(e.id)) }, 'Prepare me'),
    external(e.link)));

const taskItem = (t, refresh) => h('div', { class: 'item' }, h('div', { class: 'item-title' }, t.description),
  meta(t.status, t.due_date ? `due ${when(t.due_date)}` : ''),
  refresh && !['done', 'cancelled'].includes(t.status)
    ? h('button', { type: 'button', class: 'ghost', onclick: run(async () => { await api(`/api/tasks/${encodeURIComponent(t.id)}/complete`, { method: 'PUT' }); refresh(); }) }, 'Mark done') : null);

function actionItem(a, refresh) {
  const inputs = {};
  const open = ['pending', 'snoozed', 'failed'].includes(a.status);
  const fields = Object.entries(a.params).filter(([k]) => !['account', 'draft_id'].includes(k)).map(([key, value]) => {
    if (!open || !a.editable.includes(key)) return meta(`${key.replace('_', ' ')}: ${value}`);
    const input = key === 'body' || key === 'content' ? h('textarea', {}) : h('input', {});
    input.value = value;
    inputs[key] = input;
    return h('label', { class: 'field' }, key.replace('_', ' '), input);
  });
  const act = (verb, body) => run(async () => {
    await api(`/api/daywell/actions/${a.id}/${verb}`, { method: 'POST', body: body ? body() : {} });
    refresh();
  });
  const edits = () => ({ edits: Object.fromEntries(Object.entries(inputs).filter(([k, el]) => el.value !== a.params[k]).map(([k, el]) => [k, el.value])) });
  const src = a.source;
  return h('article', { class: 'card' }, h('h2', {}, a.title),
    h('div', {}, tag(a.status, a.status === 'failed' ? 'bad' : a.status === 'pending' ? 'warn' : ''), tag(a.kind.replace('_', ' ')), a.demo ? tag('demo') : null),
    h('p', {}, a.reason),
    meta(`Source: ${src.type} "${src.title}"`, src.from, when(src.date)),
    src.thread_id ? h('button', { type: 'button', class: 'link', onclick: run(() => openThread(src.thread_id, src.account)) }, 'View source') : external(src.link),
    fields,
    a.result ? h('p', { class: a.status === 'failed' ? 'error' : 'meta' }, a.result) : null,
    open ? h('div', { class: 'row' },
      h('button', { type: 'button', onclick: act('approve', edits) }, a.status === 'failed' ? 'Retry' : a.kind === 'notice' ? 'Acknowledge' : 'Approve'),
      h('button', { type: 'button', class: 'ghost', onclick: act('reject') }, 'Dismiss'),
      h('button', { type: 'button', class: 'ghost', onclick: act('snooze', () => ({ minutes: 1440 })) }, 'Snooze 1 day')) : null);
}

const views = {
  async overview() {
    const [d, sys] = await Promise.all([api('/api/daywell/overview'), api('/api/daywell/integrations')]);
    timeZone = d.timezone;
    setMode(d.mode);
    const hour = Number(new Date().toLocaleString('en-US', { hour: '2-digit', hour12: false, timeZone }));
    return [
      header(hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening', `Daily briefing · ${when(d.generated_at)} · ${d.timezone}`),
      warnings(d.warnings),
      h('div', { class: 'grid' },
        card('Suggested priorities', d.priorities.map((p) => h('div', { class: 'item' }, p)), 'No urgent items found.'),
        card(`Pending actions (${d.pending_actions.length})`, d.pending_actions.slice(0, 5).map((a) => h('div', { class: 'item' }, h('a', { href: '#actions' }, a.title))), 'Nothing waiting for approval.'),
        card("Today's meetings", d.todays_meetings.map(eventItem), 'No meetings today.'),
        card('Upcoming', d.upcoming_events.map(eventItem), 'Nothing in the next 7 days.'),
        card('Important emails', d.important_emails.map(emailItem), 'No important mail found.'),
        card('Unanswered', d.unanswered.map(emailItem), 'Nothing appears to be waiting on you.'),
        card('Deadlines (read from mail)', d.deadlines.map((x) => h('div', { class: 'item' }, h('div', { class: 'item-title' }, `${when(x.date)}: ${x.subject}`), meta(x.evidence))), 'No deadlines detected.'),
        card('Calendar conflicts', d.conflicts.map((c) => h('div', { class: 'item' }, `${c.first.title} overlaps ${c.second.title}`, meta(when(c.second.start)))), 'No overlaps.'),
        card(`Tasks (${d.open_task_count} open)`, [...d.overdue_tasks, ...d.due_soon_tasks].map((t) => taskItem(t, render)), 'Nothing overdue or due this week.'),
        card('Important attachments', d.attachments.map((a) => h('div', { class: 'item' }, a.name, meta(a.subject))), 'None.'),
        card('Recent activity', d.recent_activity.map((a) => h('div', { class: 'item' }, a.title, meta(a.status, when(a.updated_at)))), 'No actions taken yet.'),
        card('Connected applications', sys.integrations.map((i) => h('div', { class: 'item' }, i.name, ' ', tag(i.status, i.connected ? '' : 'warn'))), ''),
        card('Agent runs', d.recent_runs.map((r) => h('div', { class: 'item' }, r.request, meta(r.status, `${r.duration_ms} ms`, when(r.at)))), 'No requests yet. Ask in the Knowledge Hub.')),
      h('div', { class: 'row' }, h('button', { type: 'button', class: 'ghost', onclick: run(weeklyDialog) }, 'Weekly review')),
    ];
  },

  async inbox(params) {
    const query = new URLSearchParams({ days: '30', ...Object.fromEntries(params) });
    const data = await api(`/api/daywell/inbox?${query}`);
    setMode(data.mode);
    const input = (name, attrs) => h('input', { name, value: query.get(name) || '', 'aria-label': name, ...attrs });
    const select = (name, options) => {
      const el = h('select', { name, 'aria-label': name }, options.map(([v, l]) => h('option', { value: v }, l)));
      el.value = query.get(name) || options[0][0];
      return el;
    };
    const form = h('form', { class: 'row', onsubmit: (e) => { e.preventDefault(); location.hash = `#inbox?${new URLSearchParams([...new FormData(form)].filter(([, v]) => v))}`; } },
      input('q', { class: 'grow', placeholder: 'Search keyword' }), input('sender', { placeholder: 'Sender' }),
      select('show', [['all', 'All'], ['important', 'Important'], ['urgent', 'Urgent'], ['unanswered', 'Unanswered'], ['deadlines', 'With deadlines']]),
      select('category', [['', 'Any category'], ...data.categories.map((c) => [c, c])]),
      select('days', [['7', '7 days'], ['30', '30 days'], ['90', '90 days'], ['180', '180 days']]),
      h('button', { type: 'submit' }, 'Search'));
    return [header('Unified Inbox', `${data.total} message(s). Categories and flags are inferred.`), form, warnings(data.warnings),
      h('div', { class: 'stack' }, card('Messages', data.messages.map(emailItem), 'No messages match.'))];
  },

  async calendar(params) {
    const span = Number(params.get('days') || 7);
    const start = params.get('start') || '';
    const data = await api(`/api/daywell/calendar?days=${span}${start ? `&start=${start}` : ''}`);
    timeZone = data.timezone;
    setMode(data.mode);
    const shift = (n) => { const d = new Date(`${data.start}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
    const nav = (label, s, n) => h('a', { href: `#calendar?days=${n}&start=${s}` }, label);
    const search = h('input', { class: 'grow', placeholder: 'Filter events', 'aria-label': 'Filter events' });
    const list = h('div', { class: 'stack' });
    const draw = () => {
      const term = search.value.toLowerCase();
      if (span > 27 && !term) { list.replaceChildren(monthGrid(data)); return; }
      const days = {};
      data.events.filter((e) => `${e.title} ${e.attendees.join(' ')} ${e.description}`.toLowerCase().includes(term))
        .forEach((e) => { (days[e.start.slice(0, 10)] ||= []).push(e); });
      list.replaceChildren(...(Object.keys(days).length
        ? Object.keys(days).sort().map((day) => card(when(day), days[day].map(eventItem)))
        : [card('No events', [], 'No events in this range.')]));
    };
    search.addEventListener('input', draw);
    draw();
    return [header('Calendar', `${when(data.start)} · ${data.days} day(s) · ${data.timezone}`),
      h('div', { class: 'row' }, nav('Day', data.start, 1), nav('Week', data.start, 7), nav('Month', `${data.start.slice(0, 8)}01`, new Date(Date.UTC(Number(data.start.slice(0, 4)), Number(data.start.slice(5, 7)), 0)).getUTCDate()),
        nav('← Earlier', shift(-span), span), nav('Later →', shift(span), span), search),
      warnings(data.warnings),
      data.conflicts.map((c) => h('div', { class: 'banner' }, `Conflict: ${c.first.title} overlaps ${c.second.title} (${when(c.second.start)})`)),
      h('p', { class: 'sub' }, `Free on ${when(data.start)} (9:00-18:00): ${data.free_today.map((s) => `${when(s.start)} for ${s.minutes} min`).join('; ') || 'none'}`),
      list];
  },

  async tasks() {
    const { tasks } = await api('/api/tasks');
    const desc = h('input', { class: 'grow', placeholder: 'New task', required: true, 'aria-label': 'New task' });
    const due = h('input', { type: 'date', 'aria-label': 'Due date' });
    const form = h('form', { class: 'row', onsubmit: run(async () => {
      await api('/api/tasks', { method: 'POST', body: { description: desc.value, due_date: due.value || null } });
      render();
    }) }, desc, due, h('button', { type: 'submit' }, 'Add task'));
    const open = tasks.filter((t) => !['done', 'cancelled'].includes(t.status)).sort((a, b) => (a.due_date || '9999').localeCompare(b.due_date || '9999'));
    return [header('Tasks', 'Stored as Markdown tasks in your vault.'), form,
      h('div', { class: 'grid' }, card(`Open (${open.length})`, open.map((t) => taskItem(t, render)), 'No open tasks.'),
        card('Recently done', tasks.filter((t) => t.status === 'done').slice(0, 10).map((t) => taskItem(t)), 'Nothing completed yet.'))];
  },

  async knowledge(params) {
    const output = h('div', { class: 'stack' });
    const input = h('input', { class: 'grow', required: true, minlength: '2', 'aria-label': 'Question', placeholder: 'Ask about mail, meetings, tasks, documents or memory' });
    const llm = h('input', { type: 'checkbox' });
    llm.checked = localStorage.getItem('daywell-llm') === '1';
    const hit = (i) => h('div', { class: 'item' }, h('div', { class: 'item-title' }, i.title),
      meta(i.type, i.who, when(i.date), i.demo ? 'demo' : ''), i.excerpt ? h('div', {}, i.excerpt) : null,
      i.follow_up ? tag('follow up', 'warn') : null,
      i.thread_id ? h('button', { type: 'button', class: 'ghost', onclick: run(() => openThread(i.thread_id, i.account)) }, 'Open conversation') : external(i.link) || (i.link ? meta(i.link) : null));
    const ask = async () => {
      output.replaceChildren(h('p', { class: 'meta' }, 'Working…'));
      const r = await api('/api/daywell/ask', { method: 'POST', body: { request: input.value, use_llm: llm.checked } });
      output.replaceChildren(...warnings(r.warnings),
        card('Answer', [h('p', {}, r.summary), meta(r.trace.map((t) => `${t.agent} ${t.status} ${t.ms}ms`).join(', '), r.tokens ? `${r.tokens} tokens` : '')]),
        r.ai_synthesis ? card('AI-generated summary', [h('pre', {}, r.ai_synthesis)]) : '',
        r.suggestions.length ? card('Suggestions (generated, not facts)', r.suggestions.map((s) => h('div', { class: 'item' }, s))) : '',
        ...Object.entries(r.findings).map(([name, items]) => card(`Retrieved: ${name}`, items.map(hit), 'Nothing found.')));
    };
    const form = h('form', { class: 'row', onsubmit: run(ask) }, input, h('button', { type: 'submit' }, 'Ask'),
      h('button', { type: 'button', class: 'ghost', onclick: run(async () => {
        if (!form.reportValidity()) return;
        const r = await api(`/api/daywell/knowledge?q=${encodeURIComponent(input.value)}`);
        output.replaceChildren(...warnings(r.warnings), card(`Search results (${r.results.length})`, r.results.map(hit), 'No matching sources.'));
      }) }, 'Search only'));
    if (params.get('ask')) { input.value = params.get('ask'); ask().catch(notifyError); }
    const file = h('input', { type: 'file', accept: '.md,.txt,.csv', required: true, 'aria-label': 'Document to add' });
    const added = h('span', { class: 'meta', role: 'status' });
    const upload = h('form', { class: 'row', onsubmit: run(async () => {
      const data = new FormData();
      data.append('file', file.files[0]);
      added.textContent = 'Adding…';
      const r = await api('/api/daywell/documents', { method: 'POST', body: data }).catch((e) => { added.textContent = ''; throw e; });
      added.textContent = r.indexed ? `Added ${r.name}. It is searchable now.` : `Saved ${r.name}, but indexing failed. It will be picked up by the next vault reindex.`;
      upload.reset();
    }) }, file, h('button', { type: 'submit', class: 'ghost' }, 'Add to documents'), added);
    return [header('Knowledge Hub', 'Answers are built from retrieved items, each shown with its source.'), form,
      card('Add a document', [upload, h('p', { class: 'meta' }, 'Text, Markdown or CSV up to 2 MB, saved in your vault under "DAYWELL Uploads".')]), output];
  },

  async memory() {
    const { memories } = await api('/api/daywell/memories');
    const input = h('input', { class: 'grow', required: true, placeholder: 'Something to remember', 'aria-label': 'New memory' });
    const until = h('input', { type: 'date', 'aria-label': 'Forget after (optional)', title: 'Forget after (optional)' });
    const form = h('form', { class: 'row', onsubmit: run(async () => {
      await api('/api/daywell/memories', { method: 'POST', body: { content: input.value, expires_on: until.value || null } });
      render();
    }) }, input, until, h('button', { type: 'submit' }, 'Remember'));
    const item = (m) => {
      const text = h('textarea', { 'aria-label': 'Memory text' });
      text.value = m.content;
      const expiry = h('input', { type: 'date', 'aria-label': 'Forget after' });
      expiry.value = (m.expires_at || '').slice(0, 10);
      return h('div', { class: 'item' }, text, meta(m.category, `source: ${m.source || 'added by you'}`, `updated ${when(m.updated_at)}`),
        h('div', { class: 'row' }, h('span', { class: 'meta' }, 'Forget after'), expiry,
          h('button', { type: 'button', class: 'ghost', onclick: run(async () => {
            await api(`/api/memories/${m.id}`, { method: 'PUT', body: { content: text.value } });
            await api(`/api/daywell/memories/${m.id}/expiry`, { method: 'PUT', body: { expires_on: expiry.value || null } });
            render();
          }) }, 'Save'),
          h('button', { type: 'button', class: 'ghost', onclick: run(async () => { if (confirm('Delete this memory?')) { await api(`/api/memories/${m.id}`, { method: 'DELETE' }); render(); } }) }, 'Delete')));
    };
    const groups = { Profile: ['preferences', 'facts'], 'Events and decisions': ['decisions', 'context'], 'Tasks and reminders': ['reminders'], 'People and relationships': ['people'] };
    return [header('Personal Memory', 'Only things you or a connected app explicitly saved. Mail is not stored here.'), form,
      h('div', { class: 'stack' }, Object.entries(groups).map(([title, categories]) => {
        const found = memories.filter((m) => categories.includes(m.category));
        return card(`${title} (${found.length})`, found.map(item), 'Nothing here.');
      }))];
  },

  async activity() {
    const { runs } = await api('/api/daywell/runs');
    return [header('Agent Activity', 'Workspace requests and the specialists each one used. Long-running agent work is on the Agent board.'),
      h('p', {}, h('a', { href: '/agents' }, 'Open the Agent board')),
      h('div', { class: 'stack' }, runs.length ? runs.map((r) => card(r.request, [meta(r.status, `${r.duration_ms} ms`, `${r.tokens} tokens`, when(r.at)),
        ...r.trace.map((t) => h('div', { class: 'item' }, `${t.agent}: ${t.status}`, meta(t.detail, `${t.ms} ms`)))])) : card('No runs yet', [], 'Ask something in the Knowledge Hub.'))];
  },

  async actions() {
    await api('/api/daywell/overview').then((d) => setMode(d.mode));
    const { actions } = await api('/api/daywell/actions');
    const waiting = actions.filter((a) => ['pending', 'failed'].includes(a.status));
    const rest = actions.filter((a) => !['pending', 'failed'].includes(a.status));
    return [header('Action Center', 'Nothing here happens until you approve it.'),
      h('div', { class: 'stack' }, waiting.length ? waiting.map((a) => actionItem(a, render)) : card('All clear', [], 'No suggestions are waiting.')),
      rest.length ? [h('h2', { class: 'stack' }, 'History and snoozed'), h('div', { class: 'stack' }, rest.map((a) => actionItem(a, render)))] : null];
  },

  async integrations() {
    const data = await api('/api/daywell/integrations');
    setMode(data.mode);
    return [header('Integrations'), h('div', { class: 'grid' }, data.integrations.map((i) => card(i.name, [tag(i.status, i.connected ? '' : 'warn'), i.connected ? null : h('p', { class: 'meta' }, i.setup), i.key === 'outlook' ? outlookControls(i) : null])))];
  },

  async settings() {
    const { sign_in: signIn } = await api('/api/daywell/integrations');
    const llm = h('input', { type: 'checkbox', id: 'llm' });
    llm.checked = localStorage.getItem('daywell-llm') === '1';
    llm.addEventListener('change', () => localStorage.setItem('daywell-llm', llm.checked ? '1' : '0'));
    return [header('Settings'), h('div', { class: 'stack' },
      card('Language model', [h('label', {}, llm, ' Write a summary of retrieved items with the configured language model'),
        h('p', { class: 'meta' }, 'Off by default. When on, excerpts of retrieved items go to the backend set in LIFEOS_LLM_BACKEND, which may be a remote provider.')]),
      card('Notifications', [notificationControls()]),
      card('Sign-in', [h('p', { class: 'meta' }, signIn ? 'On: browsers and other devices need the access password.' : 'Off. Set LIFEOS_ACCESS_PASSWORD in .env to require a password.')]),
      card('Appearance', [h('button', { type: 'button', class: 'ghost', onclick: toggleTheme }, 'Toggle light / dark')]),
      card('Server configuration', [h('p', { class: 'meta' }, 'Time zone, vault path and model backend are set in the .env file. See README.')]))];
  },
};

function outlookControls(i) {
  if (i.connected) return h('button', { type: 'button', class: 'ghost', onclick: run(async () => { await api('/api/daywell/outlook', { method: 'DELETE' }); render(); }) }, 'Disconnect');
  if (!i.configured) return null;
  const box = h('div', {});
  box.append(h('button', { type: 'button', onclick: run(async () => {
    const r = await api('/api/daywell/outlook/connect', { method: 'POST' });
    box.replaceChildren(h('p', {}, `Open ${r.verification_uri} and enter the code ${r.user_code}.`),
      h('button', { type: 'button', class: 'ghost', onclick: run(async () => {
        const done = await api('/api/daywell/outlook/finish', { method: 'POST' });
        if (done.connected) render(); else notifyError(new Error('Microsoft has not confirmed the sign-in yet.'));
      }) }, 'I have signed in'));
  }) }, 'Connect'));
  return box;
}

// Browser notifications for suggestions that are new since this page last looked.
async function announce() {
  if (!('Notification' in window) || Notification.permission !== 'granted' || localStorage.getItem('daywell-notify') !== '1') return;
  const { pending_actions: pending } = await api('/api/daywell/overview'); // also looks for new ones
  const seen = new Set(JSON.parse(localStorage.getItem('daywell-seen') || '[]'));
  const fresh = pending.filter((a) => !seen.has(a.id));
  if (!fresh.length) return;
  localStorage.setItem('daywell-seen', JSON.stringify([...seen, ...fresh.map((a) => a.id)].slice(-500)));
  const note = new Notification('DAYWELL', { body: fresh.length === 1 ? fresh[0].title : `${fresh.length} new items in the Action Center`, tag: 'daywell' });
  note.onclick = () => { window.focus(); location.hash = '#actions'; };
  refreshBadge().catch(() => {});
}
setInterval(() => announce().catch(() => {}), 5 * 60 * 1000);

function notificationControls() {
  if (!('Notification' in window)) return h('p', { class: 'meta' }, 'This browser does not offer notifications here (they need HTTPS or localhost).');
  const box = h('input', { type: 'checkbox' });
  box.checked = Notification.permission === 'granted' && localStorage.getItem('daywell-notify') === '1';
  box.addEventListener('change', run(async () => {
    if (box.checked && await Notification.requestPermission() !== 'granted') box.checked = false;
    localStorage.setItem('daywell-notify', box.checked ? '1' : '0');
  }));
  return h('div', {}, h('label', {}, box, ' Notify me about new suggestions while DAYWELL is open'),
    h('p', { class: 'meta' }, 'Checked every 5 minutes. Nothing is delivered when the page is closed.'));
}

async function weeklyDialog() {
  const w = await api('/api/daywell/weekly');
  const list = (title, items, fmt) => card(`${title} (${items.length})`, items.map((i) => h('div', { class: 'item' }, fmt(i))), 'None found.');
  dialog.replaceChildren(h('h2', {}, `Weekly review, ${when(w.from)} to ${when(w.to)}`), h('p', { class: 'meta' }, w.note), ...warnings(w.warnings),
    list('Completed tasks', w.completed_tasks, (t) => t.description), list('Pending work', w.pending_tasks, (t) => t.description),
    list('Past meetings', w.past_meetings, (e) => e.title), list('Upcoming commitments', w.upcoming_commitments, (e) => `${e.title}, ${when(e.start)}`),
    list('Unresolved conversations', w.unresolved_conversations, (m) => m.subject), list('Important developments', w.important_developments, (m) => m.subject),
    h('div', { class: 'row' }, h('button', { type: 'button', onclick: () => dialog.close() }, 'Close')));
  dialog.showModal();
}

const TITLES = { overview: 'Overview', inbox: 'Unified Inbox', calendar: 'Calendar', tasks: 'Tasks', knowledge: 'Knowledge Hub',
  memory: 'Personal Memory', activity: 'Agent Activity', actions: 'Action Center', integrations: 'Integrations', settings: 'Settings' };

let waitingCount = 0;
async function refreshBadge() {
  const { actions } = await api('/api/daywell/actions');
  const count = actions.filter((a) => a.status === 'pending').length;
  if (count !== waitingCount) { waitingCount = count; drawNav(document.getElementById('nav').dataset.key); }
}

function drawNav(key) {
  const nav = document.getElementById('nav');
  nav.dataset.key = key;
  nav.replaceChildren(...Object.entries(TITLES).map(([id, label]) =>
    h('a', { href: `#${id}`, 'aria-current': id === key ? 'page' : null }, label,
      id === 'actions' && waitingCount ? h('span', { class: 'badge', 'aria-label': `${waitingCount} waiting` }, String(waitingCount)) : null)));
}

let generation = 0;
async function render() {
  const [name, query] = (location.hash.slice(1) || 'overview').split('?');
  const key = Object.hasOwn(views, name) ? name : 'overview';
  const mine = ++generation;
  drawNav(key);
  document.title = `${TITLES[key]} · DAYWELL`;
  if (view.dataset.view !== key) view.replaceChildren(h('p', { class: 'meta' }, 'Loading…'));
  view.dataset.view = key;
  try {
    const nodes = await views[key](new URLSearchParams(query || ''));
    if (mine === generation) view.replaceChildren(...nodes.flat(2).filter(Boolean));
    refreshBadge().catch(() => {});
  } catch (error) {
    if (mine === generation) {
      view.replaceChildren(h('p', { class: 'error' }, `Could not load this page: ${error.message}`),
        h('button', { type: 'button', onclick: render }, 'Try again'));
    }
  }
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  localStorage.setItem('daywell-theme', next);
}

document.documentElement.dataset.theme = localStorage.getItem('daywell-theme')
  || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
document.getElementById('theme').addEventListener('click', toggleTheme);
window.addEventListener('hashchange', () => { if (dialog.open) dialog.close(); render(); });
render();
