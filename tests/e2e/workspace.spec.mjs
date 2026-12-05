import { test, expect } from './fixtures.mjs';

const entity = (response, kind) => response[kind] || response;

test('preserves real Git history, diff inspection and live SSE updates', async ({ page, platform }) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`${platform.url}/git.html`);
  await expect(page.locator('#cards .commit-card')).toHaveCount(1);
  await expect(page.locator('#cards')).toContainText('E2E fixture baseline');
  await page.locator('#cards .commit-card').click();
  await expect(page.locator('#detail-panel')).toHaveClass(/open/);
  await expect(page.locator('#details')).toContainText('README.md');
  await page.locator('#close-detail').click();
  const before = await page.locator('#zoom-reset').textContent();
  await page.getByRole('button', { name: 'Zoom in', exact: true }).click();
  await expect(page.locator('#zoom-reset')).not.toHaveText(before);
  await platform.commitFile('implementation.txt', 'Real Git fixture change; execution remains simulated.\n', 'E2E real Git update');
  await expect(page.locator('#cards .commit-card')).toHaveCount(2);
  await expect(page.locator('#cards')).toContainText('E2E real Git update');
  expect(errors).toEqual([]);
});

async function createDialog(page, trigger, values) {
  await page.locator(trigger).click();
  const dialog = page.locator('#entity-dialog');
  await expect(dialog).toBeVisible();
  for (const [name, value] of Object.entries(values)) {
    const field = dialog.locator(`[name="${name}"]`);
    if (await field.evaluate(node => node.tagName === 'SELECT')) await field.selectOption(String(value));
    else await field.fill(String(value));
  }
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog).not.toBeVisible();
}

test('creates and runs a mock workflow, edits agent configuration, and restores after restart', async ({ page, platform }, testInfo) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(platform.url);
  await expect(page.locator('#connection-status')).not.toHaveText('Connecting');
  await expect(page.locator('.simulation')).toContainText('SIMULATION');

  await createDialog(page, '#new-session', { name: 'E2E simulation session' });
  await createDialog(page, '#new-agent', { name: 'E2E engineer' });
  let state = await platform.state();
  const session = state.sessions.find(item => item.name === 'E2E simulation session');
  const agent = state.agents.find(item => item.name === 'E2E engineer');
  expect(session).toBeTruthy();
  expect(agent).toBeTruthy();
  await page.locator(`#graph-nodes .graph-node[data-id="${agent.id}"]`).click();
  const prompt = 'SIMULATION: verify the isolated engineering workflow.';
  await page.locator('#agent-config-form [name="master_prompt"]').fill(prompt);
  await page.getByRole('button', { name: 'Save configuration', exact: true }).click();
  await expect.poll(async () => (await platform.state()).agents.find(item => item.id === agent.id).config.master_prompt).toBe(prompt);

  await createDialog(page, '#new-task', { title: 'E2E simulated implementation', agent_id: agent.id });
  state = await platform.state();
  const task = state.tasks.find(item => item.title === 'E2E simulated implementation');
  expect(task.session_id).toBe(session.id);
  await page.locator('[data-view="tasks"]').click();
  await expect(page.locator(`#graph-nodes .graph-node[data-id="${task.id}"]`)).toBeVisible();
  await page.locator('[data-session-action="start"]').click();
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === task.id).status).toBe('completed');
  await expect(page.locator('#metrics')).toContainText('0.00');
  expect((await platform.state()).metrics.input_tokens).toBeGreaterThan(0);
  await expect(page.locator('#dock-content')).toContainText(/simulation|mock/i);
  await page.screenshot({ path: testInfo.outputPath('workspace.png') });

  await platform.restart();
  await page.goto(platform.url);
  await expect(page.locator('#task-list')).toContainText('E2E simulated implementation');
  const restored = await platform.state();
  expect(restored.tasks.find(item => item.id === task.id).status).toBe('completed');
  expect(restored.agents.find(item => item.id === agent.id).config.master_prompt).toBe(prompt);
  expect(restored.metrics.input_tokens).toBeGreaterThan(0);

  await page.locator('[data-view="git"]').click();
  const git = page.frameLocator('#git-frame');
  await expect(git.locator('#cards .commit-card')).toHaveCount(1);
  await expect(git.locator('#cards')).toContainText('E2E fixture baseline');
  await git.locator('#cards .commit-card').click();
  await expect(git.locator('#detail-panel')).toHaveClass(/open/);
  expect(errors).toEqual([]);
});

