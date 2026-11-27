// Minimal service worker: caches the app shell so it opens instantly; data always comes from the network.
const C="fm-v1",SHELL=["/","/leaflet.js","/leaflet.css","/manifest.json"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(SHELL)));self.skipWaiting()});
self.addEventListener("activate",e=>e.waitUntil(clients.claim()));
self.addEventListener("fetch",e=>{const u=new URL(e.request.url);
  if(e.request.method!="GET"||u.origin!=location.origin||u.pathname.startsWith("/api")||u.pathname.startsWith("/media"))return;
  e.respondWith(fetch(e.request).then(r=>{const k=r.clone();caches.open(C).then(c=>c.put(e.request,k));return r}).catch(()=>caches.match(e.request)))});
