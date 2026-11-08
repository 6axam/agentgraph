import test from 'node:test';
import assert from 'node:assert/strict';
import {escapeHTML} from '../frontend/api.js';

test('untrusted commit and telemetry text is escaped', () => {
  assert.equal(escapeHTML(`<img src="x" onerror='run()'>&`), '&lt;img src=&quot;x&quot; onerror=&#39;run()&#39;&gt;&amp;');
});
