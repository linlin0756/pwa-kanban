"use strict";

const CACHE_NAME = "case-dashboard-v1.1.0";
const CACHE_PREFIX = "case-dashboard-";

/*
 * index.html 内已经包含全部 CSS 与业务 JS。飞书聚合数据单独写入
 * data.json，因此需要把它一起加入预缓存，保证安装后可离线查看。
 */
const APP_SHELL = [
  "./",
  "./index.html",
  "./manifest.json",
  "./data.json"
];

const ECHARTS_CDNS = [
  "https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js",
  "https://unpkg.com/echarts@5.5.0/dist/echarts.min.js",
  "https://cdn.bootcdn.net/ajax/libs/echarts/5.5.0/echarts.min.js"
];

async function cacheExternalAsset(cache, url) {
  try {
    const request = new Request(url, { mode: "no-cors", credentials: "omit" });
    const response = await fetch(request);
    if (response.ok || response.type === "opaque") {
      await cache.put(request, response.clone());
    }
  } catch (error) {
    console.warn("外部资源预缓存失败：", url, error);
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    await cache.addAll(APP_SHELL);
    await Promise.allSettled(ECHARTS_CDNS.map((url) => cacheExternalAsset(cache, url)));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(
      keys
        .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
        .map((key) => caches.delete(key))
    );
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  // 页面导航采用网络优先：联网时取新版，断网时回退到已缓存的单页。
  if (request.mode === "navigate") {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE_NAME);
      try {
        const response = await fetch(request);
        if (response && response.ok) {
          await cache.put(request, response.clone());
        }
        return response;
      } catch (error) {
        return (await cache.match(request))
          || (await cache.match("./index.html"))
          || (await cache.match("./"))
          || new Response(
            "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>离线</title><body style='background:#06101d;color:#edf6ff;font:16px sans-serif;padding:32px'>页面尚未完成离线缓存，请联网后刷新一次。</body>",
            { headers: { "Content-Type": "text/html; charset=utf-8" } }
          );
      }
    })());
    return;
  }

  // 飞书数据采用网络优先，联网时更新 data.json，断网时回退到最近一次快照。
  if (new URL(request.url).pathname.endsWith("/data.json")) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE_NAME);
      try {
        const response = await fetch(request);
        if (response && response.ok) {
          await cache.put(request, response.clone());
        }
        return response;
      } catch (error) {
        return (await cache.match(request)) || new Response("", { status: 503, statusText: "Offline" });
      }
    })());
    return;
  }

  // CSS、JS、字体、图片及 ECharts CDN 均采用缓存优先，命中后直接离线返回。
  event.respondWith((async () => {
    const cached = await caches.match(request);
    if (cached) return cached;

    try {
      const response = await fetch(request);
      const shouldCache =
        response &&
        (response.ok || response.type === "opaque") &&
        (request.destination === "script" ||
          request.destination === "style" ||
          request.destination === "font" ||
          request.destination === "image" ||
          request.url.includes("echarts"));

      if (shouldCache) {
        const cache = await caches.open(CACHE_NAME);
        await cache.put(request, response.clone());
      }
      return response;
    } catch (error) {
      return new Response("", { status: 503, statusText: "Offline" });
    }
  })());
});
