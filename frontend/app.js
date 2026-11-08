import {getJSON, escapeHTML as esc} from './api.js';
import {state} from './store.js';
import {layoutGraph, edgePath, colorForLane, assignLaneColors, CARD_WIDTH, CARD_HEIGHT} from './graph-layout.js';
import {renderTasks, renderWorking} from './agents.js';
import {openDetails, closeDetails} from './details.js';
import {markFirstRender, markInteraction} from './metrics.js';
import {renderIsolation} from './isolation.js';

const $ = selector => document.querySelector(selector);
const canvas = $('#canvas-wrap');
let tasks = [];
let visibleFrame = null;
let graphTimer = null;
let taskTimer = null;

function updateStatus() {
  renderTasks(tasks, state.source, state.paused ? 'paused' : state.streamConnected ? 'connected' : 'disconnected', state.statusFilter);
}

function graphBranches() {
  const refs = [...new Set(state.commits.flatMap(commit => commit.branches || []))].sort();
  const select = $('#branch-filter');
  const value = state.branch;
  select.innerHTML = '<option value="">All refs</option>' + refs.map(ref => `<option value="${esc(ref)}">${esc(ref)}</option>`).join('');
  state.branch = refs.includes(value) ? value : '';
  select.value = state.branch;
  updateBranchMembers();
}

function updateBranchMembers() {
  if (!state.branch) { state.branchMembers = null; return; }
  const pending = state.commits.filter(commit => (commit.branches || []).includes(state.branch)).map(commit => commit.sha);
  const members = new Set();
  while (pending.length) {
    const sha = pending.pop();
    if (members.has(sha)) continue;
    members.add(sha);
    for (const parent of state.bySha.get(sha)?.parents || []) pending.push(parent);
  }
  state.branchMembers = members;
}

function filtered(commit) {
  const query = state.query.trim().toLowerCase();
  const haystack = [commit.sha, commit.subject, commit.author, commit.telemetry?.agent_id,
    commit.telemetry?.model, ...(commit.branches || [])].join(' ').toLowerCase();
  return Boolean((query && !haystack.includes(query)) || (state.branchMembers && !state.branchMembers.has(commit.sha)) ||
    (state.statusFilter && (commit.telemetry?.status || 'unknown') !== state.statusFilter));
}

function cardMarkup(commit, position) {
  const telemetry = commit.telemetry || {}, stats = commit.stats || {};
  const attribution = telemetry.agent_id ? `${esc(telemetry.agent_id)}${telemetry.model ? ` · ${esc(telemetry.model)}` : ''}` : esc(commit.author || 'Unknown author');
  const duration = Number.isFinite(telemetry.duration_seconds) ? ` · ${Math.round(telemetry.duration_seconds)}s` : '';
  const refs = (commit.branches || []).map(name => `<span class="branch">${esc(name)}</span>`).join('');
  return `<div class="card-head"><span class="sha">${esc(commit.short)}</span><div class="badges">${position.main ? '<span class="badge main">MAIN</span>' : ''}${commit.head ? '<span class="badge">HEAD</span>' : ''}${commit.is_merge ? '<span class="badge merge">MERGE</span>' : ''}${telemetry.demo ? '<span class="badge demo">DEMO</span>' : ''}${telemetry.status ? `<span class="badge">${esc(telemetry.status)}</span>` : ''}</div></div><div class="subject">${esc(commit.subject || '(no subject)')}</div><div class="card-meta"><span class="plus">+${stats.insertions ?? '?'}</span><span class="minus">−${stats.deletions ?? '?'}</span><span>${stats.files ?? '?'} files</span></div><div class="agent-line">${attribution}${duration}</div>${refs ? `<div class="branch-row">${refs}</div>` : ''}`;
}

