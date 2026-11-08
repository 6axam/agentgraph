export const state = {
  commits: [], bySha: new Map(), layout: null, graphRevision: null,
  cards: new Map(), signatures: new Map(), known: new Set(), newCards: new Set(),
  scale: 1, x: 24, y: 24, query: '', branch: '', statusFilter: '', branchMembers: null,
  dragging: false, streamConnected: false, paused: false, source: null, selected: null, lineageEnabled: false, lineage: null,
  graphRequest: null, taskRequest: null, working: [], nodeSerial: 0, historyLimit: 200, colors: new Map(),
  isolationSignature: null, followFit: new URLSearchParams(location.search).get('follow') === '1',
};
