export const NODE_WIDTH = 244;
export const NODE_HEIGHT = 122;

// Stable layered layout. Invalid cycles stay inspectable instead of hanging the UI.
export function layoutEntities(entities, view = 'agents') {
  const byId = new Map(entities.map(entity => [entity.id, entity]));
  const levels = new Map();
  function level(id, visiting = new Set()) {
    if (levels.has(id)) return levels.get(id);
    if (visiting.has(id)) return 0;
    const entity = byId.get(id);
    if (!entity) return -1;
    const next = new Set(visiting); next.add(id);
    const parents = view === 'agents' ? [entity.parent_id].filter(Boolean) : [...(entity.depends_on || []), entity.parent_id].filter(Boolean);
    const result = Math.min(100, 1 + Math.max(-1, ...parents.filter(parent => byId.has(parent)).map(parent => level(parent, next))));
    levels.set(id, result); return result;
  }
  const lanes = new Map();
  return new Map(entities.map(entity => {
    const column = level(entity.id);
    const row = lanes.get(column) || 0; lanes.set(column, row + 1);
    return [entity.id, {x: 60 + column * 330, y: 60 + row * 166}];
  }));
}

export function graphEdges(entities, view) {
  const ids = new Set(entities.map(entity => entity.id));
  return entities.flatMap(entity => {
    const edges = [];
    if (entity.parent_id && ids.has(entity.parent_id)) edges.push({from: entity.parent_id, to: entity.id, kind: 'delegation'});
    if (view === 'tasks') for (const id of entity.depends_on || []) {
      if (ids.has(id)) edges.push({from: id, to: entity.id, kind: 'dependency'});
    }
    return edges;
  });
}

export function fitViewport(positions, width, height) {
  if (!positions.size) return {x: 40, y: 40, scale: 1};
  const points = [...positions.values()];
  const minX = Math.min(...points.map(p => p.x)), minY = Math.min(...points.map(p => p.y));
  const maxX = Math.max(...points.map(p => p.x)) + NODE_WIDTH, maxY = Math.max(...points.map(p => p.y)) + NODE_HEIGHT;
  const scale = Math.max(.15, Math.min(1.15, (width - 90) / Math.max(1, maxX - minX), (height - 70) / Math.max(1, maxY - minY)));
  return {scale, x: (width - (maxX - minX) * scale) / 2 - minX * scale, y: (height - (maxY - minY) * scale) / 2 - minY * scale};
}