function renderVisible() {
  visibleFrame = null;
  if (!state.layout) return;
  const margin = 260;
  const left = -state.x / state.scale - margin, top = -state.y / state.scale - margin;
  const right = (canvas.clientWidth - state.x) / state.scale + margin;
  const bottom = (canvas.clientHeight - state.y) / state.scale + margin;
  const overview = $('#overview');
  const compact = state.scale < .08;
  overview.hidden = !compact;
  $('#overview-hint').hidden = !compact;
  if (compact) {
    for (const card of state.cards.values()) card.remove();
    state.cards.clear(); state.signatures.clear();
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    overview.width = Math.ceil(canvas.clientWidth * ratio);
    overview.height = Math.ceil(canvas.clientHeight * ratio);
    const context = overview.getContext('2d');
    context.setTransform(ratio * state.scale, 0, 0, ratio * state.scale, ratio * state.x, ratio * state.y);
    for (const commit of state.commits) {
      const position = state.layout.positions.get(commit.sha);
      if (position.x + CARD_WIDTH < left || position.x > right || position.y + CARD_HEIGHT < top || position.y > bottom) continue;
      context.globalAlpha = filtered(commit) || (state.lineage && !state.lineage.has(commit.sha)) ? .2 : .9;
      context.fillStyle = colorForLane(position.key, state.colors);
      context.fillRect(position.x, position.y, Math.max(CARD_WIDTH, 3 / state.scale), CARD_HEIGHT);
    }
    context.globalAlpha = 1;
    markFirstRender();
    return;
  }
  const visible = new Set();
  for (const commit of state.commits) {
    const position = state.layout.positions.get(commit.sha);
    if (position.x + CARD_WIDTH < left || position.x > right || position.y + CARD_HEIGHT < top || position.y > bottom) continue;
    visible.add(commit.sha);
    let card = state.cards.get(commit.sha);
    const signature = JSON.stringify([commit, position.key, position.main]);
    if (!card) {
      card = document.createElement('article');
      card.className = 'commit-card';
      card.dataset.sha = commit.sha;
      card.dataset.nodeId = String(++state.nodeSerial);
      card.tabIndex = 0;
      card.setAttribute('role', 'button');
      card.addEventListener('click', () => selectCommit(card.dataset.sha));
      card.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectCommit(card.dataset.sha); }
      });
      state.cards.set(commit.sha, card);
      $('#cards').append(card);
    }
    if (state.signatures.get(commit.sha) !== signature) {
      card.innerHTML = cardMarkup(commit, position);
      card.setAttribute('aria-label', `${commit.short} ${commit.subject}`);
      state.signatures.set(commit.sha, signature);
    }
    card.style.left = `${position.x}px`;
    card.style.top = `${position.y}px`;
    card.style.setProperty('--branch-color', colorForLane(position.key, state.colors));
    card.classList.toggle('main-card', position.main);
    card.classList.toggle('merge-card', commit.is_merge);
    card.classList.toggle('selected', state.selected === commit.sha);
    card.classList.toggle('filtered', filtered(commit));
    card.classList.toggle('lineage-dim', Boolean(state.lineage && !state.lineage.has(commit.sha)));
    if (state.newCards.delete(commit.sha)) {
      card.classList.add('enter');
      card.addEventListener('animationend', () => card.classList.remove('enter'), {once: true});
    }
  }
  for (const [sha, card] of state.cards) {
    if (!visible.has(sha)) { card.remove(); state.cards.delete(sha); state.signatures.delete(sha); }
  }
  markFirstRender();
}

function scheduleVisible() {
  if (visibleFrame == null) visibleFrame = requestAnimationFrame(renderVisible);
}

function drawEdges() {
  const svg = $('#links'), fragment = document.createDocumentFragment();
  const {positions, edges, width, height} = state.layout;
  svg.setAttribute('width', width); svg.setAttribute('height', height);
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  for (const [index, edge] of edges.entries()) {
    const from = positions.get(edge.child), to = positions.get(edge.parent);
    if (!from) continue;
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.dataset.child = edge.child; path.dataset.parent = edge.parent;
    path.setAttribute('class', `edge${from.main && to?.main ? ' main' : ''}${edge.missing ? ' missing' : ''}`);
    path.style.stroke = colorForLane(to && to.lane !== from.lane ? to.key : from.key, state.colors);
    if (!to) {
      const x = from.x, y = from.y + CARD_HEIGHT / 2;
      path.setAttribute('d', `M ${x} ${y} h -24`);
      const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      label.setAttribute('x', Math.max(2, x - 35)); label.setAttribute('y', from.y + CARD_HEIGHT + 16);
      label.setAttribute('class', 'edge-label'); label.textContent = `parent ${edge.parent.slice(0, 8)} outside window`;
      fragment.append(label);
    } else {
      path.setAttribute('d', edgePath(to, from, index));
    }
    fragment.append(path);
  }
  svg.replaceChildren(fragment);
}

