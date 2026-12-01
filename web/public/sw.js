// Minimal service worker: lets the phone install the dashboard as an app.
// It caches nothing: Vision's data always comes live from your PC.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
