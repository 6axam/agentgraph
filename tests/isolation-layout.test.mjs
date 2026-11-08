import test from 'node:test';
import assert from 'node:assert/strict';
import {layoutGraph} from '../frontend/graph-layout.js';
import {layoutIsolated} from '../frontend/isolation-layout.js';

test('isolated workspace links are separate from real Git parent edges', () => {
  const graph = layoutGraph([{sha: 'head', parents: ['base'], branches: ['main']}, {sha: 'base', parents: [], branches: []}]);
  const tasks = [{task_id: 'one', attempt: '1', base_sha: 'head', base_visible: true,
    commits: [{sha: 'isolated-child', parents: ['isolated-root']}, {sha: 'isolated-root', parents: ['snapshot-root']}]},
    {task_id: 'two', attempt: '1', base_sha: null, base_visible: false, commits: []}];
  const overlay = layoutIsolated(tasks, graph);
  assert.equal(overlay.nodes.filter(node => node.kind === 'task').length, 2);
  assert.equal(overlay.links.filter(link => link.kind === 'snapshot').length, 1);
  assert.deepEqual(overlay.links.filter(link => link.kind === 'parent').map(({child, parent}) => [child, parent]),
    [['isolated-child', 'isolated-root']]);
  assert.equal(graph.edges.length, 1);
  assert.equal(overlay.links.some(link => link.kind === 'snapshot' && link.task_id === 'two'), false);
});
