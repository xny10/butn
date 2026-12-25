// Only click the result footer, not the expandable copy inside an ad.
() => {
  const labels = /^(see more|load more|show more|lihat lainnya|lihat lebih banyak|lihat selengkapnya|tampilkan lebih banyak|muat lebih banyak)$/i;
  const adId = /\b(?:Library ID|Gallery ID|Ad ID|ID Pustaka|ID Perpustakaan|ID Galeri|ID Iklan(?: Galeri)?)\s*:?\s*\d{6,20}/i;
  const normalize = text => (text || '').replace(/\s+/g, ' ').replace(/(?:\.{3}|…)$/, '').trim();
  const root = typeof window !== 'undefined' ? window : globalThis;
  const target = root.__adradarScrollTarget;
  const panel = target?.isConnected && target !== document.scrollingElement ? target : null;
  const viewport = {top: 0, bottom: innerHeight, width: document.documentElement.clientWidth};
  const candidates = [];

  for (const el of document.querySelectorAll('button, [role="button"], a')) {
    if (!labels.test(normalize(el.getAttribute('aria-label'))) && !labels.test(normalize(el.innerText))) continue;
    if (el.closest('article, [role="article"], [role="dialog"], header, nav')) continue;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
    const link = el.closest('a[href]');
    if (link) {
      const href = link.getAttribute('href');
      if (!href.startsWith('#')) continue;
      const linkTarget = link.getAttribute('target') || document.querySelector('base[target]')?.target;
      if (linkTarget && linkTarget.toLowerCase() !== '_self') continue;
      if (new URL(href, document.baseURI).href.split('#')[0] !== root.location.href.split('#')[0]) continue;
    }

    const r = el.getBoundingClientRect();
    const scope = el.closest('[role="feed"], main, [role="main"]');
    const lane = panel?.contains(el) ? panel : scope;
    const bounds = lane?.getBoundingClientRect() || viewport;
    const top = Math.max(bounds.top, 0);
    const bottom = Math.min(bounds.bottom, innerHeight);
    if (bottom <= top || r.top < top + (bottom - top) * .35 || r.bottom > bottom + 8) continue;
    if (r.height < 24 || r.height > 140 || r.width < bounds.width * .65) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') continue;

    let inCard = false;
    for (let parent = el.parentElement, i = 0; parent && i < 5; parent = parent.parentElement, i++) {
      if (parent === lane || parent === scope || parent === document.body || parent === document.documentElement) break;
      const rect = parent.getBoundingClientRect();
      if (rect.width > bounds.width * 1.15 || rect.height > innerHeight * 1.5) break;
      if (adId.test(parent.innerText || '')) { inCard = true; break; }
    }
    if (!inCard) candidates.push({el, r});
  }

  candidates.sort((a, b) => b.r.bottom - a.r.bottom);
  for (const {el, r} of candidates) {
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (!hit || !(hit === el || el.contains(hit))) continue;
    el.click();
    return true;
  }
  return false;
}
