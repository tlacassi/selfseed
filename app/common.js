const $ = id => document.getElementById(id);
const size = b => (b >= 1e12 ? (b / 1e12).toFixed(2) + ' {{TB}}' : b >= 1e9 ? (b / 1e9).toFixed(1) + ' {{GB}}' : (b / 1e6).toFixed(0) + ' {{MB}}').replace(' ', '\u00a0');
const speed = b => (b * 8 / 1e6).toFixed(1) + '\u00a0Mbit/s';

async function api(path, body) {
  const r = await fetch(path, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (r.status === 401) location.replace('/');
  const j = await r.json();
  if (!r.ok) throw new Error(j.error);
  return j;
}

function el(tag, text, cls) {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function row(...cells) {
  const tr = document.createElement('tr');
  for (const c of cells) {
    const td = document.createElement('td');
    td.append(c);
    tr.append(td);
  }
  return tr;
}

function button(label, action) {
  const b = el('button', label);
  b.type = 'button';
  b.onclick = () => action(b);
  return b;
}

$('logout').onclick = async () => { await api('/api/logout', {}); location.replace('/'); };

// --- custom cards
const shown = f => f.value === null ? '–' : f.format === 'bytes' ? size(f.value) : String(f.value);
function tile(label, f) {
  const d = el('div', label, 'stat');
  d.append(el('b', shown(f)));
  return d;
}

// --- look: sidebar, area chart and donut
const ICONS = {
  '/': 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  '/torrents': 'M12 4v11M7 10l5 5 5-5M5 20h14',
  '/storage': 'M4 6c0-3 16-3 16 0s-16 3-16 0zM4 6v12c0 3 16 3 16 0V6M4 12c0 3 16 3 16 0',
  '/advanced': 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4v6M9 14v6',
  '/account': 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.5-6 8-6s8 2 8 6'
};
const NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.append(e);
  return e;
}
for (const a of document.querySelectorAll('nav a')) {
  const icon = svg('svg', {viewBox: '0 0 24 24'});
  svg('path', {d: ICONS[a.getAttribute('href')]}, icon);
  a.prepend(icon);
}

// Cumulative curve. On hover onPoint(i) gets the point, then null on leave.
function areaChart(box, values, color, onPoint) {
  const W = 1000, H = 230, max = Math.max(1, ...values) * 1.08;
  const x = i => values.length < 2 ? 0 : i / (values.length - 1) * W;
  const y = v => H - 4 - v / max * (H - 12);
  const root = svg('svg', {viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'none'});
  const id = 'g' + box.id;
  const grad = svg('linearGradient', {id, x1: 0, y1: 0, x2: 0, y2: 1}, svg('defs', {}, root));
  svg('stop', {offset: 0, 'stop-color': color, 'stop-opacity': .28}, grad);
  svg('stop', {offset: 1, 'stop-color': color, 'stop-opacity': 0}, grad);
  for (const f of [.25, .5, .75, 1])
    svg('line', {x1: 0, x2: W, y1: H * f - 1, y2: H * f - 1, stroke: '#232327', 'vector-effect': 'non-scaling-stroke'}, root);
  const line = values.map((v, i) => (i ? 'L' : 'M') + x(i) + ' ' + y(v)).join(' ');
  svg('path', {d: `${line} L${x(values.length - 1)} ${H} L0 ${H} Z`, fill: `url(#${id})`}, root);
  svg('path', {d: line, fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'vector-effect': 'non-scaling-stroke'}, root);
  const cursor = svg('line', {y1: 0, y2: H, stroke: color, 'stroke-dasharray': '3 4', opacity: 0, 'vector-effect': 'non-scaling-stroke'}, root);
  root.onpointermove = e => {
    const r = root.getBoundingClientRect();
    const i = Math.max(0, Math.min(values.length - 1, Math.round((e.clientX - r.left) / r.width * (values.length - 1))));
    cursor.setAttribute('x1', x(i));
    cursor.setAttribute('x2', x(i));
    cursor.setAttribute('opacity', .6);
    onPoint(i);
  };
  root.onpointerleave = () => { cursor.setAttribute('opacity', 0); onPoint(null); };
  box.replaceChildren(root);
}

function donut(box, used, total) {
  const R = 80, C = 2 * Math.PI * R, share = Math.max(0, Math.min(1, used / total));
  const root = svg('svg', {viewBox: '0 0 190 190'});
  svg('circle', {cx: 95, cy: 95, r: R, fill: 'none', stroke: '#2a2a30', 'stroke-width': 16}, root);
  if (share > 0) svg('circle', {cx: 95, cy: 95, r: R, fill: 'none', stroke: '#3ee6a0', 'stroke-width': 16,
    'stroke-dasharray': `${share * C} ${C}`}, root);
  const middle = document.createElement('div');
  middle.append(el('b', Math.round(share * 100) + ' %'), el('span', '{{of quota}}', 'muted'));
  box.replaceChildren(root, middle);
}

// --- brand and permissions
const logo = svg('svg', {viewBox: '0 0 32 32', class: 'logo'});
svg('path', {d: 'M16 29V15'}, logo);
svg('path', {d: 'M16 18c0-7-5-10-12-10 0 7 5 10 12 10zM16 14c0-6 4-9 11-9 0 6-4 9-11 9z', class: 'leaf'}, logo);
document.querySelector('nav b').prepend(logo);
api('/api/me').then(me => document.body.classList.toggle('member', me.role !== 'admin'));
// A badge on Torrents when very good suggestions are waiting.
api('/api/suggest/count').then(r => {
  if (!r.good) return;
  const link = document.querySelector('nav a[href="/torrents"]');
  if (link) link.append(el('span', r.good, 'badge'));
}).catch(() => {});
