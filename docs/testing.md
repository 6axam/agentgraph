# Testing AgentGraph

The production application uses Python's standard library and browser-native
JavaScript. Playwright is a development-only dependency.

```sh
python -m unittest discover -s tests -p 'test_*.py' -v
npm ci
npm run test:unit
npx playwright install chromium
npm run test:e2e
```

Browser tests start the real Python server on an operating-system assigned
loopback port. Each test creates its own temporary Git repository and persistent
state, and removes them after the server exits. They never use the developer's
repository, browser profile or model credentials. All runtime results and usage
metrics are mock simulations; no LLM provider is contacted.

The CI workflow runs Python, JavaScript and Chromium suites. Failed browser runs
retain screenshots and traces in `test-results/`; `playwright-report/` contains
the HTML report. To inspect a trace, use `npx playwright show-trace <trace.zip>`.

The Chromium suite covers seven complete workflows:

- Real Git history, diff inspection, zoom and live SSE updates.
- UI session/agent/task creation, prompt editing, mock execution and state after a server restart.
- Dependency edges, cancellation and explicit retry.
- Recursive delegation arriving through the event stream in both Agent and Task DAG views.
- A forced process crash during execution, recovery to `interrupted`, and explicit retry.
- Canvas zoom, pan, drag, mini-map navigation, persisted node placement, skill records and the simulation console.
- Confirmed real local Git checkout creation, committed changes integrated into an isolated review branch, and clean checkout removal retaining its branch.

Successful runs also save workspace screenshots alongside test artifacts. The
default browser is the Playwright-managed Chromium build. A locally installed
Chromium can be selected with `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/path/to/chromium`.

Playwright configuration and installation follow the official
[configuration guide](https://playwright.dev/docs/test-configuration) and
[CI guide](https://playwright.dev/docs/ci-intro).
