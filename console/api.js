'use strict';

// The one-time launch key is exchanged before any authenticated page request.
const { api, connectSession, sessionReady } = (() => {
  let key = location.hash.slice(1) || sessionStorage.s;

  async function api(path, body = {}, name) {
    const headers = { 'X-Session': key };
    if (name) headers['X-File'] = encodeURIComponent(name);
    const r = await fetch('/' + path, { method: 'POST', headers, body: name ? body : JSON.stringify(body), cache: 'no-store' });
    if (r.ok && ['image', 'videoFrame'].includes(path)) return r.blob();
    const j = await r.json();
    if (!r.ok) throw Error(j.error || '操作失败');
    return j;
  }

  async function connectSession() {
    if (location.hash) {
      key = (await api('session')).key;
      sessionStorage.s = key;
      history.replaceState({}, '', '/');
    }
  }

  return { api, connectSession, sessionReady: () => Boolean(key && !location.hash) };
})();
