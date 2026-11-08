// Optional local diagnostics, enabled only with ?perf=1. No telemetry leaves
// the browser. Frame intervals are collected during and just after interaction.
const enabled = new URLSearchParams(location.search).get('perf') === '1';
const samples = [];
let firstRender = null;
let activeUntil = 0;
let previous = null;
let longTasks = 0;
let output = null;

export function markInteraction() {
  if (enabled) activeUntil = performance.now() + 350;
}

export function markFirstRender() {
  if (enabled && firstRender === null) firstRender = performance.now();
}

if (enabled) {
  output = document.createElement('output');
  output.id = 'perf-data';
  output.hidden = true;
  document.body.append(output);
  try {
    const observer = new PerformanceObserver(list => { longTasks += list.getEntries().length; });
    observer.observe({type: 'longtask', buffered: true});
  } catch { /* unsupported browser */ }
  const frame = now => {
    if (previous !== null && now <= activeUntil && now - previous < 1000) samples.push(now - previous);
    if (samples.length > 1000) samples.shift();
    previous = now;
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  setInterval(() => {
    const sorted = [...samples].sort((a, b) => a - b);
    const average = samples.length ? samples.reduce((sum, n) => sum + n, 0) / samples.length : null;
    output.dataset.metrics = JSON.stringify({firstRenderMs: firstRender, frameSamples: samples.length,
      frameP95Ms: sorted.length ? sorted[Math.ceil(sorted.length * .95) - 1] : null,
      fps: average ? 1000 / average : null, longTasks,
      commitCards: document.querySelectorAll('.commit-card').length,
      graphEdges: document.querySelectorAll('#links path').length});
  }, 500);
}