function selectCommit(sha) {
  const commit = state.bySha.get(sha);
  if (!commit) return;
  state.selected = sha;
  updateLineage();
  scheduleVisible();
  openDetails(commit);
}

function updateLineage() {
  state.lineage = null;
  if (state.lineageEnabled && state.selected && state.bySha.has(state.selected)) {
    const children = new Map();
    for (const commit of state.commits) for (const parent of commit.parents || []) {
      if (!children.has(parent)) children.set(parent, []);
      children.get(parent).push(commit.sha);
    }
    const walk = (pending, neighbours) => {
      const visited = new Set();
      while (pending.length) {
        const sha = pending.pop();
        if (visited.has(sha)) continue;
        visited.add(sha);
        pending.push(...neighbours(sha));
      }
      return visited;
    };
    const ancestors = walk([state.selected], sha => state.bySha.get(sha)?.parents || []);
    const descendants = walk([state.selected], sha => children.get(sha) || []);
    state.lineage = new Set([...ancestors, ...descendants]);
  }
  document.querySelectorAll('#links path').forEach(path => {
    path.classList.toggle('lineage-dim', Boolean(state.lineage && !(state.lineage.has(path.dataset.child) && state.lineage.has(path.dataset.parent))));
  });
  scheduleVisible();
}

function applyTransform() {
  $('#dag').style.transform = `translate(${state.x}px,${state.y}px) scale(${state.scale})`;
  const percent = state.scale * 100;
  $('#zoom-reset').textContent = `${percent < 1 ? percent.toFixed(2) : Math.round(percent)}%`;
  $('#overview-hint').textContent = `${state.commits.length} commits · zoom in to inspect`;
  scheduleVisible();
}

function zoomAt(clientX, clientY, factor) {
  const rect = canvas.getBoundingClientRect();
  const x = clientX - rect.left, y = clientY - rect.top;
  const next = Math.max(.001, Math.min(2.5, state.scale * factor));
  state.x = x - (x - state.x) * next / state.scale;
  state.y = y - (y - state.y) * next / state.scale;
  state.scale = next;
  applyTransform();
}

function zoomCenter(factor) {
  markInteraction();
  const rect = canvas.getBoundingClientRect();
  zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, factor);
}

function fitGraph() {
  if (!state.layout) return;
  markInteraction();
  state.scale = Math.max(.001, Math.min(1, (canvas.clientWidth - 40) / state.layout.width,
    (canvas.clientHeight - 40) / state.layout.height));
  state.x = Math.max(20, (canvas.clientWidth - state.layout.width * state.scale) / 2);
  const desiredY = canvas.clientHeight / 2 - (state.layout.mainY + CARD_HEIGHT / 2) * state.scale;
  const bottomLimit = canvas.clientHeight - state.layout.height * state.scale - 20;
  state.y = Math.max(20, Math.min(Math.max(20, bottomLimit), desiredY));
  applyTransform();
}

