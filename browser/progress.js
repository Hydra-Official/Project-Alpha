// Only report active transfers and their final event. Never forward URLs or history.
const api = globalThis.browser || chrome;
const active = new Set();
let port, timer;

function report(item) {
  if (item.incognito || !item.filename) return;
  const running = item.state === 'in_progress';
  const status = running ? (item.paused ? 'Paused' : 'Downloading')
    : item.state === 'complete' ? 'Complete'
    : item.error === 'USER_CANCELED' ? 'Cancelled' : 'Failed';
  if (!port) {
    const connection = api.runtime.connectNative('foundation.orbit.downloads');
    port = connection;
    connection.onDisconnect.addListener(() => {
      if (port === connection) port = null;
      if (api.runtime.lastError) console.warn(api.runtime.lastError.message);
    });
  }
  port.postMessage({filename: item.filename, received: Math.max(0, item.bytesReceived),
                    total: Math.max(0, item.totalBytes), status});
}

async function update(id) {
  const [item] = await api.downloads.search({id});
  if (!active.has(id)) return;
  if (item) report(item);
  if (!item || item.state !== 'in_progress') active.delete(id);
  if (!active.size) {
    clearInterval(timer);
    timer = null;
    if (port) port.disconnect();
    port = null;
  }
}

function track(item) {
  if (item.incognito || active.has(item.id)) return;
  active.add(item.id);
  if (!timer) timer = setInterval(() => active.forEach(update), 1000);
  update(item.id);
}

api.downloads.onCreated.addListener(track);
api.downloads.onChanged.addListener(delta => {
  if (active.has(delta.id) && (delta.state || delta.paused || delta.filename)) update(delta.id);
});
api.downloads.search({state: 'in_progress'}).then(items => items.forEach(track));
