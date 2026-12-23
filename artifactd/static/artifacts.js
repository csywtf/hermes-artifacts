/* artifactd runtime SDK — served at /sdk/artifacts.js and injected into every
 * published artifact page. No dependencies. Exposes window.artifacts:
 *
 *   window.artifacts.ready              -> Promise<Artifact>
 *   window.artifacts.db / .myDb         -> store proxies usable immediately
 *
 * Artifact: { slug, title, version, me, db, myDb }
 * Store:    get / put / patch / del / list / find / count
 */
(function () {
  'use strict';
  if (window.artifacts) return;

  var scriptEl = document.currentScript;
  var slug = (scriptEl && scriptEl.getAttribute('data-slug')) || '';
  if (!slug) {
    var m = /^\/(?:a|s)\/([^\/]+)/.exec(window.location.pathname || '');
    if (m) slug = m[1];
  }
  var base = '/a/' + encodeURIComponent(slug) + '/';

  function ArtifactError(message, code, status, retryAfterMs) {
    var e = new Error(message || 'request failed');
    e.name = 'ArtifactError';
    e.code = code || 'internal';
    e.status = status || 0;
    if (retryAfterMs != null) e.retryAfterMs = retryAfterMs;
    return e;
  }

  function parseRetryAfter(h) {
    if (!h) return undefined;
    var n = Number(h);
    if (!isNaN(n)) return Math.max(0, n * 1000);
    var t = Date.parse(h);
    return isNaN(t) ? undefined : Math.max(0, t - Date.now());
  }

  function request(method, path, body, opts) {
    opts = opts || {};
    var headers = { 'X-Artifact-Client': 'sdk', 'Accept': 'application/json' };
    var init = { method: method, credentials: 'same-origin', headers: headers };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    if (opts.rev !== undefined && opts.rev !== null) {
      headers['If-Match'] = String(opts.rev);
    }
    return fetch(base + path, init).then(function (res) {
      var ct = res.headers.get('content-type') || '';
      var parse = ct.indexOf('json') !== -1 ? res.json().catch(function () { return null; }) : res.text().catch(function () { return ''; });
      return parse.then(function (data) {
        if (res.ok) return data;
        var code = data && data.error && data.error.code ? data.error.code : (res.status === 404 ? 'not_found' : (res.status === 429 ? 'rate_limited' : 'internal'));
        var msg = data && data.error && data.error.message ? data.error.message : ('HTTP ' + res.status);
        throw ArtifactError(msg, code, res.status, res.status === 429 ? parseRetryAfter(res.headers.get('retry-after')) : undefined);
      });
    });
  }

  function makeStore(prefix) {
    return {
      get: function (collection, id) {
        return request('GET', prefix + encodeURIComponent(collection) + '/' + encodeURIComponent(id))
          .catch(function (err) { if (err && err.status === 404) return null; throw err; });
      },
      put: function (collection, id, body, opts) {
        return request('PUT', prefix + encodeURIComponent(collection) + '/' + encodeURIComponent(id), body === undefined ? null : body, opts);
      },
      patch: function (collection, id, body, opts) {
        return request('PATCH', prefix + encodeURIComponent(collection) + '/' + encodeURIComponent(id), body, opts);
      },
      del: function (collection, id, opts) {
        return request('DELETE', prefix + encodeURIComponent(collection) + '/' + encodeURIComponent(id), undefined, opts);
      },
      list: function (collection, opts) {
        opts = opts || {};
        var qs = [];
        if (opts.prefix) qs.push('prefix=' + encodeURIComponent(opts.prefix));
        if (opts.limit) qs.push('limit=' + encodeURIComponent(opts.limit));
        if (opts.cursor) qs.push('cursor=' + encodeURIComponent(opts.cursor));
        if (opts.include) qs.push('include=' + encodeURIComponent(opts.include));
        var q = qs.length ? '?' + qs.join('&') : '';
        return request('GET', prefix + encodeURIComponent(collection) + q);
      },
      find: function (collection, filter, opts) {
        opts = opts || {};
        var body = { filter: filter || {} };
        if (opts.sort !== undefined) body.sort = opts.sort;
        if (opts.limit !== undefined) body.limit = opts.limit;
        if (opts.skip !== undefined) body.skip = opts.skip;
        if (opts.include !== undefined) body.include = opts.include;
        return request('POST', prefix + encodeURIComponent(collection) + ':find', body);
      },
      count: function (collection, filter) {
        return request('POST', prefix + encodeURIComponent(collection) + ':count', { filter: filter || {} });
      }
    };
  }

  var ready = request('GET', 'api/me').then(function (me) {
    var common = makeStore('api/db/');
    var mine = makeStore('api/my/');
    return {
      slug: me.slug,
      title: '',
      version: me.version,
      me: me,
      db: common,
      myDb: mine
    };
  });

  // Top-level proxies so `await artifacts.db.put(...)` works without awaiting ready first.
  var proxy = function (storeName) {
    return {
      get: function (c, i) { return ready.then(function (a) { return a[storeName].get(c, i); }); },
      put: function (c, i, b, o) { return ready.then(function (a) { return a[storeName].put(c, i, b, o); }); },
      patch: function (c, i, b, o) { return ready.then(function (a) { return a[storeName].patch(c, i, b, o); }); },
      del: function (c, i, o) { return ready.then(function (a) { return a[storeName].del(c, i, o); }); },
      list: function (c, o) { return ready.then(function (a) { return a[storeName].list(c, o); }); },
      find: function (c, f, o) { return ready.then(function (a) { return a[storeName].find(c, f, o); }); },
      count: function (c, f) { return ready.then(function (a) { return a[storeName].count(c, f); }); }
    };
  };

  window.artifacts = { ready: ready, db: proxy('db'), myDb: proxy('myDb') };
})();