async function refreshGraph() {
  state.graphRequest?.abort();
  const controller = new AbortController(); state.graphRequest = controller;
  try {
    const graph = await getJSON(`/api/graph?limit=${state.historyLimit}`, controller.signal);
    if (!Array.isArray(graph.commits)) throw new Error('Invalid graph response');
    const initial = state.graphRevision === null;
    const changed = graph.revision !== state.graphRevision;
    let anchor = null;
    if (changed && !initial && state.layout) {
      const centerX = (canvas.clientWidth / 2 - state.x) / state.scale;
      const centerY = (canvas.clientHeight / 2 - state.y) / state.scale;
      let distance = Infinity;
      for (const [sha, position] of state.layout.positions) {
        const dx = position.x + CARD_WIDTH / 2 - centerX, dy = position.y + CARD_HEIGHT / 2 - centerY;
        const candidate = dx * dx + dy * dy;
        if (candidate < distance) {distance = candidate; anchor = {sha, x: position.x, y: position.y};}
      }
    }
    if (changed && state.graphRevision !== null) {
      for (const commit of graph.commits) if (!state.known.has(commit.sha)) state.newCards.add(commit.sha);
    }
    state.commits = graph.commits;
    state.bySha = new Map(graph.commits.map(commit => [commit.sha, commit]));
    for (const commit of graph.commits) state.known.add(commit.sha);
    state.working = Array.isArray(graph.working) ? graph.working : [];
    $('#repo').textContent = `${graph.repo || 'Repository'}${graph.head_ref ? ` · ${graph.head_ref}` : graph.head ? ' · detached HEAD' : ' · no commits'}`;
    $('#health').textContent = 'Git: synced';
    if (changed) {
      state.graphRevision = graph.revision;
      state.layout = layoutGraph(state.commits);
      state.layout.baseWidth = state.layout.width; state.layout.baseHeight = state.layout.height;
      const colorKey = `agentgraph:lane-colors:${graph.repo_id || graph.repo}`;
      let saved = {};
      try { saved = JSON.parse(localStorage.getItem(colorKey) || '{}'); } catch { saved = {}; }
      if (!saved || typeof saved !== 'object' || Array.isArray(saved)) saved = {};
      state.colors = assignLaneColors([...state.layout.positions.values()].map(position => position.key), saved);
      try { localStorage.setItem(colorKey, JSON.stringify({...saved, ...Object.fromEntries(state.colors)})); } catch { /* storage is optional */ }
      $('#dag').style.width = `${state.layout.width}px`; $('#dag').style.height = `${state.layout.height}px`;
      drawEdges(); graphBranches(); updateLineage();
      const relocated = anchor && state.layout.positions.get(anchor.sha);
      if (relocated) {
        state.x += (anchor.x - relocated.x) * state.scale;
        state.y += (anchor.y - relocated.y) * state.scale;
        applyTransform();
      }
      if (initial && graph.head && state.layout.positions.has(graph.head)) {
        const head = state.layout.positions.get(graph.head);
        const smallFit = Math.min(1, (canvas.clientWidth - 40) / state.layout.width,
          (canvas.clientHeight - 40) / state.layout.height);
        if (new URLSearchParams(location.search).get('fit') === '1') {
          fitGraph();
        } else if (state.commits.length <= 5 && smallFit >= .65) {
          state.scale = smallFit;
          state.x = Math.max(20, (canvas.clientWidth - state.layout.width * state.scale) / 2);
          state.y = canvas.clientHeight / 2 - (state.layout.mainY + CARD_HEIGHT / 2) * state.scale;
        } else {
          state.x = Math.min(24, canvas.clientWidth - head.x - CARD_WIDTH - 40);
          state.y = canvas.clientHeight / 2 - head.y - CARD_HEIGHT / 2;
        }
        applyTransform();
      }
    }
    const isolated = Array.isArray(graph.isolated) ? graph.isolated : [];
    const isolationSignature = JSON.stringify(isolated);
    if (changed || isolationSignature !== state.isolationSignature) {
      state.isolationSignature = isolationSignature;
      renderIsolation(isolated, state.layout);
      if (state.followFit || (initial && new URLSearchParams(location.search).get('fit') === '1')) fitGraph();
    }
    renderWorking(state.working, graph.working_tree_error, graph.working_tree_truncated);
    $('#more-history').hidden = state.historyLimit >= 2000 || !state.commits.some(commit => (commit.missing_parents || []).length);
    $('#empty-graph').hidden = state.commits.length > 0;
    scheduleVisible();
  } catch (error) {
    if (error.name !== 'AbortError') $('#health').textContent = `Git: ${error.message}`;
  }
}

async function refreshTasks() {
  state.taskRequest?.abort();
  const controller = new AbortController(); state.taskRequest = controller;
  try {
    const result = await getJSON('/api/tasks', controller.signal);
    if (!Array.isArray(result.tasks)) throw new Error('Invalid task response');
    tasks = result.tasks; state.source = result.source; updateStatus();
  } catch (error) {
    if (error.name !== 'AbortError') { state.source = {status: 'unavailable'}; updateStatus(); }
  }
}

function scheduleRefresh() {
  if (state.paused) return;
  if (taskTimer == null) taskTimer = setTimeout(() => {taskTimer = null; refreshTasks();}, 250);
  if (graphTimer == null) graphTimer = setTimeout(() => {graphTimer = null; refreshGraph();}, 500);
}

