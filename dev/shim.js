/* Dev harness: routes window.pywebview.api.<method>(...) to the real Python
   Api over HTTP, so the genuine UI can be driven in a normal browser with a
   working console. Not shipped with the app. */
window.__errs = [];
window.addEventListener('error', (e) => window.__errs.push(String(e.message)));
window.addEventListener('unhandledrejection', (e) =>
  window.__errs.push('unhandled: ' + String(e.reason && e.reason.message || e.reason)));
window.__calls = [];

window.pywebview = {
  api: new Proxy({}, {
    get: (_t, name) => async (...args) => {
      window.__calls.push(name);
      const res = await fetch('/api/' + String(name), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ args }),
      });
      const body = await res.json();
      if (body.error) throw new Error(body.error);
      return body.result;
    },
  }),
};
window.addEventListener('DOMContentLoaded', () => {
  window.__readyFired = true;
  setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 0);
});
