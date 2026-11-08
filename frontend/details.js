import {getJSON, escapeHTML as esc} from './api.js';

const $ = selector => document.querySelector(selector);
let controller = null;
let selected = null;

function highlightDiff(value) {
  return esc(value).split('\n').map(line => `<span class="${line.startsWith('+') && !line.startsWith('+++') ? 'add' : line.startsWith('-') && !line.startsWith('---') ? 'del' : line.startsWith('@@') ? 'hunk' : ''}">${line}</span>`).join('\n');
}

export function closeDetails() {
  controller?.abort();
  selected = null;
  $('#detail-panel').classList.remove('open');
  $('#detail-backdrop').classList.remove('open');
}

export async function openDetails(commit) {
  controller?.abort();
  controller = new AbortController();
  const signal = controller.signal;
  selected = commit.sha;
  $('#detail-panel').classList.add('open');
  $('#detail-backdrop').classList.add('open');
  $('#details').innerHTML = '<p class="muted">Loading commit and diff…</p>';
  try {
    const data = await getJSON(`/api/commits/${encodeURIComponent(commit.sha)}`, signal);
    if (selected !== commit.sha) return;
    const item = data.commit, task = item.telemetry || {}, stats = item.stats || {};
    const rows = [['SHA', item.sha], ['Author', item.author], ['Date', item.date],
      ['Refs at tip', (item.branches || []).join(', ') || '—'],
      ['Changes', `${stats.files ?? '?'} files · +${stats.insertions ?? '?'} −${stats.deletions ?? '?'}`],
      ['Statistics', stats.relative_to === 'first_parent' ? 'relative to first parent' : stats.relative_to === 'empty_tree' ? 'relative to empty tree' : 'unavailable at shallow boundary'],
      ['Agent', task.agent_id], ['Model', task.model], ['Duration', task.duration_seconds == null ? null : `${Math.round(task.duration_seconds)}s`],
      ['Task status', task.status], ['Reviewer', task.reviewer], ['Outcome (reported)', task.outcome],
      ['Verification (reported)', task.verification], ['Checks (reported)', task.tests && (typeof task.tests === 'object' ? JSON.stringify(task.tests) : task.tests)],
      ['Retries', task.retries], ['Error', task.error]].filter(([, value]) => value != null)
      .map(([key, value]) => `<span class="label">${esc(key)}</span><span class="value">${esc(value)}</span>`).join('');
    const files = Array.isArray(data.changed_files) ? data.changed_files : [];
    const fileList = files.map(file => `<li><span class="sha">${esc(file.status)}</span> ${esc(file.path)}</li>`).join('');
    $('#details').innerHTML = `<h3 class="detail-title">${esc(item.subject)}</h3><div class="detail-grid">${rows}</div><details><summary>Changed files (${files.length}${data.files_truncated ? '+' : ''})</summary><ul class="file-list">${fileList || '<li>Unavailable or no changed files</li>'}</ul></details><h3>Diff</h3><pre class="diff">${highlightDiff(data.diff || '')}</pre><div id="diff-more"></div>`;
    let next = data.diff_next_offset;
    const more = $('#diff-more');
    async function loadMore() {
      if (next == null || selected !== commit.sha) return;
      more.textContent = 'Loading…';
      try {
        const page = await getJSON(`/api/commits/${encodeURIComponent(commit.sha)}?offset=${next}`, signal);
        if (selected !== commit.sha) return;
        $('#details .diff').insertAdjacentHTML('beforeend', highlightDiff(page.diff || ''));
        next = page.diff_next_offset;
        renderMore(page.diff_truncated);
      } catch (error) {
        if (error.name !== 'AbortError') more.textContent = `Could not load more diff: ${error.message}`;
      }
    }
    function renderMore(truncated) {
      more.innerHTML = next != null ? '<button type="button">Load more diff</button>' : truncated ? '<p class="muted">Diff exceeds the server limit.</p>' : '';
      more.querySelector('button')?.addEventListener('click', loadMore);
    }
    renderMore(data.diff_truncated);
  } catch (error) {
    if (error.name !== 'AbortError' && selected === commit.sha) $('#details').textContent = `Could not load commit: ${error.message}`;
  }
}
