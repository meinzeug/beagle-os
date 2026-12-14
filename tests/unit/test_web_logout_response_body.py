import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = r'''
import assert from 'node:assert/strict';
import http from 'node:http';
import { once } from 'node:events';

const timeoutMs = Number(process.env.TEST_TIMEOUT);
if (typeof globalThis.navigator === "undefined") {
  globalThis.navigator = { language: "en", languages: ["en"] };
}
globalThis.window = {
  setTimeout(callback, delay) { return setTimeout(callback, Math.min(timeoutMs, delay)); },
  clearTimeout,
  location: { origin: '', hostname: '127.0.0.1' },
};
const {state, config} = await import(process.env.STATE_MODULE);
const {logoutSession} = await import(process.env.AUTH_MODULE);
state.token = 'test-access';
state.apiBase = '';
state.refreshToken = 'test-refresh';
const body = '{"ok":true,"revoked":true}';
let response, closeResolve, requestResolve;
const closed = new Promise(resolve => { closeResolve = resolve; });
const requested = new Promise(resolve => { requestResolve = resolve; });
const server = http.createServer(async (request, reply) => {
  let data = '';
  for await (const chunk of request) data += chunk;
  requestResolve([request.method, request.url, request.headers.authorization, JSON.parse(data)]);
  response = reply;
  reply.on('close', closeResolve);
  reply.writeHead(200, {'Content-Length': Buffer.byteLength(body), 'Content-Type': 'application/json'});
  reply.flushHeaders();
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const origin = 'http://127.0.0.1:' + server.address().port;
window.location.origin = origin;
window.location.protocol = 'http:';
config.apiBase = origin;
const nativeFetch = globalThis.fetch;
globalThis.fetch = (url, options) => nativeFetch(new URL(url, origin), options);
try {
  let settled = false;
  const logout = logoutSession().then(() => { settled = true; });
  const [method, path, authorization, payload] = await requested;
  assert.equal(method, 'POST');
  assert.match(path, /\/auth\/logout$/);
  assert.equal(authorization, 'Bearer test-access');
  assert.deepEqual(payload, {refresh_token: 'test-refresh'});
  if (process.env.TEST_FINISH === 'yes') {
    await new Promise(resolve => setTimeout(resolve, 100));
    assert.equal(settled, false, 'headers alone must not complete logout');
    response.end(body);
    await logout;
    assert.equal(settled, true);
  } else {
    await logout;
    await closed;
    assert.equal(settled, true, 'a stalled body must allow local logout after the original deadline');
    assert.equal(response.writableEnded, false);
  }
} finally {
  server.closeAllConnections();
  server.close();
}
'''


@unittest.skipUnless(shutil.which("node"), "requires Node")
class WebLogoutResponseBody(unittest.TestCase):
    def test_logout_drains_the_reply_and_aborts_stalled_bodies(self):
        import os

        for finishes in ("yes", "no"):
            with self.subTest(finishes=finishes):
                result = subprocess.run(
                    ["node", "--input-type=module", "-e", PROBE],
                    env={
                        **os.environ,
                        "AUTH_MODULE": (ROOT / "website/ui/auth.js").as_uri(),
                        "STATE_MODULE": (ROOT / "website/ui/state.js").as_uri(),
                        "TEST_FINISH": finishes,
                        "TEST_TIMEOUT": "850" if finishes == "yes" else "250",
                    },
                    text=True, capture_output=True, timeout=6,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
