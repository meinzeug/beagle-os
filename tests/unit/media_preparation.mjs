import assert from 'node:assert/strict';
import test from 'node:test';

const banner = { messages: [], set textContent(value) { this.messages.push(value); } };
// The UI detects its locale during module load. Node 20 has no global navigator.
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { language: 'de-DE' } });
globalThis.document = {getElementById(id) { return id === 'provision-progress-message' ? banner : null; }};
globalThis.window = {
  location: { origin: 'https://console.test' },
  setTimeout(callback, ms) { return setTimeout(callback, ms < 20000 ? 0 : ms); },
  clearTimeout
};
const { state } = await import('../../website/ui/state.js');
const { prepareInstallationMedia } = await import('../../website/ui/provisioning.js');
state.provisioningCatalog = {media_preparation_supported: true};

function scenario(replies) {
  const calls = [];
  banner.messages.length = 0;
  globalThis.fetch = async (url, options) => {
    const path = new URL(url).pathname;
    calls.push([options.method, path]);
    if (calls.length === 1) {
      assert.equal(options.method, 'POST');
      assert.ok(path.endsWith('/provisioning/media/prepare'));
      return new Response(JSON.stringify({job_id: 'media-123'}), {status: 202});
    }
    assert.equal(options.method, 'GET');
    assert.ok(path.endsWith('/jobs/media-123'));
    const reply = replies.shift();
    assert.ok(reply, 'unexpected extra poll');
    if (reply instanceof Error) throw reply;
    const [status, payload] = reply;
    return new Response(JSON.stringify(payload || {}), {status});
  };
  return calls;
}

test('reconnects to one media job after proxy or network interruptions', async () => {
  const calls = scenario([
    [503], [502], new Error('Failed to fetch'), new Error('Failed to fetch'),
    [200, {status: 'running', message: 'Ubuntu wird geladen. 700 MiB empfangen.'}],
    [504], [504], [504], [200, {status: 'completed'}]
  ]);
  await prepareInstallationMedia();
  assert.equal(calls.length, 10);
  assert.ok(banner.messages.some(text => text.includes('erneut abgefragt')));
  assert.ok(banner.messages.some(text => text.includes('700 MiB')));
});

test('a permanently unavailable server stops the loop without starting another job', async () => {
  const calls = scenario(Array.from({length: 6}, () => [503]));
  await assert.rejects(prepareInstallationMedia(), /möglicherweise weiter/);
  assert.equal(calls.length, 7);
});

test('does not retry a rejected status request or a failed job', async () => {
  let calls = scenario([[403, {error: 'forbidden'}]]);
  await assert.rejects(prepareInstallationMedia(), /forbidden/);
  assert.equal(calls.length, 2);
  calls = scenario([[200, {status: 'failed', error: 'Datenträger voll'}]]);
  await assert.rejects(prepareInstallationMedia(), /Datenträger voll/);
  assert.equal(calls.length, 2);
});

const { provisioningFailure, provisioningProgress } = await import('../../website/ui/inventory.js');

test('a running recovery console still shows installation failure without raw logs', () => {
  const vm = {
    vmid: 299,
    status: 'running',
    provisioning: { vmid: 299, status: 'failed', phase: 'autoinstall', error: 'apt_checksum_mismatch', message: 'private log' }
  };
  const error = provisioningFailure(vm);
  assert.equal(error.title, 'Installation fehlgeschlagen');
  assert.match(error.message, /Prüfsumme/);
  assert.doesNotMatch(error.message, /private log/);
  assert.equal(vm.status, 'running');
  assert.equal(provisioningFailure({ ...vm, vmid: 300 }), null);
  assert.equal(provisioningFailure({ ...vm, provisioning: { status: 'completed' } }), null);
  assert.equal(provisioningFailure(undefined), null);
  assert.equal(provisioningFailure({ profile: { vmid: 299 }, provisioning: {
    vmid: 299, phase: 'firstboot', status: 'failed'
  }}).title, 'Ersteinrichtung fehlgeschlagen');
});

test('firstboot displays the current trusted stage until the guest completes', () => {
  const job = { vmid: 299, status: 'installing', phase: 'firstboot', stage: 'desktop', message: 'do not echo' };
  const entry = { profile: { vmid: 299 }, provisioning: job };
  assert.equal(provisioningProgress(entry), 'Desktop einrichten');
  assert.equal(provisioningProgress({ vmid: 300, provisioning: job }), '');
  assert.equal(provisioningProgress({ vmid: 299, provisioning: { ...job, phase: 'autoinstall' } }), 'Ubuntu installieren');
  for (const stage of [null, 'toString', 'test', '__proto__']) {
    assert.equal(provisioningProgress({ ...entry, provisioning: { ...job, stage } }), 'Ersteinrichtung');
  }
  for (const status of ['completed', 'failed', 'created']) {
    assert.equal(provisioningProgress({ ...entry, provisioning: { ...job, status } }), '');
  }
});