test('visualizes dependency edges and exercises cancel and retry controls', async ({ page, platform }) => {
  const session = entity(await platform.mutate('/sessions', { name: 'DAG simulation', max_parallel: 2 }), 'session');
  const agent = entity(await platform.mutate('/agents', { name: 'DAG mock worker' }), 'agent');
  const first = entity(await platform.mutate('/tasks', {
    session_id: session.id, agent_id: agent.id, title: 'Long simulated predecessor', mock: { duration_ms: 3000 },
  }), 'task');
  const second = entity(await platform.mutate('/tasks', {
    session_id: session.id, agent_id: agent.id, title: 'Dependent simulated task', depends_on: [first.id],
  }), 'task');
  await page.goto(platform.url);
  await page.locator('#session-select').selectOption(session.id);
  await page.locator('[data-view="tasks"]').click();
  await expect(page.locator('#graph-nodes .graph-node')).toHaveCount(2);
  await expect(page.locator('#edge-paths path')).toHaveCount(1);
  await page.locator('[data-session-action="start"]').click();
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === first.id).status).toBe('running');
  expect((await platform.state()).tasks.find(item => item.id === second.id).status).not.toBe('running');
  await page.locator(`#graph-nodes .graph-node[data-id="${first.id}"]`).click();
  await page.locator('[data-task-action="cancel"]').click();
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === first.id).status).toBe('cancelled');
  await page.locator('[data-task-action="retry"]').click();
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === first.id).attempt).toBe(2);
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === first.id).status).toBe('completed');
  // Retry of a failed dependency must make its dependent runnable again.
  const current = (await platform.state()).tasks.find(item => item.id === second.id);
  if (['failed', 'cancelled', 'blocked'].includes(current.status)) await platform.mutate(`/tasks/${second.id}/retry`);
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === second.id).status).toBe('completed');
});

test('streams recursive mock delegation into both DAG views', async ({ page, platform }, testInfo) => {
  const session = await platform.mutate('/sessions', { name: 'Recursive simulation', max_depth: 2, max_parallel: 2 });
  const agent = await platform.mutate('/agents', { name: 'SIMULATION recursive coordinator' });
  await platform.mutate('/tasks', {
    session_id: session.id, agent_id: agent.id, title: 'SIMULATION recursive root',
    mock: { duration_ms: 30, delegate: [{ title: 'SIMULATION recursive child', mock: {
      duration_ms: 30, delegate: [{ title: 'SIMULATION recursive grandchild', mock: { duration_ms: 30 } }],
    } }] },
  });
  await page.goto(platform.url);
  await page.locator('#session-select').selectOption(session.id);
  await page.locator('[data-session-action="start"]').click();
  await expect.poll(async () => {
    const state = await platform.state();
    return state.tasks.length === 3 && state.tasks.every(task => task.status === 'completed');
  }).toBe(true);
  await expect(page.locator('#graph-nodes .graph-node')).toHaveCount(3);
  await expect(page.locator('#edge-paths path')).toHaveCount(2);
  await page.locator('#fit-view').click();
  await page.screenshot({ path: testInfo.outputPath('agent-dag.png') });
  await page.locator('[data-view="tasks"]').click();
  await expect(page.locator('#graph-nodes .graph-node')).toHaveCount(3);
  await expect(page.locator('#edge-paths path')).toHaveCount(2);
  await expect(page.locator('#graph-nodes')).toContainText('SIMULATION recursive grandchild');
  await page.locator('#fit-view').click();
  const grandchild = (await platform.state()).tasks.find(task => task.depth === 2);
  await page.locator(`#task-list [data-select-id="${grandchild.id}"]`).click();
  await page.screenshot({ path: testInfo.outputPath('orchestration-workspace.png') });
});

