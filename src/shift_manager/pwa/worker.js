// Change the asset URL version and cache name together when editing public assets.
const prefix = "shift-manager-static-";
const version = prefix + "v10";
const assets = new Set([
  "/assets/v10/shell.css",
  "/assets/v10/shell.js",
  "/assets/v10/icon-192.png",
  "/assets/v10/icon-512.png",
]);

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

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(
        () =>
          new Response("You are offline. Reconnect and reload Shift Manager.", {
            status: 503,
            headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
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
