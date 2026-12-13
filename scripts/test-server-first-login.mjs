import { createHash, X509Certificate } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../website/package.json', import.meta.url));
const { chromium } = require('playwright');
const { port, certificate, username, password, screenshot } = JSON.parse(readFileSync(0, 'utf8'));
const publicKey = new X509Certificate(certificate).publicKey.export({ type: 'spki', format: 'der' });
const pin = createHash('sha256').update(publicKey).digest('base64');
const browser = await chromium.launch({
  channel: 'chrome',
  args: ['--ignore-certificate-errors-spki-list=' + pin],
});

try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.setDefaultTimeout(45000);
  const successful = path => page.waitForResponse(response =>
    new URL(response.url()).pathname === '/beagle-api/api/v1' + path && response.ok());
  await page.goto('https://127.0.0.1:' + port + '/');
  await page.locator('#onboarding-username').fill(username);
  await page.locator('#onboarding-password').fill(password);
  await page.locator('#onboarding-password-confirm').fill(password);
  await Promise.all([successful('/auth/onboarding/complete'), page.locator('#onboarding-complete').click()]);
  await page.locator('#auth-username').fill(username);
  await page.locator('#auth-password').fill(password);
  const [login] = await Promise.all([
    successful('/auth/login'), successful('/vms'), successful('/health'), page.locator('#connect-button').click(),
  ]);
  const user = (await login.json()).user;
  if (user?.username !== username || !Array.isArray(user.permissions) || !user.permissions.length) {
    throw new Error('First login did not return the administrator identity and permissions');
  }
  await page.locator('#auth-modal').waitFor({ state: 'hidden' });
  // An authenticated shell can appear before the inventory finishes loading.
  await page.waitForFunction(() => document.getElementById('stat-vms')?.textContent === '0');
  const scope = '/beagle-api/api/v1/auth';
  const refreshCookies = async () => (await page.context().cookies())
    .filter(cookie => cookie.name === 'beagle_refresh_token');
  const [cookie] = await refreshCookies();
  if (cookie?.path !== scope || !cookie.httpOnly || !cookie.secure || cookie.sameSite !== 'Strict') {
    throw new Error('Dashboard refresh cookie missing or incorrectly scoped');
  }
  if (screenshot) await page.screenshot({ path: screenshot });
  await page.locator('#avatar-toggle').click();
  const [logout] = await Promise.all([successful('/auth/logout'), page.locator('#clear-token-menu').click()]);
  await page.locator('#auth-modal').waitFor({ state: 'visible' });
  if (!(await logout.json()).revoked || (await refreshCookies()).length) {
    throw new Error('Sign-out did not revoke the session and remove its cookie');
  }
  console.log('Chrome completed onboarding, verified the empty inventory and signed out.');
} finally {
  await browser.close();
}