test('recovers an active execution after process loss and requires an explicit retry', async ({ page, platform }) => {
  const session = await platform.mutate('/sessions', { name: 'Crash recovery simulation' });
  const agent = await platform.mutate('/agents', { name: 'SIMULATION recovery worker' });
  const task = await platform.mutate('/tasks', {
    session_id: session.id, agent_id: agent.id, title: 'SIMULATION interrupted execution', mock: { duration_ms: 3000 },
  });
  await platform.mutate(`/sessions/${session.id}/start`);
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === task.id).status).toBe('running');
  await platform.restart({ crash: true });
  await page.goto(platform.url);
  const recovered = await platform.state();
  expect(recovered.sessions.find(item => item.id === session.id).status).toBe('stopped');
  expect(recovered.tasks.find(item => item.id === task.id).status).toBe('interrupted');
  expect(recovered.metrics.running_tasks).toBe(0);
  expect(recovered.metrics.input_tokens).toBeGreaterThan(0);
  await page.locator('[data-view="tasks"]').click();
  await page.locator(`#graph-nodes .graph-node[data-id="${task.id}"]`).click();
  await expect(page.locator('#inspector-content')).toContainText('interrupted');
  await expect(page.locator('#inspector-content')).toContainText('explicit retry required');
  await page.locator('[data-task-action="retry"]').click();
  await expect.poll(async () => (await platform.state()).tasks.find(item => item.id === task.id).status).toBe('completed');
  expect((await platform.state()).tasks.find(item => item.id === task.id).attempt).toBe(2);
});

test('keeps graph navigation and node placement usable, and stores local catalog records', async ({ page, platform }) => {
  const agent = entity(await platform.mutate('/agents', { name: 'Navigator simulation worker' }), 'agent');
  await page.goto(platform.url);
  const node = page.locator(`#graph-nodes .graph-node[data-id="${agent.id}"]`);
  await expect(node).toBeVisible();
  await expect(page.locator('#minimap rect')).not.toHaveCount(0);
  const beforeZoom = await page.locator('#zoom-level').textContent();
  await page.locator('#zoom-in').click();
  await expect(page.locator('#zoom-level')).not.toHaveText(beforeZoom);
  await page.locator('#fit-view').click();
  const before = await node.boundingBox();
  await page.mouse.move(before.x + 30, before.y + 25);
  await page.mouse.down();
  await page.mouse.move(before.x + 130, before.y + 75, { steps: 10 });
  await page.mouse.up();
  const after = await node.boundingBox();
  expect(Math.abs(after.x - before.x)).toBeGreaterThan(50);
  const savedPlacement = await node.evaluate(element => [element.style.left, element.style.top]);
  await page.reload();
  await expect(node).toBeVisible();
  expect(await node.evaluate(element => [element.style.left, element.style.top])).toEqual(savedPlacement);
  const world = page.locator('#graph-world');
  const beforePan = await world.getAttribute('style');
  const canvas = await page.locator('#graph-canvas').boundingBox();
  await page.mouse.move(canvas.x + 20, canvas.y + canvas.height - 30);
  await page.mouse.down();
  await page.mouse.move(canvas.x + 80, canvas.y + canvas.height - 80, { steps: 6 });
  await page.mouse.up();
  await expect(world).not.toHaveAttribute('style', beforePan);
  const beforeMap = await world.getAttribute('style');
  await page.locator('#minimap').click({ position: { x: 30, y: 30 } });
  await expect(world).not.toHaveAttribute('style', beforeMap);

  await page.locator('[data-catalog="skills"]').click();
  const catalog = page.locator('#catalog-dialog');
  await expect(catalog).toBeVisible();
  await catalog.locator('[name="id"]').fill('e2e-skill');
  await catalog.locator('[name="record"]').fill(JSON.stringify({ name: 'E2E simulation skill', content: '# SKILL.md\nMock validation only.' }));
  await catalog.getByRole('button', { name: 'Save record', exact: true }).click();
  await expect.poll(async () => (await platform.state()).catalog.skills.some(item => item.id === 'e2e-skill')).toBe(true);
  await expect(catalog.locator('#catalog-items')).toContainText('E2E simulation skill');
  await page.locator('#close-catalog').click();
  await page.locator('[data-dock="terminal"]').click();
  await page.getByRole('textbox', { name: 'Simulation console command' }).fill('status');
  await page.getByRole('textbox', { name: 'Simulation console command' }).press('Enter');
  await expect(page.locator('#dock-content')).toContainText('SIMULATION:');
});

