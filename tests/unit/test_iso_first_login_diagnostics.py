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
let cookieReadsAfterLogout = 0;
function response(path, method, status = 200) {
  return {
    url: () => origin + api + path + '?token=private-query',
    request: () => ({ method: () => method }),
    status: () => status, ok: () => status < 300,
    json: async () => {
      if (process.env.TEST_FAIL === 'logout-body' && path === '/auth/logout') return new Promise(() => {});
      return ({ user: { username: 'operator', permissions: ['test'] }, revoked: true });
    },
  };
}
const page = {
  setDefaultTimeout() {},
  on(event, callback) { if (event === 'response') handler = callback; },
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
  context: () => ({ cookies: async () => signedOut && ++cookieReadsAfterLogout >= 2 && process.env.TEST_FAIL !== "cookie-stuck" ? [] : [{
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
        source = (ROOT / "scripts" / self.script.name).read_text()
        # Preserve every operation but shrink hard deadlines for mock-hang tests.
        self.script.write_text(source.replace("const logoutTimeout = 25000;", "const logoutTimeout = 250;")
                               .replace("Date.now() + 5000", "Date.now() + 250"))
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
                      "verify-empty-inventory", "verify-refresh-cookie", "click-logout-and-await-post-headers",
                      "verify-logout-response-body", "verify-login-screen-after-logout",
                      "verify-refresh-cookie-removal", "close-browser"):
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

    def test_response_headers_do_not_count_as_revocation_when_body_hangs(self):
        result = self.run_browser("logout-body")
        assert result.returncode == 1
        assert "timeout at verify-logout-response-body" in result.stderr
        assert "/auth/logout=200" in result.stderr
        assert "signed out" not in result.stdout

    def test_persistent_refresh_cookie_still_fails_after_a_bounded_wait(self):
        result = self.run_browser("cookie-stuck")
        assert result.returncode == 1
        assert "failed at verify-refresh-cookie-removal" in result.stderr
        assert "signed out" not in result.stdout