$('#refresh').addEventListener('click', () => {refreshGraph(); refreshTasks();});
$('#search').addEventListener('input', event => {state.query = event.target.value; scheduleVisible();});
$('#branch-filter').addEventListener('change', event => {state.branch = event.target.value; updateBranchMembers(); scheduleVisible();});
$('#status-filter').addEventListener('change', event => {state.statusFilter = event.target.value; updateStatus(); scheduleVisible();});
$('#lineage').addEventListener('click', event => {
  state.lineageEnabled = !state.lineageEnabled;
  event.currentTarget.setAttribute('aria-pressed', String(state.lineageEnabled));
  updateLineage();
});
$('#zoom-in').addEventListener('click', () => zoomCenter(1.2));
$('#zoom-out').addEventListener('click', () => zoomCenter(1 / 1.2));
$('#zoom-reset').addEventListener('click', () => {state.scale = 1; state.x = 24; state.y = 24; applyTransform();});
$('#fit').addEventListener('click', fitGraph);
$('#more-history').addEventListener('click', () => {state.historyLimit = Math.min(2000, state.historyLimit + 200); refreshGraph();});
$('#close-detail').addEventListener('click', closeDetails);
$('#detail-backdrop').addEventListener('click', closeDetails);
canvas.addEventListener('wheel', event => {event.preventDefault(); state.followFit = false; markInteraction(); zoomAt(event.clientX, event.clientY, event.deltaY < 0 ? 1.1 : 1 / 1.1);}, {passive: false});
canvas.addEventListener('pointerdown', event => {
  if (!event.isPrimary || event.button !== 0) return;
  state.followFit = false;
  markInteraction();
  state.pointerDown = true;
  state.suppressClick = false;
  state.pointerOrigin = [event.clientX, event.clientY];
  state.dragStart = [event.clientX - state.x, event.clientY - state.y];
});
canvas.addEventListener('pointermove', event => {
  if (!state.pointerDown) return;
  if (!state.dragging && Math.hypot(event.clientX - state.pointerOrigin[0], event.clientY - state.pointerOrigin[1]) >= 4) {
    state.dragging = true;
    canvas.classList.add('panning');
    canvas.setPointerCapture(event.pointerId);
  }
  if (!state.dragging) return;
  markInteraction();
  state.x = event.clientX - state.dragStart[0]; state.y = event.clientY - state.dragStart[1]; applyTransform();
});
function finishPan() {
  if (state.dragging) state.suppressClick = true;
  state.pointerDown = false; state.dragging = false; canvas.classList.remove('panning');
}
for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) canvas.addEventListener(name, finishPan);
window.addEventListener('pointerup', finishPan);
canvas.addEventListener('click', event => {
  if (state.suppressClick) { event.preventDefault(); event.stopPropagation(); state.suppressClick = false; }
}, true);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    if ($('#detail-panel').classList.contains('open')) closeDetails();
    else {state.selected = null; updateLineage();}
  }
  if (event.target.matches('input, select, textarea')) return;
  if (event.key === '+') zoomCenter(1.2);
  if (event.key === '-') zoomCenter(1 / 1.2);
});
window.addEventListener('resize', scheduleVisible);
if (matchMedia('(max-width: 700px)').matches) {
  document.querySelectorAll('.sidebar details').forEach(section => {section.open = false;});
}

let stream = null;
function connectStream() {
  const connection = new EventSource('/api/events/stream');
  stream = connection;
  connection.onopen = () => {if (stream === connection) {state.streamConnected = true; updateStatus();}};
  connection.onerror = () => {if (stream === connection) {state.streamConnected = false; updateStatus();}};
  connection.onmessage = scheduleRefresh;
  connection.addEventListener('snapshot', scheduleRefresh);
  connection.addEventListener('resync', scheduleRefresh);
  connection.addEventListener('bridge', scheduleRefresh);
  connection.addEventListener('git', scheduleRefresh);
}
$('#live-toggle').addEventListener('click', event => {
  state.paused = !state.paused;
  event.currentTarget.textContent = state.paused ? 'Resume live' : 'Pause live';
  event.currentTarget.setAttribute('aria-pressed', String(state.paused));
  if (state.paused) {
    stream?.close(); stream = null; state.streamConnected = false;
    clearTimeout(taskTimer); clearTimeout(graphTimer); taskTimer = graphTimer = null;
    state.graphRequest?.abort(); state.taskRequest?.abort();
  } else {
    connectStream(); refreshGraph(); refreshTasks();
  }
  updateStatus();
});
connectStream();
refreshGraph(); refreshTasks();
setInterval(() => {if (!state.paused) {refreshGraph(); if (!state.streamConnected) refreshTasks();}}, 10000);
setInterval(() => {if (!state.paused) refreshTasks();}, 30000);
