// The server substitutes the revision of the packaged public asset files.
const prefix = "shift-manager-static-";
const version = prefix + "__ASSET_REVISION__";
const licenses = "/assets/__ASSET_REVISION__/licenses.txt";
const assets = new Set([
  licenses,
  "/assets/__ASSET_REVISION__/shell.css",
  "/assets/__ASSET_REVISION__/shell.js",
  "/assets/__ASSET_REVISION__/icon-192.png",
  "/assets/__ASSET_REVISION__/icon-512.png",
]);
const offlinePage = `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Shift Manager</title>
<main>
  <h1>Shift Manager</h1>
  <p>You are offline. Reconnect and reload Shift Manager.</p>
  <p lang="es">No tienes conexión. Conéctate y vuelve a cargar Shift Manager.</p>
  <a rel="license" href="${licenses}">PolyForm Noncommercial 1.0.0 · NOTICE</a>
</main>
</html>`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(version)
      .then((cache) =>
        cache.addAll([...assets].map((path) => new Request(path, { credentials: "omit" }))),
      ),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(prefix) && key !== version)
            .map((key) => caches.delete(key)),
        ),
      ),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate" && url.pathname !== licenses) {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(
        () =>
          new Response(offlinePage, {
            status: 503,
            headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
          }),
      ),
    );
    return;
  }

  if (!url.search && assets.has(url.pathname)) {
    event.respondWith(
      caches
        .open(version)
        .then(
          async (cache) =>
            (await cache.match(url.pathname)) || fetch(request, { credentials: "omit" }),
        ),
    );
  }
});
