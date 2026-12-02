// 앱 설치(홈 화면 앱)용 최소 서비스 워커. 저장(캐시)은 하지 않는다 — 항상 최신 화면·시세를 받도록.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
