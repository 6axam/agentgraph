import { test as base, expect } from '@playwright/test';
import { spawn, execFileSync } from 'node:child_process';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve, relative, isAbsolute } from 'node:path';

const source = resolve(import.meta.dirname, '../..');
const gitEnv = {
  ...Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith('GIT_'))),
  GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null', GIT_TERMINAL_PROMPT: '0',
};

async function stopProcess(child, signal = 'SIGTERM') {
  if (!child || child.exitCode !== null) return;
  const stopped = new Promise(resolve => child.once('exit', resolve));
  child.kill(signal);
  const killer = setTimeout(() => child.kill('SIGKILL'), 5_000);
  try { await stopped; } finally { clearTimeout(killer); }
}

async function startServer(repo) {
  const child = spawn(process.env.PYTHON || 'python3', ['-u', 'backend.py', '--repo', repo, '--port', '0'], {
    cwd: source,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
  });
  let output = '';
  try {
    const url = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error(`Backend startup timed out: ${output}`)), 10_000);
      const read = chunk => {
        output += chunk.toString();
        const match = output.match(/AgentGraph: (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) { clearTimeout(timeout); resolve(match[1]); }
      };
      child.stdout.on('data', read);
      child.stderr.on('data', read);
      child.once('error', error => { clearTimeout(timeout); reject(error); });
      child.once('exit', code => { clearTimeout(timeout); reject(new Error(`Backend exited (${code}): ${output}`)); });
    });
    return { child, url };
  } catch (error) {
    await stopProcess(child);
    throw error;
  }
}

export const test = base.extend({
  platform: async ({ request }, use) => {
    // Every test owns a disposable repository, SQLite state and worktrees.
    const repo = await mkdtemp(join(tmpdir(), 'agentgraph-e2e-'));
    let server;
    try {
      const gitAt = (directory, ...args) => execFileSync('git', ['-C', directory,
        '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', '-c', 'commit.gpgSign=false', ...args],
      { stdio: 'pipe', encoding: 'utf8', env: gitEnv }).trim();
      const git = (...args) => gitAt(repo, ...args);
      git('init', '-q', '-b', 'main');
      git('config', 'user.name', 'AgentGraph E2E');
      git('config', 'user.email', 'agentgraph-e2e@example.invalid');
      await writeFile(join(repo, 'README.md'), '# Disposable E2E repository\n');
      git('add', 'README.md');
      git('commit', '-qm', 'E2E fixture baseline');
      server = await startServer(repo);
      const platform = {
        repo,
        get url() { return server.url; },
        git,
        async commitFile(name, content, message) {
          await writeFile(join(repo, name), content);
          git('add', '--', name);
          git('commit', '-qm', message);
          return git('rev-parse', 'HEAD');
        },
        async commitWorktree(directory, name, content, message) {
          const managed = join(repo, '.agentgraph', 'control', 'worktrees');
          const difference = relative(managed, directory);
          if (isAbsolute(difference) || difference.startsWith('..')) throw new Error('Refusing to write outside disposable managed worktrees');
          await writeFile(join(directory, name), content);
          gitAt(directory, 'add', '--', name);
          gitAt(directory, 'commit', '-qm', message);
          return gitAt(directory, 'rev-parse', 'HEAD');
        },
        async state() {
          const response = await request.get(`${server.url}/api/v1/state`);
          expect(response.ok(), await response.text()).toBeTruthy();
          return response.json();
        },
        async mutate(path, data = {}, method = 'POST') {
          const bootstrap = await request.get(`${server.url}/api/v1/bootstrap`);
          expect(bootstrap.ok(), await bootstrap.text()).toBeTruthy();
          const { token } = await bootstrap.json();
          const response = await request.fetch(`${server.url}/api/v1${path}`, {
            method,
            headers: { Authorization: `Bearer ${token}`, Origin: server.url },
            data,
          });
          expect(response.ok(), await response.text()).toBeTruthy();
          return response.json();
        },
        async restart({ crash = false } = {}) {
          await stopProcess(server.child, crash ? 'SIGKILL' : 'SIGTERM');
          server = await startServer(repo);
        },
      };
      await use(platform);
    } finally {
      await stopProcess(server?.child);
      await rm(repo, { recursive: true, force: true });
    }
  },
});

export { expect };
