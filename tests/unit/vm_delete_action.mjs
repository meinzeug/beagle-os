import assert from 'node:assert/strict';
import test from 'node:test';

const timers = [];
globalThis.window = {
  location: { origin: 'https://console.test' },
  setTimeout(callback, ms) {
    timers.push(ms);
    return setTimeout(callback, ms < 20000 ? 0 : ms);
  },
  clearTimeout
};
const { state } = await import('../../website/ui/state.js');
const { configureActions, executeAction } = await import('../../website/ui/actions.js');

function scenario(reply, { confirm = true, refresh = () => Promise.resolve() } = {}) {
  const calls = [], banners = [];
  Object.assign(state, {
    selectedVmid: 101, selectedVmids: [100, 101], inventory: [{vmid:100}, {vmid:101}],
    detailCache: {100:{}, 101:{}}
  });
  timers.length = 0;
  configureActions({
    setBanner: (message, tone) => banners.push({message, tone}),
    requestConfirm: () => Promise.resolve(confirm),
    closeDetail: () => { state.selectedVmid = null; },
    loadDashboard: refresh
  });
  globalThis.fetch = async (url, options) => {
    calls.push([options.method, new URL(url).pathname]);
    const [status, payload] = await reply(options.method);
    return new Response(JSON.stringify(payload), {status});
  };
  return {calls, banners};
}

test('simultaneous clicks only delete once and keep a newly selected desktop open', async () => {
  let complete;
  const {calls, banners} = scenario(() => new Promise(resolve => { complete = resolve; }));
  const first = executeAction('vm-delete');
  const second = executeAction('vm-delete');
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(timers[0] > 37000);
  state.selectedVmid = 100;
  complete([200, {provisioned_vm:{deleted:true,vmid:101}}]);
  await Promise.all([first,second]);
  assert.deepEqual(calls, [['DELETE','/beagle-api/api/v1/provisioning/vms/101']]);
  assert.equal(state.selectedVmid, 100);
  assert.deepEqual(state.selectedVmids, [100]);
  assert.deepEqual(state.inventory, [{vmid:100}]);
  assert.deepEqual(Object.keys(state.detailCache), ['100']);
  assert.equal(banners.at(-1).tone, 'ok');
});

for (const [label, lookup, tone] of [
  ['absent', [404,{error:'vm not found'}], 'ok'],
  ['still present', [200,{profile:{vmid:101}}], 'warn'],
  ['inventory unavailable', [503,{error:'unavailable'}], 'warn'],
  ['unknown route', [404,{error:'not found'}], 'warn']
]) {
  test('lost DELETE response and ' + label, async () => {
    const {calls, banners} = scenario(method => {
      if (method === 'DELETE') throw new TypeError('Failed to fetch');
      return lookup;
    });
    await executeAction('vm-delete');
    const reads = lookup[0] === 200 ? 4 : 1;
    assert.deepEqual(calls.map(([method]) => method), ['DELETE', ...Array(reads).fill('GET')]);
    assert.equal(banners.at(-1).tone, tone);
    assert.equal(state.selectedVmid, tone === 'ok' ? null : 101);
  });
}

test('a disconnect before deletion completes is reconciled with read-only requests', async () => {
  let reads = 0;
  const {calls, banners} = scenario(method => {
    if (method === 'DELETE') return [504,{error:'gateway timeout'}];
    if (++reads === 1) return [200,{profile:{vmid:101}}];
    return [404,{error:'vm not found'}];
  });
  await executeAction('vm-delete');
  assert.deepEqual(calls.map(([method]) => method), ['DELETE','GET','GET']);
  assert.equal(banners.at(-1).tone, 'ok');
});

test('cancellation sends no request', async () => {
  const {calls} = scenario(() => assert.fail(), {confirm:false});
  await executeAction('vm-delete');
  assert.deepEqual(calls, []);
});

test('authorization failure preserves the selected VM', async () => {
  const {calls, banners} = scenario(() => [403, {error:'forbidden'}]);
  await executeAction('vm-delete');
  assert.equal(calls.length, 1);
  assert.equal(banners.at(-1).tone, 'warn');
  assert.equal(state.selectedVmid, 101);
});

test('confirmed deletion survives a failed dashboard refresh', async () => {
  const {banners} = scenario(() => [200,{provisioned_vm:{deleted:true,vmid:101}}], {
    refresh: async () => { throw new Error('Request timeout'); }
  });
  await executeAction('vm-delete');
  assert.match(banners.at(-1).message, /wurde gelöscht/);
  assert.equal(state.selectedVmid, null);
});
