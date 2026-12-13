import { createHash, X509Certificate } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../website/package.json', import.meta.url));
const { chromium } = require('playwright');
const { port, certificate, username, password, screenshot } = JSON.parse(readFileSync(0, 'utf8'));
const publicKey = new X509Certificate(certificate).publicKey.export({ type: 'spki', format: 'der' });
const pin = createHash('sha256').update(publicKey).digest('base64');
const started = performance.now();
const step = (phase, details = {}) => console.log(JSON.stringify({phase, ms: Math.round(performance.now()-started), ...details}));
step('browser-launch-start');
const browser = await chromium.launch({
  channel: 'chrome',
  args: ['--ignore-certificate-errors-spki-list=' + pin],
});

step('browser-launch-complete');
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.setDefaultTimeout(45000);
  const prefix = '/beagle-api/api/v1';
  const allow = new Set(['/auth/onboarding/complete','/auth/login','/auth/me','/auth/logout','/health','/vms','/endpoints','/policies','/virtualization/overview','/ha/status','/cluster/status','/nodes/install-checks','/provisioning/catalog','/auth/users','/auth/roles','/pools','/pool-templates','/sessions']);
  const requestStarted = new WeakMap();
  function safeRoute(url) {
    const path = new URL(url).pathname;
    const route = path.startsWith(prefix) ? path.slice(prefix.length) : '';
    return allow.has(route) ? route : null;
  }
  page.on('request', request => {
    const route = safeRoute(request.url());
    if (route) { requestStarted.set(request, performance.now()); step('request', {route}); }
  });
  page.on('requestfailed', request => {
    const route = safeRoute(request.url());
    if (route) step('request-failed', {route});
  });
  page.on('response', async response => {
    const route = safeRoute(response.url());
    if (!route) return;
    const t = requestStarted.get(response.request());
    step('response', {route, status: response.status(), requestMs: t === undefined ? null : Math.round(performance.now()-t)});
    if (route === '/vms' && response.ok()) {
      try {
        const {vms, warnings} = await response.json();
        step('inventory-payload-shape', {isArray:Array.isArray(vms), count:Array.isArray(vms)?vms.length:null, unavailableWarning:Array.isArray(warnings)&&warnings.some(w=>typeof w==='string'&&w.startsWith('vm_inventory_unavailable:'))});
      } catch { step('inventory-payload-shape-unreadable'); }
    }
  });
  const successful = path => page.waitForResponse(response =>
    new URL(response.url()).pathname === '/beagle-api/api/v1' + path && response.ok());
  await page.goto('https://127.0.0.1:' + port + '/');
  step('dashboard-loaded');
  await page.locator('#onboarding-username').fill(username);
  await page.locator('#onboarding-password').fill(password);
  await page.locator('#onboarding-password-confirm').fill(password);
  await Promise.all([successful('/auth/onboarding/complete'), page.locator('#onboarding-complete').click()]);
  step('onboarding-accepted');
  await page.locator('#auth-username').fill(username);
  await page.locator('#auth-password').fill(password);
  const [login] = await Promise.all([
    successful('/auth/login'), successful('/vms'), successful('/health'), page.locator('#connect-button').click(),
  ]);
  step('login-and-core-requests-accepted');
  const { user, access_token: loggedInAccess } = await login.json();
  if (user?.username !== username || !Array.isArray(user.permissions) || !user.permissions.length
      || typeof loggedInAccess !== 'string' || !loggedInAccess) {
    throw new Error('First login did not return the administrator identity and permissions');
  }
  await page.locator('#auth-modal').waitFor({ state: 'hidden' });
  // An authenticated shell can appear before the inventory finishes loading.
  step('authenticated-shell-visible');
  try {
    await page.waitForFunction(() => document.getElementById('stat-vms')?.textContent === '0');
  } catch {
    const shape=await page.locator('#stat-vms').textContent({timeout:2000}).then(v=>v==='–'?'unavailable':v==='0'?'zero':'other',()=> 'missing');
    step('inventory-tally-not-confirmed', {shape});
    throw new Error('Empty first-boot inventory was not confirmed');
  }
  step('empty-inventory-confirmed');
  const scope = '/beagle-api/api/v1/auth';
  const refreshCookies = async () => (await page.context().cookies())
    .filter(cookie => cookie.name === 'beagle_refresh_token');
  const [cookie] = await refreshCookies();
  if (cookie?.path !== scope || !cookie.httpOnly || !cookie.secure || cookie.sameSite !== 'Strict') {
    throw new Error('Dashboard refresh cookie missing or incorrectly scoped');
  }
  if (screenshot) await page.screenshot({ path: screenshot });
  const logoutDeadline = (promise, phase) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => { step(phase + '-timeout'); reject(new Error(phase + ' timed out')); }, 12000);
    Promise.resolve(promise).then(
      value => { clearTimeout(timer); resolve(value); },
      error => { clearTimeout(timer); step(phase + '-failed', {type: error?.name || 'Error'}); reject(error); });
  });
  page.on('pageerror', error => step('client-script-error', {
    type: ['TypeError', 'ReferenceError', 'RangeError', 'SyntaxError'].includes(error?.name) ? error.name : 'Error',
  }));
  await logoutDeadline(page.locator('#avatar-toggle').click(), 'open-account-menu');
  step('account-menu-open');
  const logoutWait = successful('/auth/logout');
  const [logout] = await logoutDeadline(Promise.all([
    logoutWait,
    page.locator('#clear-token-menu').click().then(() => { step('logout-click-returned'); }),
  ]), 'logout-action');
  step('logout-action-complete');
  await logoutDeadline(page.locator('#auth-modal').waitFor({ state: 'visible' }), 'login-form-after-logout');
  step('login-form-visible-after-logout');
  // The UI does not consume this fetch body. Chromium may never expose the
  // unconsumed body through Playwright. Check actual revocation instead of
  // relying on the response's self-reported boolean.
  const remaining = await logoutDeadline(refreshCookies(), 'logout-cookie-check');
  step('logout-cookie-state', {remaining: remaining.length});
  const denied = await logoutDeadline(page.evaluate(async token => {
    const response = await fetch('/beagle-api/api/v1/auth/me', {
      headers: { Authorization: 'Bearer ' + token },
      credentials: 'omit',
      cache: 'no-store',
      signal: AbortSignal.timeout(6000),
    });
    return response.status;
  }, loggedInAccess), 'old-session-revocation');
  step('old-session-status', {status: denied});
  if (logout.status() !== 200 || denied !== 401 || remaining.length) {
    throw new Error('Sign-out did not revoke the session and remove its cookie');
  }
  step('logout-confirmed');
  console.log('Chrome completed onboarding, verified the empty inventory and signed out.');
} finally {
  await browser.close();
}
