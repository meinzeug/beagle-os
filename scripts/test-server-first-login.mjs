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
  await Promise.all([successful('/auth/login'), successful('/vms'), page.locator('#connect-button').click()]);
  await page.locator('#auth-modal').waitFor({ state: 'hidden' });
  if (screenshot) await page.screenshot({ path: screenshot });
  console.log('Chrome completed onboarding, signed in and loaded the VM inventory.');
} finally {
  await browser.close();
}
