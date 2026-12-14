import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
MOCK = r"""
let handler;
const origin = 'https://127.0.0.1:12345';
const api = '/beagle-api/api/v1';
let signedOut = false;
function response(path, method, status = 200) {
  return {
    url: () => origin + api + path + '?token=private-query',
    request: () => ({ method: () => method }),
    status: () => status, ok: () => status < 300,
    json: async () => ({ user: { username: 'operator', permissions: ['test'] }, revoked: true }),
  };
}
const page = {
  setDefaultTimeout() {},
  on(_event, callback) { handler = callback; },
  async goto(_url, options) {
    if (options.waitUntil !== 'domcontentloaded') throw new Error('unexpected navigation wait');
    return { ok: () => true };
  },
  locator(selector) {
    return {
      async fill(value) {
        if (process.env.TEST_FAIL === 'fill' && selector === '#auth-password') {
          const error = new Error('private-browser-action ' + value);
          error.name = 'TimeoutError';
          throw error;
        }
      },
      async click() {},
      async waitFor() {},
    };
  },
  async waitForResponse(test) {
    for (const [path, method] of [
      ['/auth/onboarding/complete', 'POST'], ['/auth/login', 'POST'],
      ['/health', 'GET'], ['/vms', 'GET'], ['/auth/logout', 'POST'],
    ]) {
      const reply = response(path, method);
      if (test(reply)) {
        if (process.env.TEST_FAIL === 'login' && path === '/auth/login') {
          handler(response(path, method, 503));
          const error = new Error('private-browser-action');
          error.name = 'TimeoutError';
          throw error;
        }
        handler(reply);
        if (path === '/auth/logout') signedOut = true;
        return reply;
      }
    }
    throw new Error('unrecognized response predicate');
  },
  async waitForFunction() {},
  async screenshot() {},
  context: () => ({ cookies: async () => signedOut ? [] : [{
    name: 'beagle_refresh_token', path: api + '/auth', httpOnly: true, secure: true, sameSite: 'Strict',
  }] }),
};
exports.chromium = { launch: async () => ({ newPage: async () => page, async close() {} }) };
"""


@unittest.skipUnless(shutil.which("node") and shutil.which("openssl"), "requires node and openssl")
class FirstLoginDiagnostics(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        scripts = self.root / "scripts"
        scripts.mkdir()
        self.script = scripts / "test-server-first-login.mjs"
        shutil.copy(ROOT / "scripts" / self.script.name, self.script)
        module = self.root / "website/node_modules/playwright"
        module.mkdir(parents=True)
        (self.root / "website/package.json").write_text("{}")
        (module / "index.js").write_text(MOCK)
        cert, key = self.root / "cert.pem", self.root / "key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(key), "-out", str(cert), "-subj", "/CN=localhost", "-days", "1"],
            capture_output=True, check=True, timeout=10,
        )
        self.input = json.dumps(
            {"port": 12345, "certificate": cert.read_text(), "username": "operator",
             "password": "private-password", "screenshot": "mock.png"}
        )

    def run_browser(self, failure=""):
        import os

        return subprocess.run(
            ["node", str(self.script)], input=self.input, capture_output=True,
            text=True, env={**os.environ, "TEST_FAIL": failure}, timeout=10,
        )

    def test_success_has_stage_logs_and_still_reaches_logout(self):
        result = self.run_browser()
        assert result.returncode == 0, result.stderr
        for stage in ("open-dashboard", "submit-onboarding", "submit-login-and-load-api",
                      "verify-empty-inventory", "verify-refresh-cookie", "logout-and-verify-revocation"):
            assert "Chrome first-login: " + stage in result.stdout
        assert "signed out" in result.stdout

    def test_failure_has_safe_stage_and_http_status_but_no_secrets(self):
        for failure, stage in (("fill", "fill-login-form"), ("login", "submit-login-and-load-api")):
            with self.subTest(failure=failure):
                result = self.run_browser(failure)
                assert result.returncode == 1
                assert "timeout at " + stage in result.stderr
                assert "private-" not in result.stdout + result.stderr
                if failure == "login":
                    assert "/auth/login=503" in result.stderr
