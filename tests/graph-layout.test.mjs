import test from 'node:test';
import assert from 'node:assert/strict';
import {layoutGraph, edgePath, colorForLane, assignLaneColors, CARD_WIDTH, CARD_HEIGHT} from '../frontend/graph-layout.js';

const commit = (sha, parents = [], branches = []) => ({sha, parents, branches});
const fixtures = {
  empty: [],
  linear: [commit('c', ['b'], ['main']), commit('b', ['a']), commit('a')],
  merge: [commit('m', ['b', 'f'], ['main']), commit('b', ['a']), commit('f', ['a'], ['feature']), commit('a')],
  octopus: [commit('m', ['a', 'b', 'c'], ['main']), commit('a', ['r']), commit('b', ['r']), commit('c', ['r']), commit('r')],
  truncated: [commit('c', ['outside'], ['main'])],
  detached: [commit('head', ['a']), commit('other', ['a'], ['origin/feature']), commit('a')],
};

for (const [name, commits] of Object.entries(fixtures)) {
  test(`${name}: edges, deterministic positions and card separation`, () => {
    const graph = layoutGraph(commits);
    assert.deepEqual(graph.edges.map(e => [e.child, e.parent]), commits.flatMap(c => c.parents.map(p => [c.sha, p])));
    assert.deepEqual([...graph.positions], [...layoutGraph(commits).positions]);
    const nodes = [...graph.positions.values()];
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      assert.ok(Math.abs(nodes[i].x - nodes[j].x) >= CARD_WIDTH || Math.abs(nodes[i].y - nodes[j].y) >= CARD_HEIGHT);
    }
    for (const edge of graph.edges) assert.equal(edge.missing, !graph.positions.has(edge.parent));
    for (const edge of graph.edges) if (!edge.missing) assert.ok(graph.positions.get(edge.parent).x < graph.positions.get(edge.child).x);
  });
}

test('merge parents use different lanes and lane colours are stable', () => {
  const graph = layoutGraph(fixtures.merge);
  assert.notEqual(graph.positions.get('b').lane, graph.positions.get('f').lane);
  assert.equal(colorForLane('feature'), colorForLane('feature'));
  assert.equal(colorForLane('main'), '#55d6a2');
});

test('branch colours are distinct and existing preferences survive new branches', () => {
  const keys = ['feature/a', 'feature/b', 'feature/c', 'feature/d', 'feature/e'];
  const colors = assignLaneColors(keys);
  assert.equal(new Set(keys.map(key => colors.get(key))).size, keys.length);
  const updated = assignLaneColors([...keys, 'feature/new'], Object.fromEntries(colors));
  for (const key of keys) assert.equal(colors.get(key), updated.get(key));
  assert.notEqual(updated.get('feature/new'), undefined);
  assert.equal(new Set([...updated.values()]).size, updated.size);
});

test('parallel branches sit above and below the main chain', () => {
  const graph = layoutGraph(fixtures.octopus);
  const main = graph.positions.get('m');
  assert.equal(graph.positions.get('a').y, main.y);
  assert.ok([graph.positions.get('b').y, graph.positions.get('c').y].some(y => y < main.y));
  assert.ok([graph.positions.get('b').y, graph.positions.get('c').y].some(y => y > main.y));
});

test('main is preferred over a newer master tip', () => {
  const graph = layoutGraph([commit('master-tip', ['root'], ['master']), commit('main-tip', ['root'], ['main']), commit('root')]);
  assert.equal(graph.positions.get('main-tip').main, true);
  assert.equal(graph.positions.get('master-tip').main, false);
});

function samplePath(path) {
  const tokens = path.match(/[MHVQC]|-?\d+(?:\.\d+)?/g);
  let x = 0, y = 0, i = 0;
  const points = [];
  const sample = fn => { for (let step = 1; step <= 20; step++) points.push(fn(step / 20)); };
  while (i < tokens.length) {
    const command = tokens[i++], startX = x, startY = y;
    if (command === 'M') { x = Number(tokens[i++]); y = Number(tokens[i++]); }
    else if (command === 'H') { x = Number(tokens[i++]); sample(t => [startX + (x - startX) * t, y]); }
    else if (command === 'V') { y = Number(tokens[i++]); sample(t => [x, startY + (y - startY) * t]); }
    else if (command === 'Q') {
      const cx = Number(tokens[i++]), cy = Number(tokens[i++]); x = Number(tokens[i++]); y = Number(tokens[i++]);
      sample(t => [(1-t)**2*startX + 2*(1-t)*t*cx + t*t*x, (1-t)**2*startY + 2*(1-t)*t*cy + t*t*y]);
    } else if (command === 'C') {
      const cx1 = Number(tokens[i++]), cy1 = Number(tokens[i++]), cx2 = Number(tokens[i++]), cy2 = Number(tokens[i++]);
      x = Number(tokens[i++]); y = Number(tokens[i++]);
      sample(t => [(1-t)**3*startX + 3*(1-t)**2*t*cx1 + 3*(1-t)*t*t*cx2 + t**3*x,
        (1-t)**3*startY + 3*(1-t)**2*t*cy1 + 3*(1-t)*t*t*cy2 + t**3*y]);
    } else throw new Error(`unexpected command ${command}`);
  }
  return points;
}

test('routed parent edges avoid other card interiors', () => {
  const commits = [commit('merge', ['main3', 'f2'], ['main']), commit('main3', ['main2']),
    commit('f2', ['f1'], ['feature']), commit('main2', ['main1']), commit('f1', ['main1']),
    commit('main1', ['root']), commit('root')];
  const graph = layoutGraph(commits);
  for (const [index, edge] of graph.edges.entries()) {
    if (edge.missing) continue;
    const points = samplePath(edgePath(graph.positions.get(edge.parent), graph.positions.get(edge.child), index));
    for (const [sha, card] of graph.positions) {
      if (sha === edge.parent || sha === edge.child) continue;
      assert.ok(points.every(([x, y]) => x <= card.x + 1 || x >= card.x + CARD_WIDTH - 1 ||
        y <= card.y + 1 || y >= card.y + CARD_HEIGHT - 1), `${edge.parent}->${edge.child} crosses ${sha}`);
    }
  }
});
