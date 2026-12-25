import asyncio
import threading
import time
from pathlib import Path
from playwright.async_api import async_playwright, Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError
from .graphql import extract_graphql_rows
from .summary import summaries

BROWSERS = {'chromium': 'Chromium'}

BLOCKED_RESOURCE_TYPES = ('image', 'media', 'font', 'websocket')
BLOCKED_URL_PATTERNS = ('/ajax/bz', '/ajax/mercury', 'fbevents.js', '/intern/common/ertz')


def resolve_browser(config):
    """Return normalized (playwright_attr, display_name) for the configured browser."""
    name = (config.get('browser') or 'chromium').strip().lower()
    if name not in BROWSERS:
        raise ValueError(f'Browser tidak didukung: {name}. Gunakan Chromium.')
    return name, BROWSERS[name]

LOAD_MORE=Path(__file__).with_name('load_more.js').read_text(encoding='utf-8')

SCROLL=Path(__file__).with_name('scroll_feed.js').read_text(encoding='utf-8')

EXTRACT=Path(__file__).with_name('extract_meta.js').read_text(encoding='utf-8')

STALL_POLLS = 12
NO_GROWTH_POLLS = 60
MAX_SCROLL_RECOVERIES = 3
MAX_NAVIGATION_RETRIES = 3


def is_navigation_error(error):
    message = str(error).lower()
    return any(text in message for text in (
        'execution context was destroyed',
        'cannot find context with specified id',
        'target closed',
        'target page, context or browser has been closed',
    ))

