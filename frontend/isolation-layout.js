import {CARD_WIDTH, CARD_HEIGHT, COLUMN_WIDTH, LANE_HEIGHT} from './graph-layout.js';

// Isolated worktrees are a separate overlay. Only `parent` links are Git
// parent edges; `snapshot` and `workspace` links explicitly express context.
export function layoutIsolated(tasks, graph) {
  const nodes = [], links = [];
  const real = graph.positions;
  const bottom = Math.max(36, ...[...real.values()].map(position => position.y));
  let width = graph.width, height = graph.height;
  const sorted = [...tasks].sort((a, b) => `${a.task_id}:${a.attempt}`.localeCompare(`${b.task_id}:${b.attempt}`));
  sorted.forEach((task, row) => {
    const base = task.base_visible ? real.get(task.base_sha) : null;
    const taskKey = `task:${task.task_id}:${task.attempt}`;
    const y = bottom + (row + 1) * LANE_HEIGHT;
    const x = base ? base.x + COLUMN_WIDTH : graph.width + COLUMN_WIDTH / 2;
    const taskNode = {id: taskKey, kind: 'task', x, y, task};
    nodes.push(taskNode);
    if (base) links.push({kind: 'snapshot', from: base, to: taskNode, task_id: task.task_id});
    const commits = Array.isArray(task.commits) ? [...task.commits].reverse() : [];
    const commitPositions = new Map();
    commits.forEach((commit, index) => {
      const position = {id: `${taskKey}:commit:${commit.sha}`, kind: 'commit', x: x + (index + 1) * COLUMN_WIDTH,
        y, task, commit};
      nodes.push(position); commitPositions.set(commit.sha, position);
    });
    for (const commit of commits) {
      const target = commitPositions.get(commit.sha);
      const localParents = (commit.parents || []).filter(parent => commitPositions.has(parent));
      if (!localParents.length) links.push({kind: 'workspace', from: taskNode, to: target, task_id: task.task_id});
      for (const parent of localParents) links.push({kind: 'parent', from: commitPositions.get(parent), to: target,
        child: commit.sha, parent, task_id: task.task_id});
    }
    for (const node of nodes.filter(node => node.task === task)) {
      width = Math.max(width, node.x + CARD_WIDTH + 42);
      height = Math.max(height, node.y + CARD_HEIGHT + 42);
    }
  });
  return {nodes, links, width, height};
}
