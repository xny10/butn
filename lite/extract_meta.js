// AdRadar Lite Turbo extractor.
// Stateful/incremental: the first call scans the current DOM once, subsequent calls
// only inspect nodes added/changed since the previous drain.
() => {
  const LABELS = [
    'Library ID', 'ID Perpustakaan', 'ID Pustaka', 'ID Galeri', 'ID Iklan', 'ID Iklan Galeri',
    'Gallery ID', 'Ad ID', 'ID della libreria', 'Bibliotheks-ID', 'ID de la biblioteca',
    'ID de la bibliothèque', 'ID biblioteki', 'Kütüphane Kimliği', 'ライブラリID',
    '라이브러리 ID', '库 ID', '庫 ID', 'معرف المكتبة', 'รหัสคลัง',
  ];

  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const labelAlt = LABELS.map(esc).join('|');
  const strictSource = `(?:${labelAlt}):?\\s*(\\d{6,20})`;
  const genericSource = String.raw`\b(?:(?:[A-Za-zÀ-ɏ]+\s+){0,2}ID|ID(?:\s+[A-Za-zÀ-ɏ]+){0,3})\s*:?\s*(\d{10,20})\b`;
  const libIdRegex = new RegExp(`${strictSource}|${genericSource}`, 'i');
  const libIdRegexG = new RegExp(`(?:${labelAlt}):?\\s*\\d{6,20}|${genericSource.replace('(\\d{10,20})', '\\d{10,20}')}`, 'gi');
  const libIdSubstringRegex = new RegExp(`(?:${labelAlt}):?|${genericSource.replace('(\\d{10,20})', '\\d{10,20}')}`, 'i');

  const MAX_CACHE_SIZE = 12000;
  const trimSet = set => {
    if (set.size <= MAX_CACHE_SIZE) return;
    let removeCount = set.size - (MAX_CACHE_SIZE >> 1);
    for (const item of set) {
      set.delete(item);
      if (--removeCount <= 0) break;
    }
  };

  const destination = raw => {
    try {
      let u = new URL(raw);
      const host = u.hostname.toLowerCase();
      if ((host === 'facebook.com' || host.endsWith('.facebook.com')) && /\/(l\.php|flx\/warn)/.test(u.pathname)) {
        const value = ['u', 'url', 'target', 'redirect_uri', 'next'].map(k => u.searchParams.get(k)).find(Boolean);
        if (!value) return '';
        u = new URL(value);
      }
      if (!['http:', 'https:'].includes(u.protocol)) return '';
      if (['facebook.com', 'fb.com', 'fbcdn.net', 'instagram.com', 'messenger.com'].some(h => u.hostname === h || u.hostname.endsWith('.' + h))) return '';
      return u.href;
    } catch { return ''; }
  };

  const makeState = () => {
    const state = {
      pending: [],
      queued: new WeakSet(),
      seenPairs: new Set(),
      seenAdIds: new Set(),
      totalCards: 0,
      generation: 0,
      observer: null,
      watched: new WeakSet(),
      unwatched: new WeakSet(),
      visibilityObserver: null,
      initializedAt: Date.now(),
      drainCycles: 0,
    };

    state.compactPending = () => {
      if (state.pending.length < 250) return;
      const alive = [];
      for (const el of state.pending) {
        if (el && el.isConnected) alive.push(el);
      }
      state.pending = alive;
    };

    state.IGNORE_TAGS = new Set(['SCRIPT', 'STYLE', 'SVG', 'PATH', 'IMG', 'VIDEO', 'SOURCE', 'CANVAS', 'NOSCRIPT']);

    state.queue = node => {
      if (!node) return;
      let el = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
      if (!(el instanceof Element) || !el.isConnected || state.IGNORE_TAGS.has(el.tagName) || state.queued.has(el)) return;
      for (let parent = el.parentElement, depth = 0; parent && depth < 12; parent = parent.parentElement, depth++) {
        if (state.queued.has(parent)) return;
      }
      state.queued.add(el);
      state.pending.push(el);
      if (state.pending.length >= 500) state.compactPending();
    };

    state.unwatch = el => {
      if (!el || state.unwatched.has(el)) return;
      state.unwatched.add(el);
      state.visibilityObserver?.unobserve?.(el);
    };

    state.visibilityObserver = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          state.unwatch(entry.target);
          state.queue(entry.target);
        }
      }
    }, {rootMargin: '800px 0px'});

    state.queue(document.body);
    state.observer = new MutationObserver(mutations => {
      for (const m of mutations) {
        if (m.type === 'childList') {
          for (const node of m.addedNodes) state.queue(node);
        } else if (m.type === 'characterData') {
          state.queue(m.target.parentElement);
        } else if (m.type === 'attributes') {
          let el = m.target;
          for (let i = 0; i < 8 && el?.parentElement; i++) el = el.parentElement;
          state.queue(el || m.target);
        }
      }
    });
    state.observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['href'],
    });
    return state;
  };

  const state = window.__adradarLiteTurbo || (window.__adradarLiteTurbo = makeState());
  state.drainCycles = (state.drainCycles || 0) + 1;

  const rectCache = new WeakMap();
  const getRect = el => {
    if (!rectCache.has(el)) {
      rectCache.set(el, el.getBoundingClientRect());
    }
    return rectCache.get(el);
  };

  const nextRoot = () => {
    while (state.pending.length) {
      const root = state.pending.shift();
      state.queued.delete(root);
      if (root?.isConnected) return root;
    }
    return null;
  };

  let initialRoot = !state.walker ? nextRoot() : null;
  state.emptyDrains = (state.walker || initialRoot) ? 0 : (state.emptyDrains || 0) + 1;
  if (!state.walker && !initialRoot && state.emptyDrains % 10 === 0) {
    const probe = document.elementFromPoint(Math.max(1, innerWidth / 2), Math.max(1, innerHeight - 40));
    if (probe) {
      const article = probe.closest('article, [role="article"]');
      const bounded = article || probe.parentElement?.parentElement?.parentElement || probe;
      if (bounded?.isConnected) initialRoot = bounded;
    }
  }

  const idCounts = new WeakMap();
  const countIds = el => {
    if (!idCounts.has(el)) {
      const ids = new Set();
      for (const m of (el.textContent || '').matchAll(libIdRegexG)) {
        const n = m[0].match(/\d{6,20}/)?.[0];
        if (n) ids.add(n);
        if (ids.size > 1) break;
      }
      idCounts.set(el, ids.size);
    }
    return idCounts.get(el);
  };

  const candidates = [];
  const candidateKeys = new Set();
  const addTextNode = textNode => {
    const parent = textNode?.parentElement;
    if (!parent?.isConnected) return;
    const rect = getRect(parent);
    if (rect.bottom < -innerHeight) {
      state.unwatch(parent);
      return;
    }
    if (!state.watched.has(parent)) {
      state.watched.add(parent);
      state.visibilityObserver.observe(parent);
    }
    if (rect.top > innerHeight * 2.5) return;
    const match = (textNode.textContent || '').match(libIdRegex);
    const adId = match && (match[1] || match[2]);
    if (!adId) return;

    let container = parent;
    let best = null;
    for (let i = 0; i < 20; i++) {
      if (!container?.parentElement) break;
      container = container.parentElement;
      const r = getRect(container);
      if (r.width < 120 || r.height < 40) continue;
      const idCount = countIds(container);
      if (idCount === 1) best = container;
      else if (idCount > 1) break;
    }
    const article = parent.closest('article, [role="article"]');
    if (article && countIds(article) === 1) best = article;
    if (!best) return;

    // Once matched to a card container, stop observing intersection on this text node parent
    state.unwatch(parent);

    if (!candidateKeys.has(adId)) {
      candidateKeys.add(adId);
      candidates.push({container: best, adId});
    }
    if (!state.seenAdIds.has(adId)) {
      state.seenAdIds.add(adId);
      state.totalCards++;
      state.generation++;
      trimSet(state.seenAdIds);
    }
  };

  if (!state.walker && initialRoot) {
    state.walkRoot = initialRoot;
    state.walker = document.createTreeWalker(state.walkRoot, NodeFilter.SHOW_TEXT);
  }
  const deadline = performance.now() + 35;
  let visited = 0;
  while (state.walker && visited < 2500 && performance.now() < deadline) {
    if (!state.walkRoot?.isConnected) {
      const next = nextRoot();
      if (!next) { state.walker = null; state.walkRoot = null; break; }
      state.walkRoot = next;
      state.walker = document.createTreeWalker(next, NodeFilter.SHOW_TEXT);
      continue;
    }
    const node = state.walker.nextNode();
    if (!node) {
      const next = nextRoot();
      if (!next) { state.walker = null; state.walkRoot = null; break; }
      state.walkRoot = next;
      state.walker = document.createTreeWalker(next, NodeFilter.SHOW_TEXT);
      continue;
    }
    visited++;
    if (libIdSubstringRegex.test(node.textContent || '')) addTextNode(node);
  }

  const rows = [];
  for (const {container, adId} of candidates) {
    const text = container.textContent || '';
    const lines = text.split('\n').map(t => t.trim().toLowerCase());
    let status = 'unknown';
    if (lines.some(t => /^(inactive|tidak aktif|nonaktif)$/.test(t))) status = 'inactive';
    else if (lines.some(t => /^(active|aktif)$/.test(t))) status = 'active';

    const urls = new Set();
    for (const a of container.querySelectorAll('a[href]')) {
      const d = destination(a.href);
      if (d) urls.add(d);
    }
    if (!urls.size) {
      for (const raw of text.match(/https?:\/\/[^\s"'<>]+/gi) || []) {
        const d = destination(raw.replace(/[),.;]+$/, ''));
        if (d) urls.add(d);
      }
    }
    for (const url of urls) {
      const key = `${adId}\u0000${url}`;
      if (state.seenPairs.has(key)) continue;
      state.seenPairs.add(key);
      rows.push({adId, destinationUrl: url, adStatus: status});
    }
    trimSet(state.seenPairs);
  }

  // Periodic memory release: clear media buffers on offscreen elements far above viewport
  if (state.drainCycles % 20 === 0 && typeof document.querySelectorAll === 'function') {
    const cutoff = -innerHeight * 3;
    for (const media of document.querySelectorAll('img[src], video[src], source[src]')) {
      const r = media.getBoundingClientRect();
      if (r.bottom < cutoff) {
        media.removeAttribute('src');
        media.removeAttribute('srcset');
      }
    }
  }

  const target = window.__adradarScrollTarget;
  const nested = target?.isConnected && target !== document.scrollingElement;
  return {
    rows,
    containers: candidates.length,
    newRows: rows.length,
    totalCards: state.totalCards || state.seenAdIds.size,
    generation: state.generation,
    pending: state.pending.length + (state.walker ? 1 : 0),
    scrollY: nested ? target.scrollTop : window.scrollY,
    height: nested ? target.scrollHeight : Math.max(document.body?.scrollHeight || 0, document.documentElement?.scrollHeight || 0),
  };
}