test('confirms real local worktree creation, isolated integration and clean removal', async ({ page, platform, request }) => {
  const agent = await platform.mutate('/agents', { name: 'SIMULATION agent with explicit real Git controls' });
  const mainHead = platform.git('rev-parse', 'HEAD');
  const worktrees = async () => {
    const response = await request.get(`${platform.url}/api/v1/git/worktrees`);
    expect(response.ok(), await response.text()).toBeTruthy();
    return (await response.json()).worktrees;
  };
  const confirm = async selector => {
    await page.locator(selector).click();
    const dialog = page.locator('#entity-dialog');
    await expect(dialog).toContainText('REAL LOCAL GIT OPERATION');
    await dialog.getByRole('button', { name: 'Confirm local Git action', exact: true }).click();
    await expect(dialog).not.toBeVisible();
  };
  await page.goto(platform.url);
  await page.locator(`#graph-nodes .graph-node[data-id="${agent.id}"]`).click();
  await expect(page.locator('#git-properties')).toContainText('REAL LOCAL GIT');
  await page.locator('#git-create-worktree').click();
  await expect(page.locator('#entity-dialog')).toBeVisible();
  expect(await worktrees()).toHaveLength(0);
  await page.locator('#cancel-dialog').click();
  expect(await worktrees()).toHaveLength(0);

  await confirm('#git-create-worktree');
  const source = (await worktrees()).find(item => item.agent_id === agent.id);
  expect(source.available).toBe(true);
  expect(source.dirty).toBe(false);
  expect(source.branch).toMatch(/^codex\/agentgraph-/);
  await expect(page.locator('#git-properties')).toContainText(source.branch);
  await platform.commitWorktree(source.path, 'explicit-git.txt', 'Disposable real Git integration fixture.\n', 'E2E explicit managed work');
  await page.locator('#git-refresh-worktrees').click();
  await expect(page.locator('#git-integrate-worktree')).toBeEnabled();
  await confirm('#git-integrate-worktree');
  const integration = (await worktrees()).find(item => item.integration);
  expect(integration.available).toBe(true);
  expect(integration.branch).toMatch(/^codex\/agentgraph-integration-/);
  expect(platform.git('show', `${integration.branch}:explicit-git.txt`)).toBe('Disposable real Git integration fixture.');
  expect(platform.git('branch', '--show-current')).toBe('main');
  expect(platform.git('rev-parse', 'HEAD')).toBe(mainHead);

  await confirm('#git-remove-worktree');
  expect((await worktrees()).some(item => item.agent_id === agent.id)).toBe(false);
  expect(platform.git('worktree', 'list', '--porcelain')).not.toContain(source.path);
  expect(platform.git('show-ref', '--verify', `refs/heads/${source.branch}`)).toContain(source.branch);
  await expect(page.locator('#git-create-worktree')).toBeEnabled();
});
