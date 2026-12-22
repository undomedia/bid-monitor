// 윈도우·안드로이드의 크롬/엣지에서 "앱으로 설치"가 되도록 하는 최소한의 서비스 워커.
// 아무것도 저장(캐시)하지 않고 항상 인터넷에서 최신 화면과 자료를 받는다.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET" || new URL(e.request.url).origin !== self.location.origin) return;
  e.respondWith(fetch(e.request));
});
