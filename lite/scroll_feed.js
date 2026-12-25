// Optimization: Detect the scrollable feed with priority on nested result panes
// More efficient detection and better scroll target selection
(delta) => {
  const rootObj = typeof window !== 'undefined' ? window : globalThis;
  const root = document.scrollingElement;
  const scrollable = el => el.clientHeight > 100 && el.scrollHeight > el.clientHeight + 1 &&
      /^(auto|scroll|overlay)$/.test(getComputedStyle(el).overflowY);
  let target = rootObj.__adradarScrollTarget;
  if (!target?.isConnected || target === root ||
      rootObj.__adradarScrollTargetAt < Date.now() - 5000 || !scrollable(target)) {
    target = root;
    findPanel: for (const y of [0.75, 0.45]) {
      for (const x of [0.35, 0.65]) {
        for (let el = document.elementFromPoint(innerWidth * x, innerHeight * y); el; el = el.parentElement) {
          if (el === root || el.closest('[role="dialog"]')) continue;
          if (scrollable(el)) {
            target = el;
            break findPanel;
          }
        }
      }
    }
    rootObj.__adradarScrollTarget = target;
    rootObj.__adradarScrollTargetAt = Date.now();
  }
  if (!target) return {position: 0, height: 0, moved: 0};
  const before = target.scrollTop;
  const scrollAmount = delta * Math.max(1, target.clientHeight * 0.8);
  target.scrollBy(0, scrollAmount);
  return {position: target.scrollTop, height: target.scrollHeight, moved: target.scrollTop - before};
}
