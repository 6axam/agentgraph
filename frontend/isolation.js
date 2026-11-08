import {escapeHTML as esc} from './api.js';
import {edgePath, colorForLane, CARD_WIDTH, CARD_HEIGHT} from './graph-layout.js';
import {layoutIsolated} from './isolation-layout.js';

const elements = new Map();
const signatures = new Map();

export function renderIsolation(tasks, graph) {
  const base = {...graph, width: graph.baseWidth, height: graph.baseHeight};
  const layout = layoutIsolated(tasks, base);
  graph.width = layout.width; graph.height = layout.height;
  const dag = document.querySelector('#dag');
  dag.style.width = `${layout.width}px`; dag.style.height = `${layout.height}px`;
  for (const selector of ['#links', '#isolated-links']) {
    const svg = document.querySelector(selector);
    svg.setAttribute('width', layout.width); svg.setAttribute('height', layout.height);
    svg.setAttribute('viewBox', `0 0 ${layout.width} ${layout.height}`);
  }
  const visible = new Set();
  for (const node of layout.nodes) {
    visible.add(node.id);
    let element = elements.get(node.id);
    if (!element) {
      element = document.createElement('article');
      element.className = 'isolated-card';
      element.dataset.overlayId = node.id;
      document.querySelector('#isolated-cards').append(element);
      elements.set(node.id, element);
    }
    const task = node.task, commit = node.commit, signature = JSON.stringify([task, commit]);
    if (signatures.get(node.id) !== signature) {
      const files = (task.files || []).map(item => item.path).filter(Boolean);
      const status = esc(task.status || 'unknown');
      element.innerHTML = node.kind === 'task'
        ? `<div class="card-head"><span class="sha">ISOLATED TASK</span><span class="badge">${status}</span></div><div class="subject">${esc(task.agent_id || 'OpenCode task')} · ${esc(task.task_id.slice(0, 13))}</div><div class="agent-line">${esc(task.model || 'model not reported')}</div><div class="agent-line">${esc(files.slice(0, 3).join(', ') || task.workspace_reason || 'Waiting for file changes')}</div><div class="agent-line">${task.base_visible ? 'Snapshot of project · application unknown' : 'Unlinked snapshot · application unknown'}</div>`
        : `<div class="card-head"><span class="sha">${esc(commit.short)}</span><span class="badge">ISOLATED COMMIT</span></div><div class="subject">${esc(commit.subject)}</div><div class="card-meta"><span class="plus">+${commit.stats?.insertions ?? '?'}</span><span class="minus">−${commit.stats?.deletions ?? '?'}</span><span>${commit.stats?.files ?? '?'} files</span></div><div class="agent-line">${esc(task.model || 'model not reported')}</div><div class="agent-line">Independent snapshot · not a project commit</div>`;
      signatures.set(node.id, signature);
    }
    element.style.left = `${node.x}px`; element.style.top = `${node.y}px`;
    element.style.setProperty('--branch-color', colorForLane(`task:${task.task_id}`));
    element.classList.toggle('active', node.kind === 'task' && ['running', 'started', 'queued'].includes(task.status));
  }
  for (const [id, element] of elements) if (!visible.has(id)) {element.remove(); elements.delete(id); signatures.delete(id);}
  const links = document.createDocumentFragment();
  for (const [index, link] of layout.links.entries()) {
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', edgePath(link.from, link.to, index));
    path.setAttribute('class', `isolated-edge ${link.kind}`);
    path.setAttribute('stroke', colorForLane(`task:${link.task_id}`));
    path.dataset.linkKind = link.kind;
    if (link.kind === 'parent') {path.dataset.child = link.child; path.dataset.parent = link.parent;}
    const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
    title.textContent = link.kind === 'parent' ? 'Actual parent in isolated repository' : link.kind === 'snapshot' ? 'Snapshot of project; not a Git parent' : 'Commit belongs to this isolated workspace';
    path.append(title); links.append(path);
  }
  document.querySelector('#isolated-links').replaceChildren(links);
  return {width: layout.width, height: layout.height};
}
