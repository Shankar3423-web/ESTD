/**
 * High-speed browser image preloader & readiness cache.
 * Ensures news images are downloaded and decoded into browser memory alongside
 * story data so UI cards render images clearly and immediately without loading states.
 */

const _LOADED_URLS = new Set();
const _FAILED_URLS = new Set();
const _IN_FLIGHT = new Map();

export function isImageLoaded(url) {
  return Boolean(url && _LOADED_URLS.has(url));
}

export function isImageFailed(url) {
  return Boolean(url && _FAILED_URLS.has(url));
}

export function markImageLoaded(url) {
  if (!url) return;
  _FAILED_URLS.delete(url);
  _LOADED_URLS.add(url);
}

export function markImageFailed(url) {
  if (!url) return;
  _LOADED_URLS.delete(url);
  _FAILED_URLS.add(url);
}

/**
 * Preloads and decodes a single image URL into browser memory.
 * Resolves to true if loaded cleanly, false on error or timeout.
 */
export function preloadImage(url, { timeoutMs = 4500, priority = false } = {}) {
  if (typeof window === 'undefined' || typeof Image === 'undefined') {
    return Promise.resolve(false);
  }
  if (!url || typeof url !== 'string') return Promise.resolve(false);
  if (_LOADED_URLS.has(url)) return Promise.resolve(true);
  if (_FAILED_URLS.has(url)) return Promise.resolve(false);
  if (_IN_FLIGHT.has(url)) return _IN_FLIGHT.get(url);

  const promise = new Promise((resolve) => {
    const img = new Image();
    let settled = false;

    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      img.onload = null;
      img.onerror = null;
      _IN_FLIGHT.delete(url);
      if (ok) {
        _LOADED_URLS.add(url);
      }
      resolve(ok);
    };

    const timer = setTimeout(() => {
      // Timed out during preload; do not permanently blacklist unless it errored,
      // so slow networks can still complete in-place.
      finish(false);
    }, timeoutMs);

    img.referrerPolicy = 'no-referrer';
    img.decoding = 'async';
    if ('fetchPriority' in img) {
      try {
        img.fetchPriority = priority ? 'high' : 'auto';
      } catch {}
    }

    img.onload = () => {
      if (img.naturalWidth > 0) {
        if (typeof img.decode === 'function') {
          img.decode().then(() => finish(true)).catch(() => finish(true));
        } else {
          finish(true);
        }
      } else {
        _FAILED_URLS.add(url);
        finish(false);
      }
    };

    img.onerror = () => {
      _FAILED_URLS.add(url);
      finish(false);
    };

    img.src = url;

    // Synchronous cache hit check
    if (img.complete && img.naturalWidth > 0) {
      finish(true);
    }
  });

  _IN_FLIGHT.set(url, promise);
  return promise;
}

/**
 * Preloads an array of image URLs, firing the first `priorityCount` immediately
 * in parallel and warming the rest with bounded concurrency in the background.
 * Returns a promise for the priority batch.
 */
export function preloadImageBatch(
  urls,
  { priorityCount = 12, concurrency = 10, timeoutMs = 4500 } = {}
) {
  if (typeof window === 'undefined' || !Array.isArray(urls) || urls.length === 0) {
    return Promise.resolve([]);
  }

  const unique = [];
  const seen = new Set();
  for (const u of urls) {
    if (u && typeof u === 'string' && !seen.has(u) && !_LOADED_URLS.has(u) && !_FAILED_URLS.has(u)) {
      seen.add(u);
      unique.push(u);
    }
  }

  if (unique.length === 0) return Promise.resolve([]);

  const priorityBatch = unique.slice(0, priorityCount);
  const restBatch = unique.slice(priorityCount);

  const priorityPromise = Promise.allSettled(
    priorityBatch.map((u) => preloadImage(u, { timeoutMs, priority: true }))
  );

  if (restBatch.length > 0) {
    let cursor = 0;
    const workerCount = Math.min(concurrency, restBatch.length);
    const runWorker = async () => {
      while (cursor < restBatch.length) {
        const idx = cursor++;
        await preloadImage(restBatch[idx], { timeoutMs, priority: false });
      }
    };
    for (let i = 0; i < workerCount; i++) {
      runWorker();
    }
  }

  return priorityPromise;
}

/**
 * Preloads primary images (and immediately warms fallback images if any primary fails)
 * for a list of normalized story objects.
 * When `waitForPriority` is true, awaits the top `priorityCount` images up to `waitTimeoutMs`
 * so news and images appear simultaneously on the UI.
 */
export async function preloadStoriesImages(
  stories,
  { priorityCount = 12, concurrency = 10, waitForPriority = false, waitTimeoutMs = 650 } = {}
) {
  if (typeof window === 'undefined' || !Array.isArray(stories) || stories.length === 0) {
    return;
  }

  const seen = new Set();
  const orderedPairs = [];
  for (const s of stories) {
    if (!s) continue;
    const primary = s.imageUrl || s.rawImageUrl;
    const fallback = s.fallbackImageUrl;
    if (primary && !seen.has(primary)) {
      seen.add(primary);
      orderedPairs.push({ primary, fallback });
    }
  }

  if (orderedPairs.length === 0) return;

  const loadPair = async ({ primary, fallback }, isPriority) => {
    const ok = await preloadImage(primary, {
      timeoutMs: isPriority ? 3500 : 5000,
      priority: isPriority,
    });
    if (!ok && fallback && fallback !== primary) {
      await preloadImage(fallback, { timeoutMs: 3500, priority: isPriority });
    }
  };

  const priorityPairs = orderedPairs.slice(0, priorityCount);
  const restPairs = orderedPairs.slice(priorityCount);

  const priorityPromise = Promise.allSettled(
    priorityPairs.map((pair) => loadPair(pair, true))
  );

  if (restPairs.length > 0) {
    let cursor = 0;
    const workerCount = Math.min(concurrency, restPairs.length);
    const runWorker = async () => {
      while (cursor < restPairs.length) {
        const idx = cursor++;
        await loadPair(restPairs[idx], false);
      }
    };
    for (let i = 0; i < workerCount; i++) {
      runWorker();
    }
  }

  if (waitForPriority && priorityPairs.length > 0) {
    await Promise.race([
      priorityPromise,
      new Promise((resolve) => setTimeout(resolve, waitTimeoutMs)),
    ]);
  }
}
