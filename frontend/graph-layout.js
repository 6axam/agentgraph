// Git supplies commits newest first. Parents are placed left of their
// children; independent commits can occupy the same generation column.
export const CARD_WIDTH = 272;
export const CARD_HEIGHT = 150;
export const COLUMN_WIDTH = 340;
export const LANE_HEIGHT = 190;

export function layoutGraph(commits) {
  const bySha = new Map(commits.map(commit => [commit.sha, commit]));
  const main = new Set();
  let head = commits.find(commit => (commit.branches || []).includes('main')) ||
    commits.find(commit => (commit.branches || []).includes('master')) ||
    commits.find(commit => (commit.refs || []).some(ref => ref.kind === 'remote' && /\/(main|master)$/.test(ref.name)));
  while (head && !main.has(head.sha)) {
    main.add(head.sha);
    head = bySha.get((head.parents || [])[0]);
  }

  const active = [];
  const positions = new Map();
  const visualLanes = new Map();
  const generations = new Map();
  const occupied = new Map();
  for (const commit of [...commits].reverse()) {
    const parentRanks = (commit.parents || []).filter(parent => generations.has(parent)).map(parent => generations.get(parent));
    generations.set(commit.sha, parentRanks.length ? Math.max(...parentRanks) + 1 : 0);
  }
  let maxLane = 0;
  const freeLane = () => {
    const index = active.findIndex(slot => !slot);
    return index === -1 ? active.length : index;
  };
  const refKey = sha => {
    const refs = bySha.get(sha)?.branches || [];
    return refs.find(ref => ref === 'main' || ref === 'master') || refs[0] || `history:${sha}`;
  };

  commits.forEach((commit, index) => {
    let lane = active.findIndex(slot => slot?.sha === commit.sha);
    if (lane < 0) {
      lane = freeLane();
      active[lane] = {sha: commit.sha, key: refKey(commit.sha)};
    }
    const isMain = main.has(commit.sha);
    const key = isMain ? 'main' : active[lane].key;
    // Main occupies the middle lane. Other lineages are assigned alternately
    // above and below it, regardless of Git's order for parallel heads.
    if (!isMain && !visualLanes.has(key)) visualLanes.set(key, visualLanes.size + (main.size ? 1 : 0));
    let visualLane = isMain ? 0 : visualLanes.get(key);
    const generation = generations.get(commit.sha);
    const used = occupied.get(generation) || new Set();
    if (used.has(visualLane)) {
      visualLane = Math.max(maxLane + 1, main.size ? 1 : 0);
      while (used.has(visualLane)) visualLane++;
    }
    used.add(visualLane);
    occupied.set(generation, used);
    maxLane = Math.max(maxLane, visualLane);
    positions.set(commit.sha, {x: 42 + generation * COLUMN_WIDTH,
      y: 0, lane: visualLane, key, main: isMain});
    active[lane] = null;
    (commit.parents || []).forEach((parent, parentIndex) => {
      if (!bySha.has(parent) || active.some(slot => slot?.sha === parent)) return;
      const nextLane = parentIndex === 0 && !active[lane] ? lane : freeLane();
      active[nextLane] = {sha: parent, key: parentIndex === 0 ? key : refKey(parent)};
    });
  });

  const above = Math.ceil(maxLane / 2), below = Math.floor(maxLane / 2);
  const mainY = 36 + above * LANE_HEIGHT;
  for (const position of positions.values()) {
    const offset = position.lane === 0 ? 0 : position.lane % 2 ? -Math.ceil(position.lane / 2) : position.lane / 2;
    position.y = mainY + offset * LANE_HEIGHT;
  }

  const edges = [];
  for (const commit of commits) {
    for (const parent of commit.parents || []) {
      edges.push({child: commit.sha, parent, missing: !positions.has(parent)});
    }
  }
  const maxGeneration = Math.max(0, ...generations.values());
  return {positions, edges, mainY, width: Math.max(760, 84 + (maxGeneration + 1) * COLUMN_WIDTH),
    height: Math.max(500, 72 + (above + below) * LANE_HEIGHT + CARD_HEIGHT)};
}

// Short connections curve entirely through the gap between columns. Longer
// ones use an empty horizontal gap between lanes, with rounded turns. This
// keeps paths out of card interiors even when a parent skips generations.
export function edgePath(parent, child, index = 0) {
  const x1 = parent.x + CARD_WIDTH, y1 = parent.y + CARD_HEIGHT / 2;
  const x2 = child.x, y2 = child.y + CARD_HEIGHT / 2;
  const gap = x2 - x1;
  if (gap <= COLUMN_WIDTH - CARD_WIDTH + 1) {
    const bend = Math.max(8, gap / 2);
    return `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`;
  }
  const routeY = Math.min(parent.y, child.y) + CARD_HEIGHT + 12 + (index % 2) * 8;
  const firstDirection = Math.sign(routeY - y1) || 1;
  const lastDirection = Math.sign(y2 - routeY) || 1;
  return `M ${x1} ${y1} H ${x1 + 8} Q ${x1 + 16} ${y1} ${x1 + 16} ${y1 + firstDirection * 8} V ${routeY - firstDirection * 8} Q ${x1 + 16} ${routeY} ${x1 + 24} ${routeY} H ${x2 - 24} Q ${x2 - 16} ${routeY} ${x2 - 16} ${routeY + lastDirection * 8} V ${y2 - lastDirection * 8} Q ${x2 - 16} ${y2} ${x2 - 8} ${y2} H ${x2}`;
}

const palette = ['#62a8ff', '#fa8bab', '#f5bd59', '#a78bfa', '#48d6bd', '#ff916d', '#9bd46b', '#d28cff'];

function laneHash(key) {
  let hash = 2166136261;
  for (const char of key) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619) >>> 0;
  return hash;
}

export function colorForLane(key, colors) {
  if (key === 'main' || key === 'master') return '#55d6a2';
  return colors?.get(key) || palette[laneHash(key) % palette.length];
}

export function assignLaneColors(keys, previous = {}) {
  const names = [...new Set(keys)].filter(key => key !== 'main' && key !== 'master').sort();
  const assigned = new Map([['main', '#55d6a2']]);
  const used = new Set(['#55d6a2']);
  for (const name of names) {
    const color = previous[name];
    if (typeof color === 'string' && (/^#[0-9a-f]{6}$/i.test(color) || /^hsl\(\d{1,3} (60|70|80)% (55|65|75)%\)$/.test(color)) && !used.has(color)) {
      assigned.set(name, color); used.add(color);
    }
  }
  for (const name of names) {
    if (assigned.has(name)) continue;
    const start = laneHash(name) % palette.length;
    let color;
    for (let offset = 0; offset < palette.length; offset++) {
      const candidate = palette[(start + offset) % palette.length];
      if (!used.has(candidate)) { color = candidate; break; }
    }
    if (!color) {
      for (let index = 0; index < 3240; index++) {
        const hue = (laneHash(name) + index * 137) % 360;
        const saturation = 60 + Math.floor(index / 1080) * 10;
        const lightness = 55 + Math.floor(index / 360) % 3 * 10;
        const candidate = `hsl(${hue} ${saturation}% ${lightness}%)`;
        if (!used.has(candidate)) { color = candidate; break; }
      }
    }
    if (!color) color = palette[start]; // more lanes than distinct palette entries
    assigned.set(name, color); used.add(color);
  }
  return assigned;
}
