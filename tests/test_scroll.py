import asyncio
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch
from playwright.async_api import Error, TimeoutError
from lite.bot import Bot, EXTRACT, LOAD_MORE, MAX_NAVIGATION_RETRIES, MAX_SCROLL_RECOVERIES, SCROLL
from lite.storage import Store

class ScrollTests(unittest.IsolatedAsyncioTestCase):
    async def test_scroll_wait_timeout_and_stop(self):
        for mode in ('scroll', 'cards', 'stagnant', 'timeout'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                db = Store(Path(directory)/'test.db')
                bot = Bot(db, queue.Queue())
                bot.sid = db.create('test','https://www.facebook.com/ads/library/')
                bot.config = dict(summary=False, scroll=2, refresh=60)
                page = AsyncMock()
                rounds = 0
                delays = []
                async def capture(page):
                    nonlocal rounds
                    rounds += 1
                    if mode == 'timeout' and rounds == 1:
                        raise TimeoutError('slow')
                    return dict(containers=1, height=30000, scrollY=rounds*640 if mode=='scroll' else 29000,
                                adIds=[str(rounds) if mode=='cards' else '123456'])
                async def sleep(delay):
                    delays.append(delay)
                    if rounds >= 30:
                        bot.stop_requested.set()
                bot.capture = capture
                with patch('lite.bot.asyncio.sleep', side_effect=sleep):
                    await bot.scroll_loop(page, '')
                page.goto.assert_not_called()
                page.reload.assert_not_called()
                if mode in ('scroll', 'cards'):
                    self.assertEqual(set(delays), {2})
                else:
                    self.assertIn(5, delays)
                    self.assertLessEqual(max(delays), 5)

    async def test_cancel_wait(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=2, refresh=60)
            bot.capture = AsyncMock(return_value=dict(containers=0,height=800,scrollY=0,adIds=[]))
            entered = asyncio.Event()
            async def sleep(delay):
                if delay >= 5:
                    entered.set()
                    await asyncio.Future()
            with patch('lite.bot.asyncio.sleep', side_effect=sleep):
                task = asyncio.create_task(bot.scroll_loop(AsyncMock(), ''))
                bot.loop = asyncio.get_running_loop()
                bot.task = task
                await asyncio.wait_for(entered.wait(), 2)
                bot.stop()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 2)

    async def test_footer_click_keeps_page_and_cooldown(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=2, refresh=60)
            bot.capture = AsyncMock(return_value=dict(height=800,scrollY=0,adIds=[]))
            page = AsyncMock()
            page.evaluate.return_value = True
            rounds = 0
            async def sleep(delay):
                nonlocal rounds
                rounds += 1
                if rounds == 4: bot.stop_requested.set()
            with patch('lite.bot.asyncio.sleep', side_effect=sleep):
                await bot.scroll_loop(page, '')
            self.assertEqual(page.evaluate.await_count, 1)
            page.goto.assert_not_called()
            page.reload.assert_not_called()

    async def test_stalled_footer_stops_in_place_without_reopening_browser(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=1, refresh=60)
            bot.capture = AsyncMock(return_value=dict(height=800, scrollY=0, generation=1))
            page = AsyncMock()
            page.evaluate.side_effect = lambda script, *args: script == LOAD_MORE

            async def crawl():
                return await bot.scroll_loop(page, '')

            bot.crawl = AsyncMock(side_effect=crawl)
            elapsed = 0

            async def sleep(delay):
                nonlocal elapsed
                elapsed += delay
                self.assertLess(elapsed, 180, 'stalled loop never finished')

            with patch('lite.bot.asyncio.sleep', side_effect=sleep), \
                    patch('lite.bot.time', SimpleNamespace(monotonic=lambda: elapsed)):
                message = await bot.run()
            self.assertIn('Hasil tersimpan', message)
            bot.crawl.assert_awaited_once()
            self.assertEqual(page.evaluate.await_args_list.count(call(SCROLL, -0.8)), MAX_SCROLL_RECOVERIES)
            page.goto.assert_not_called()
            page.reload.assert_not_called()

    async def test_changing_layout_without_new_ads_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=1, refresh=60)
            rounds = 0

            async def capture(_):
                nonlocal rounds
                rounds += 1
                self.assertLess(rounds, 300, 'moving layout never stopped')
                return dict(height=800+rounds, scrollY=rounds, generation=1)

            bot.capture = capture
            page = AsyncMock()
            with patch('lite.bot.asyncio.sleep', new_callable=AsyncMock):
                self.assertIn('Hasil tersimpan', await bot.scroll_loop(page, ''))
            self.assertEqual(page.evaluate.await_args_list.count(call(SCROLL, -0.8)), MAX_SCROLL_RECOVERIES)

    async def test_ultra_fast_paces_footer_and_scroll_and_still_stops(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=1, refresh=60, ultra_fast=True)
            bot.capture = AsyncMock(return_value=dict(height=800, scrollY=0, generation=1))
            page = AsyncMock()
            elapsed = 0
            checks = []
            delays = []

            def evaluate(script, *args):
                if script == LOAD_MORE:
                    checks.append(elapsed)
                    return len(checks) == 1

            async def sleep(delay):
                nonlocal elapsed
                delays.append(delay)
                elapsed += delay
                self.assertLess(elapsed, 25, 'Ultra Fast feed did not stop after recovery')

            page.evaluate.side_effect = evaluate
            with patch('lite.bot.asyncio.sleep', side_effect=sleep), \
                    patch('lite.bot.time', SimpleNamespace(monotonic=lambda: elapsed)):
                self.assertIn('Hasil tersimpan', await bot.scroll_loop(page, ''))
            self.assertEqual(checks[:2], [0, 1.5])
            self.assertEqual(delays[0], 0.75)
            self.assertIn(0.25, delays)
            self.assertEqual(page.evaluate.await_args_list[2], call(SCROLL, 1.2))
            self.assertEqual(page.evaluate.await_args_list.count(call(SCROLL, -0.8)), MAX_SCROLL_RECOVERIES)
            page.goto.assert_not_called()
            page.reload.assert_not_called()

    async def test_evaluate_context_loss_waits_and_resumes_on_same_page(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=1, refresh=60, ultra_fast=True)
            page = AsyncMock()
            page.is_closed = Mock(return_value=False)
            page.evaluate.side_effect = [
                Error('Page.evaluate: Execution context was destroyed, most likely because of a navigation.'),
                dict(rows=[dict(adId='123456', destinationUrl='https://example.com/ad')]),
                False,
                None,
            ]

            async def sleep(_):
                bot.stop_requested.set()

            with patch('lite.bot.asyncio.sleep', side_effect=sleep):
                await bot.scroll_loop(page, '')
            page.wait_for_load_state.assert_awaited_once_with('domcontentloaded', timeout=8000)
            self.assertEqual(page.evaluate.await_args_list[:2], [call(EXTRACT), call(EXTRACT)])
            self.assertEqual(db.get(bot.sid)['count'], 1)
            page.goto.assert_not_called()
            page.reload.assert_not_called()

    async def test_repeated_page_context_loss_stops_but_a_closed_page_uses_existing_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Store(Path(directory)/'test.db')
            bot = Bot(db, queue.Queue())
            bot.sid = db.create('test','https://www.facebook.com/ads/library/')
            bot.config = dict(summary=False, scroll=1, refresh=60)
            page = AsyncMock()
            page.is_closed = Mock(return_value=False)
            page.evaluate.side_effect = [Error('Page.evaluate: Target closed')] * (MAX_NAVIGATION_RETRIES + 1)
            page.wait_for_load_state.side_effect = TimeoutError('Page.wait_for_load_state: Timeout 8000ms exceeded')
            with patch('lite.bot.asyncio.sleep', new_callable=AsyncMock) as sleep:
                self.assertEqual(await bot.scroll_loop(page, ''), 'Navigasi halaman berulang. Hasil tersimpan.')
            self.assertEqual(sleep.await_count, MAX_NAVIGATION_RETRIES)
            self.assertEqual(page.wait_for_load_state.await_count, MAX_NAVIGATION_RETRIES)
            page.goto.assert_not_called()
            page.reload.assert_not_called()

            page.wait_for_load_state.reset_mock(side_effect=True)
            page.is_closed.return_value = True
            page.evaluate.side_effect = Error('Page.evaluate: Target page, context or browser has been closed')
            with self.assertRaisesRegex(Error, 'has been closed'):
                await bot.scroll_loop(page, '')
            page.wait_for_load_state.assert_not_awaited()