class Bot:
    def __init__(self,store,events):
        self.db=store;self.events=events;self.thread=None;self.loop=None;self.task=None
        self.stop_requested=threading.Event()
        self.total_count=0;self.last_count_emit=0.0;self.last_emitted_count=0;self._last_status=None
        self._graphql_seen_ids=set();self.graphql_total_cards=0;self._graphql_generation=0;self._graphql_added=0
        self._graphql_tasks=set()
        # Compatibility for optional summary helper logs.
        self.store=self
    def log(self,sid,message):self.emit(message)
    def emit(self,message):self.events.put(('status',self.sid,message))
    @property
    def running(self):return self.thread is not None and self.thread.is_alive()
    def start(self,sid,config):
        if self.running:raise ValueError('Stop sesi aktif terlebih dahulu.')
        self.sid=sid;self.config=config;self.stop_requested.clear()
        self.total_count=self.db.get(sid)['count'];self.last_count_emit=0.0;self.last_emitted_count=self.total_count;self._last_status=None
        self._graphql_seen_ids.clear();self.graphql_total_cards=0;self._graphql_generation=0;self._graphql_added=0
        self.thread=threading.Thread(target=self._thread,daemon=True);self.thread.start()
    def stop(self):
        self.stop_requested.set()
        loop,task=self.loop,self.task
        if loop and task and not loop.is_closed():
            try:loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:pass
    def set_status(self,status,force=False):
        if force or status!=self._last_status:
            self.db.status(self.sid,status);self._last_status=status
    def maybe_emit_count(self,force=False):
        now=time.monotonic()
        if self.total_count!=self.last_emitted_count and (force or now-self.last_count_emit>=0.8):
            self.events.put(('count',self.sid,self.total_count))
            self.last_count_emit=now;self.last_emitted_count=self.total_count
    def _thread(self):
        message = None
        try:message = asyncio.run(self.run())
        finally:
            self.loop=None;self.task=None
            self.maybe_emit_count(force=True)
            self.set_status('stopped',force=True);self.events.put(('done',self.sid,message or 'Berhenti. Hasil tersimpan.'))
    def _ingest_rows(self, rows, ad_ids=()):
        new_cards = 0
        for ad_id in ad_ids:
            if ad_id not in self._graphql_seen_ids:
                self._graphql_seen_ids.add(ad_id)
                self.graphql_total_cards += 1
                self._graphql_generation += 1
                new_cards += 1
        if len(self._graphql_seen_ids) > 12000:
            # Keep memory bounded on very long sessions while preserving total counter
            keep = list(self._graphql_seen_ids)[-6000:]
            self._graphql_seen_ids = set(keep)
        added = self.db.save_rows(self.sid, rows) if rows else 0
        if added:
            self.total_count += added
            self._graphql_added += added
            self.maybe_emit_count()
        return added, new_cards
    def _make_response_handler(self):
        sem = asyncio.Semaphore(10)
        async def _consume(response):
            try:
                async with sem:
                    if self.stop_requested.is_set():
                        return
                    # Await response.text() directly (without wait_for) so Playwright's
                    # internal protocol Future is never orphaned if evicted from cache.
                    text = await response.text()
                    if not text or ('ad_archive_id' not in text and 'adArchiveID' not in text and 'archive_id' not in text):
                        return
                    rows, ad_ids = extract_graphql_rows(text)
                    if rows or ad_ids:
                        self._ingest_rows(rows, ad_ids)
            except (Exception, asyncio.CancelledError):
                return
        def _on_response(response):
            if self.stop_requested.is_set():
                return
            try:
                url = response.url or ''
                status = getattr(response, 'status', 200)
                if status != 200:
                    return
                if '/graphql' in url or '/ads/library/async/' in url:
                    if len(self._graphql_tasks) < 32:
                        t = asyncio.create_task(_consume(response))
                        self._graphql_tasks.add(t)
                        t.add_done_callback(self._graphql_tasks.discard)
            except Exception:
                pass
        return _on_response
    async def capture(self,page):
        result=await page.evaluate(EXTRACT)
        dom_added=self.db.save_rows(self.sid,result.get('rows',())) if result.get('rows') else 0
        if dom_added:
            self.total_count+=dom_added
            self.maybe_emit_count()
        added=dom_added+self._graphql_added
        self._graphql_added=0
        result['added']=added
        return result
    async def run(self):
        self.loop=asyncio.get_running_loop();self.task=asyncio.current_task()
        try:
            while not self.stop_requested.is_set():
                try:
                    return await self.crawl()
                except asyncio.CancelledError:raise
                except Exception as exc:
                    self.set_status('waiting')
                    self.emit(f'Kendala: {str(exc)[:300] or type(exc).__name__}. Coba lagi 30 detik; Stop tetap tersedia.')
                    await asyncio.sleep(30)
        except asyncio.CancelledError:pass
    async def crawl(self):
        url=self.db.get(self.sid)['url'];cfg=self.config
        ultra_fast = cfg.get('ultra_fast', False)
        browser_name, display_name = resolve_browser(cfg)
        mode_label = ' · Ultra Fast' if ultra_fast else ''
        self.set_status('running');self.emit(f'Membuka {display_name}{mode_label}…')
        async with async_playwright() as p:
            try:
                browser=await getattr(p, browser_name).launch(headless=cfg.get('headless', True),timeout=30000)
            except PlaywrightError as exc:
                if "Executable doesn't exist" in str(exc):
                    raise RuntimeError(f'Browser {display_name} belum terpasang. Jalankan: ./install_ubuntu.sh') from exc
                raise
            try:
                # Optimization: Mobile mode for lighter DOM rendering
                viewport = {'width': 390, 'height': 844} if cfg.get('mobile_mode') else {'width': 1280, 'height': 800}
                user_agent = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1' if cfg.get('mobile_mode') else None
                
                context_args = {'viewport': viewport, 'locale': 'en-US'}
                if user_agent:
                    context_args['user_agent'] = user_agent
                
                context=await asyncio.wait_for(browser.new_context(**context_args),30)
                if ultra_fast or cfg['block_media']:
                    async def route(r):
                        req = r.request
                        if req.resource_type in BLOCKED_RESOURCE_TYPES or any(p in req.url for p in BLOCKED_URL_PATTERNS):
                            await r.abort()
                        else:
                            await r.continue_()
                    await context.route('**/*',route)
                page=await asyncio.wait_for(context.new_page(),30)
                page.set_default_timeout(8000)
                if hasattr(page, 'on'):
                    page.on('response', self._make_response_handler())
                await page.goto(url,wait_until='domcontentloaded',timeout=60000)
                await asyncio.sleep(0.5 if ultra_fast else 3)
                return await self.scroll_loop(page, url)
            finally:
                if self._graphql_tasks:
                    await asyncio.gather(*list(self._graphql_tasks), return_exceptions=True)
                self._graphql_tasks.clear()
                try:await asyncio.wait_for(browser.close(),10)
                except Exception:pass

    async def scroll_loop(self, page, url):
        """Recover stalled feeds in place before stopping without a reload."""
        cfg = self.config
        ultra_fast = cfg.get('ultra_fast', False)
        scroll_delay = 0.25 if ultra_fast else cfg['scroll']
        scroll_delta = 1.2 if ultra_fast else 1
        footer_cooldown = 1.5 if ultra_fast else 3
        footer_wait = 0.75 if ultra_fast else max(2, min(cfg['scroll'], 5))
        footer_poll = scroll_delay if ultra_fast else max(1, min(cfg['scroll'], 3))
        retry_delay = max(1, min(cfg['refresh'], 5))
        recovery_delay = 1 if ultra_fast else retry_delay
        previous = None
        idle = 0
        no_growth = 0
        recoveries = 0
        cycle = 0
        navigation_retries = 0
        last_navigation_cycle = -STALL_POLLS
        retry_at = {}
        next_more_check = 0.0
        while not self.stop_requested.is_set():
            try:
                result = await self.capture(page)
                clear = True
                if cfg['summary']:
                    clear = await summaries(self, self.sid, page, url, retry_at)
                # Compact state: never move the full list of all loaded Ad IDs to Python.
                # Fallback keeps compatibility with older mocked tests/extractors.
                generation = result.get('generation')
                if generation is None:
                    generation = tuple(result.get('adIds', ()))
                elif self._graphql_generation:
                    generation = (generation, self._graphql_generation)
                state = (round(result.get('scrollY',0),1), result.get('height',0), generation)
                growing = previous is None or generation != previous[2] or result.get('added', 0)
                if growing:
                    recoveries = 0
                    idle = 0
                    no_growth = 0
                if result.get('pending', 0):
                    # Optimization: Fast adaptive drain without stalling scroll
                    pending_count = result.get('pending', 0)
                    if pending_count > 100:
                        drain_delay = 0.08
                        self.set_status('waiting')
                        if cycle % 10 == 0:
                            self.emit(f'Drain DOM backlog ({pending_count} nodes)...')
                    elif pending_count > 50:
                        drain_delay = 0.04
                    else:
                        drain_delay = 0.02
                    
                    await asyncio.sleep(drain_delay)
                    continue
                idle = idle + 1 if state == previous and not growing else 0
                previous = state
                cycle += 1
                self.maybe_emit_count()
                if cycle % 5 == 1:
                    dom_cards=result.get('totalCards',result.get('containers',0))
                    cards=max(dom_cards, self.graphql_total_cards)
                    pending=result.get('pending',0)
                    gql_tag=f' (GraphQL+DOM)' if self.graphql_total_cards else ''
                    suffix=f' · antrean DOM {pending}' if pending else ''
                    self.emit(f'{self.total_count} pasangan URL–iklan tersimpan · {cards} kartu unik terbaca{gql_tag}{suffix}.')
                if not clear:
                    self.set_status('waiting')
                    if idle % STALL_POLLS == 0:
                        self.emit('Menunggu dialog ditutup; posisi halaman dipertahankan.')
                    await asyncio.sleep(cfg['scroll'])
                    continue
                now = time.monotonic()
                if not growing:
                    no_growth += 1
                if now < next_more_check:
                    self.set_status('waiting')
                    await asyncio.sleep(footer_poll)
                    continue
                stalled = idle >= STALL_POLLS or no_growth >= NO_GROWTH_POLLS
                if stalled and recoveries >= MAX_SCROLL_RECOVERIES:
                    return 'Tidak ada kartu baru setelah beberapa percobaan. Hasil tersimpan.'
                if not stalled:
                    clicked = await page.evaluate(LOAD_MORE)
                    if clicked is True:
                        next_more_check = time.monotonic() + footer_cooldown
                        self.set_status('waiting')
                        self.emit('Klik See more di bawah hasil. Menunggu kartu berikutnya…')
                        await asyncio.sleep(footer_wait)
                        continue
                if stalled:
                    recoveries += 1
                    idle = 0
                    no_growth = 0
                    self.set_status('waiting')
                    self.emit(f'Belum ada kartu baru. Pulihkan scroll tanpa reload ({recoveries}/{MAX_SCROLL_RECOVERIES}).')
                    await asyncio.sleep(recovery_delay)
                    await page.evaluate(SCROLL, -0.8)
                    await asyncio.sleep(0.5 if ultra_fast else 1)
                    await page.evaluate(SCROLL, 1.2)
                else:
                    self.set_status('running')
                    await page.evaluate(SCROLL, scroll_delta)
                await asyncio.sleep(scroll_delay)
            except PlaywrightTimeoutError:
                self.set_status('waiting')
                self.emit('Operasi halaman timeout. Coba lagi di posisi yang sama, tanpa reload.')
                await asyncio.sleep(retry_delay)
            except PlaywrightError as exc:
                if not is_navigation_error(exc) or page.is_closed():
                    raise
                if cycle - last_navigation_cycle >= STALL_POLLS:
                    navigation_retries = 0
                if navigation_retries >= MAX_NAVIGATION_RETRIES:
                    return 'Navigasi halaman berulang. Hasil tersimpan.'
                navigation_retries += 1
                last_navigation_cycle = cycle
                self.set_status('waiting')
                self.emit(f'Navigasi halaman terdeteksi. Tunggu halaman siap ({navigation_retries}/{MAX_NAVIGATION_RETRIES}).')
                try:
                    await page.wait_for_load_state('domcontentloaded', timeout=8000)
                except PlaywrightError as load_error:
                    if page.is_closed() or not (isinstance(load_error, PlaywrightTimeoutError) or is_navigation_error(load_error)):
                        raise
                    await asyncio.sleep(retry_delay)
