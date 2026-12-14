import { createHash, X509Certificate } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../website/package.json', import.meta.url));
const { chromium } = require('playwright');
const { port, certificate, username, password, screenshot } = JSON.parse(readFileSync(0, 'utf8'));
const publicKey = new X509Certificate(certificate).publicKey.export({ type: 'spki', format: 'der' });
const pin = createHash('sha256').update(publicKey).digest('base64');
const origin = 'https://127.0.0.1:' + port;
const apiPrefix = '/beagle-api/api/v1';
const observedEndpoints = new Set([
  '/auth/onboarding/status', '/auth/onboarding/complete', '/auth/login',
  '/auth/logout', '/health', '/vms',
]);
const lastStatuses = new Map();
let stage = 'launch';
let browser;
const step = next => {
  stage = next;
  console.log('Chrome first-login: ' + stage);
};

const logoutTimeout = 25000;
async function within(operation, milliseconds = logoutTimeout) {
  let timer;
  try {
    return await Promise.race([
      Promise.resolve().then(operation),
      new Promise((_resolve, reject) => {
        timer = setTimeout(() => {
          const error = new Error('browser acceptance deadline');
          error.name = 'TimeoutError';
          reject(error);
        }, milliseconds);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

try {
  step('launch');
  browser = await chromium.launch({
    channel: 'chrome',
    timeout: 30000,
    args: ['--ignore-certificate-errors-spki-list=' + pin],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.setDefaultTimeout(45000);
  const isLogoutRequest = request => {
    const url = new URL(request.url());
    return url.origin === origin && url.pathname === apiPrefix + '/auth/logout' && request.method() === 'POST';
  };
  for (const event of ['request', 'requestfinished', 'requestfailed']) {
    page.on(event, request => {
      if (isLogoutRequest(request)) console.log('Chrome first-login logout network: ' + event);
    });
  }
  page.on('response', response => {
    const url = new URL(response.url());
    const path = url.pathname.slice(apiPrefix.length);
    if (url.origin === origin && url.pathname.startsWith(apiPrefix) && observedEndpoints.has(path)) {
      lastStatuses.set(path, response.status());
    }
  });
  const successful = (path, method = 'GET') => page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === origin && url.pathname === apiPrefix + path &&
      response.request().method() === method && response.ok();
  });
  step('open-dashboard');
  // Nonessential page resources must not hold up testing usable application UI.
  const navigation = await page.goto(origin + '/', { waitUntil: 'domcontentloaded', timeout: 45000 });
  if (!navigation?.ok()) throw new Error('Dashboard navigation did not return a successful response');
  step('fill-onboarding-form');
  await page.locator('#onboarding-username').fill(username);
  await page.locator('#onboarding-password').fill(password);
  await page.locator('#onboarding-password-confirm').fill(password);
  step('submit-onboarding');
  await Promise.all([successful('/auth/onboarding/complete', 'POST'), page.locator('#onboarding-complete').click()]);
  step('fill-login-form');
  await page.locator('#auth-username').fill(username);
  await page.locator('#auth-password').fill(password);
  step('submit-login-and-load-api');
  const [login] = await Promise.all([
    successful('/auth/login', 'POST'), successful('/vms'), successful('/health'), page.locator('#connect-button').click(),
  ]);
  const user = (await login.json()).user;
  if (user?.username !== username || !Array.isArray(user.permissions) || !user.permissions.length) {
    throw new Error('First login did not return the administrator identity and permissions');
  }
  step('verify-empty-inventory');
  await page.locator('#auth-modal').waitFor({ state: 'hidden' });
  // An authenticated shell can appear before the inventory finishes loading.
  await page.waitForFunction(() => document.getElementById('stat-vms')?.textContent === '0');
  step('verify-refresh-cookie');
  const scope = '/beagle-api/api/v1/auth';
  const refreshCookies = async () => (await page.context().cookies())
    .filter(cookie => cookie.name === 'beagle_refresh_token');
  const [cookie] = await refreshCookies();
  if (cookie?.path !== scope || !cookie.httpOnly || !cookie.secure || cookie.sameSite !== 'Strict') {
    throw new Error('Dashboard refresh cookie missing or incorrectly scoped');
  }
  if (screenshot) {
    step('save-inventory-screenshot');
    await page.screenshot({ path: screenshot, timeout: 30000 });
  }
  step('open-account-menu');
  await within(() => page.locator('#avatar-toggle').click({ timeout: logoutTimeout }));
  step('verify-account-menu-is-open');
  await within(() => page.locator('#clear-token-menu').waitFor({ state: 'visible', timeout: logoutTimeout }));
  step('click-logout-and-await-post-headers');
  const [logout] = await within(() => Promise.all([
    successful('/auth/logout', 'POST'), page.locator('#clear-token-menu').click({ timeout: logoutTimeout }),
  ]));
  step('verify-logout-response-body');
  if (!(await within(() => logout.json())).revoked) {
    throw new Error('Sign-out did not revoke the session');
  }
  step('verify-login-screen-after-logout');
  await within(() => page.locator('#auth-modal').waitFor({ state: 'visible', timeout: logoutTimeout }));
  step('verify-refresh-cookie-removal');
  // Read the real context cookie jar; don't silently delete cookies on behalf
  // of the application. A delayed cookie store update is allowed to settle.
  const deadline = Date.now() + 5000;
  while ((await within(refreshCookies, 3000)).length) {
    if (Date.now() >= deadline) throw new Error('Sign-out did not remove its refresh cookie');
    await new Promise(resolve => setTimeout(resolve, 100));
  }

} catch (error) {
  // Never echo Playwright errors: action logs can contain filled credentials.
  const outcome = error?.name === 'TimeoutError' ? 'timeout' : 'failed';
  const responses = [...lastStatuses].map(([path, status]) => path + '=' + status).join(', ') || 'none';
  console.error('Chrome first-login ' + outcome + ' at ' + stage + '; known API statuses: ' + responses);
  process.exitCode = 1;
} finally {
  if (browser) {
    step('close-browser');
    try {
      await within(() => browser.close(), 10000);
    } catch {
      console.error('Chrome first-login failed at close-browser');
      process.exit(1);
    }
  }
}

if (!process.exitCode) console.log('Chrome completed onboarding, verified the empty inventory and signed out.');
