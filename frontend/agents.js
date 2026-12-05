import {escapeHTML as esc} from './api.js';

const $ = selector => document.querySelector(selector);
const text = value => esc(value || 'unknown');

export function renderTasks(tasks, source, streamState, statusFilter = '') {
  const current = new Map();
  for (const task of tasks) {
    if (!task.demo && ['running', 'started'].includes(task.status)) {
      current.set(task.agent_id || `task:${task.task_id}`, task);
    }
  }
  $('#agents').innerHTML = [...current.values()].map(task =>
    `<div class="agent-card"><strong>${task.agent_id ? text(task.agent_id) : 'Agent not reported'}</strong><span class="status">${text(task.status)}</span><div class="muted">${text(task.model)} · ${text(task.task_id)}</div></div>`
  ).join('') || '<p class="muted">No confirmed active agents.</p>';
  $('#tasks').innerHTML = tasks.filter(task => !statusFilter || task.status === statusFilter).map(task =>
    `<div class="task"><strong>${text(task.task_id)}${task.demo ? ' <span class="badge demo">DEMO</span>' : ''}</strong><span class="status ${task.status === 'stale' ? 'stale' : ''}">${text(task.status)}</span><div class="muted">${text(task.agent_id)} · ${text(task.model)}${task.source ? ` · ${esc(task.source)}` : ''}<br>${(task.files || []).map(esc).join(', ') || 'No files recorded'}${task.stale_reason ? `<br>${esc(task.stale_reason)}` : ''}${task.error ? `<br>Error (reported): ${esc(task.error)}` : ''}${task.tests ? `<br>Checks (reported): ${esc(JSON.stringify(task.tests))}` : ''}${task.verification ? `<br>${esc(task.verification)}` : ''}</div></div>`
  ).join('') || '<p class="muted">No tasks recorded.</p>';
  const log = source?.status || 'unknown';
  $('#telemetry-health').textContent = `Stream: ${streamState} · log: ${log} · Bridge DB: ${source?.bridge?.record_source || 'unknown'}`;
}

export function renderWorking(working, error, truncated) {
  $('#working-count').textContent = working.length ? `(${working.length}${truncated ? '+' : ''})` : '';
  $('#working').innerHTML = working.map(item =>
    `<div class="task working-node"><strong>${text(item.file)}</strong><span class="status">${text(item.status)}${item.demo ? ' · DEMO' : ''}</span><div class="muted">${item.type === 'working_tree' ? 'Git working tree · uncommitted' : `${text(item.agent_id)} · ${text(item.task_id)}<br>${item.base_sha || item.head_sha ? 'Git context reported' : 'Unlinked task'}`}</div></div>`
  ).join('') || `<p class="muted">${error ? esc(error) : 'No uncommitted files reported.'}</p>`;
}
