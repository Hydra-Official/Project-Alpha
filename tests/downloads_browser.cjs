// Exercise the WebExtension with a fake downloads API and no browser profile.
const assert = require('node:assert/strict');
const {setImmediate: next} = require('node:timers/promises');
const messages = [];
let created, changed;
const item = {id: 1, state: 'in_progress', filename: '/Downloads/report.pdf',
              url: 'https://example.test/private', bytesReceived: 512, totalBytes: 1024};
globalThis.chrome = {
  downloads: {
    onCreated: {addListener: fn => created = fn},
    onChanged: {addListener: fn => changed = fn},
    search: async query => query.id === 1 ? [{...item}] : [],
  },
  runtime: {
    connectNative: host => {
      assert.equal(host, 'foundation.orbit.downloads');
      return {postMessage: msg => messages.push(msg), onDisconnect: {addListener() {}}, disconnect() {}};
    }
  }
};
require('../browser/progress.js');
(async () => {
  created({...item, incognito: true});
  await next();
  assert.equal(messages.length, 0);
  created(item);
  await next();
  assert.deepEqual(messages[0], {filename: item.filename, received: 512, total: 1024, status: 'Downloading'});
  item.paused = true;
  changed({id: 1, paused: {current: true}});
  await next();
  assert.equal(messages[1].status, 'Paused');
  item.state = 'interrupted';
  item.error = 'USER_CANCELED';
  changed({id: 1, state: {current: 'interrupted'}});
  await next();
  assert.equal(messages[2].status, 'Cancelled');
  console.log('Browser progress, pause, cancellation and privacy checks passed');
})().catch(error => { console.error(error); process.exit(1); });
