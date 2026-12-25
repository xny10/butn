import asyncio
import csv
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from lite.storage import Store, validate_url
from lite.bot import Bot, resolve_browser
from lite.graphql import clean_destination_url, extract_graphql_rows

URL='https://www.facebook.com/ads/library/?active_status=active&country=ID'

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)
        self.store=Store(self.path/'test.db');self.sid=self.store.create('Test',URL)
    def tearDown(self):self.tmp.cleanup()
    def test_exact_urls_and_two_ads_same_destination(self):
        url='https://s.shopee.co.id/AbC?payload=X%2BY#ok'
        rows=[{'adId':'123456','destinationUrl':url},{'adId':'234567','destinationUrl':url}]
        self.assertEqual(self.store.save_rows(self.sid,rows),2)
        self.assertEqual(self.store.save_rows(self.sid,rows),0)
        self.assertEqual(self.store.get(self.sid)['count'],2)
        self.assertEqual(self.store.rows(self.sid)[0]['url'],url)
    def test_export_exact_two_columns_and_quotes(self):
        url='https://example.com/Path?q=a,b&x=%22quote%22'
        self.store.save_rows(self.sid,[{'adId':'123456','destinationUrl':url}])
        out=self.path/'export.csv';self.assertEqual(self.store.export(self.sid,out),1)
        with out.open(encoding='utf-8-sig',newline='') as f:r=list(csv.reader(f))
        self.assertEqual(r,[['Destination URL','Link Iklan Aktif'],[url,'https://www.facebook.com/ads/library/?id=123456']])
    def test_pagination_and_export_all(self):
        self.store.save_rows(self.sid,[{'adId':str(100000+i),'destinationUrl':f'https://example.com/{i}'} for i in range(251)])
        self.assertEqual(len(self.store.rows(self.sid)),100)
        self.assertEqual(len(self.store.rows(self.sid,200)),51)
        self.assertEqual(self.store.export(self.sid,self.path/'all.csv'),251)
    def test_recovery_isolation_delete(self):
        other=self.store.create('Other',URL);self.store.status(self.sid,'running')
        Store(self.path/'test.db')
        self.assertEqual(self.store.get(self.sid)['status'],'stopped')
        self.store.delete(self.sid);self.assertEqual(self.store.get(other)['name'],'Other')
    def test_validate_and_reject_invalid_rows(self):
        for url in ('https://facebook.com.evil.test/ads/library/','file:///etc/passwd','https://www.facebook.com/profile'):
            with self.assertRaises(ValueError):validate_url(url)
        self.assertEqual(self.store.save_rows(self.sid,[{'adId':'oops','destinationUrl':'javascript:alert(1)'}]),0)
    def test_concurrent_transactions_no_duplicate_counts(self):
        rows=[{'adId':'123456','destinationUrl':'https://example.com/A'}]
        threads=[threading.Thread(target=self.store.save_rows,args=(self.sid,rows)) for _ in range(5)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(self.store.get(self.sid)['count'],1)
    def test_stop_cancels_worker_and_keeps_results(self):
        events=queue.Queue();bot=Bot(self.store,events);entered=threading.Event()
        async def crawl():
            self.store.save_rows(self.sid,[{'adId':'123456','destinationUrl':'https://example.com/A'}])
            entered.set();await asyncio.sleep(1000)
        bot.crawl=crawl;bot.start(self.sid,{})
        self.assertTrue(entered.wait(3));bot.stop();bot.thread.join(3)
        self.assertFalse(bot.running);self.assertEqual(self.store.get(self.sid)['count'],1)
        self.assertEqual(self.store.get(self.sid)['status'],'stopped')
    def test_error_retries_until_stop(self):
        async def scenario():
            bot=Bot(self.store,queue.Queue());bot.sid=self.sid
            async def crawl():
                if crawl.calls==0:
                    crawl.calls+=1;raise RuntimeError('network error')
                bot.stop_requested.set()
            crawl.calls=0;bot.crawl=crawl
            with patch('lite.bot.asyncio.sleep',new_callable=AsyncMock) as wait:
                await bot.run()
                wait.assert_awaited_once_with(30)
            self.assertEqual(crawl.calls,1)
        asyncio.run(scenario())
    def test_stop_before_loop_starts(self):
        async def scenario():
            bot=Bot(self.store,queue.Queue());bot.sid=self.sid;bot.stop_requested.set();bot.crawl=AsyncMock()
            await bot.run();bot.crawl.assert_not_awaited()
        asyncio.run(scenario())
    def test_resolve_browser(self):
        self.assertEqual(resolve_browser({}),('chromium','Chromium'))
        self.assertEqual(resolve_browser({'browser':'Chromium'}),('chromium','Chromium'))
        self.assertEqual(resolve_browser({'browser':'chromium'}),('chromium','Chromium'))
        with self.assertRaises(ValueError):
            resolve_browser({'browser':'firefox'})
    def test_crawl_launches_selected_browser(self):
        from types import SimpleNamespace
        async def scenario(browser_opt, expected_msg, ultra_fast=False):
            events=queue.Queue();bot=Bot(self.store,events)
            bot.sid=self.sid;bot.config={'browser':browser_opt,'headless':True,'block_media':False,'mobile_mode':False,'summary':False,'scroll':2,'refresh':60}
            if ultra_fast:
                bot.config['ultra_fast'] = True
            page=SimpleNamespace(set_default_timeout=lambda *a:None,goto=AsyncMock())
            context=SimpleNamespace(new_page=AsyncMock(return_value=page),route=AsyncMock())
            browser=SimpleNamespace(new_context=AsyncMock(return_value=context),close=AsyncMock())
            chromium_launcher=SimpleNamespace(launch=AsyncMock(return_value=browser))
            pw=SimpleNamespace(chromium=chromium_launcher)
            class _CM:
                async def __aenter__(self):return pw
                async def __aexit__(self,*a):return False
            bot.scroll_loop=AsyncMock()
            with patch('lite.bot.async_playwright',return_value=_CM()),patch('lite.bot.asyncio.sleep',new_callable=AsyncMock) as sleep:
                await bot.crawl()
            sleep.assert_awaited_once_with(0.5 if ultra_fast else 3)
            if ultra_fast:
                context.route.assert_awaited_once()
                pattern, handle_route = context.route.await_args.args
                self.assertEqual(pattern, '**/*')
                for resource_type in ('image', 'media', 'font', 'xhr', 'stylesheet'):
                    route = SimpleNamespace(request=SimpleNamespace(resource_type=resource_type, url='https://www.facebook.com/test'),
                                            abort=AsyncMock(), continue_=AsyncMock())
                    await handle_route(route)
                    if resource_type in ('image', 'media', 'font'):
                        route.abort.assert_awaited_once()
                        route.continue_.assert_not_awaited()
                    else:
                        route.continue_.assert_awaited_once()
                        route.abort.assert_not_awaited()
            else:
                context.route.assert_not_awaited()
            chromium_launcher.launch.assert_awaited_once_with(headless=True,timeout=30000)
            emitted=[]
            while not events.empty():emitted.append(events.get_nowait())
            self.assertIn(('status',self.sid,expected_msg),emitted)
        asyncio.run(scenario('chromium','Membuka Chromium…'))
        asyncio.run(scenario('chromium','Membuka Chromium · Ultra Fast…', ultra_fast=True))

    def test_graphql_extractor_and_response_listener(self):
        from types import SimpleNamespace
        payload = '''for (;;);
{"data":{"ad_library_main":{"search_results_connection":{"edges":[
  {"node":{"collated_results":[
    {"ad_archive_id":"111222333444","is_active":true,"snapshot":{
      "link_url":"https://l.facebook.com/l.php?u=https%3A%2F%2Fshop.example.com%2Fpromo%3Fid%3D1&h=abc",
      "original_image_url":"https://external-cdn.example.com/should_ignore.jpg",
      "body":{"text":"Order di https://wa.me/628123456789 sekarang."}
    }},
    {"adArchiveID":"555666777888","active_status":"INACTIVE","snapshot":{
      "cards":[{"cta_link":"https://tokopedia.link/produkA"}]
    }}
  ]}}
]}}}}'''
        rows, ad_ids = extract_graphql_rows(payload)
        self.assertEqual(ad_ids, {'111222333444', '555666777888'})
        urls = {(r['adId'], r['destinationUrl'], r['adStatus']) for r in rows}
        self.assertIn(('111222333444', 'https://shop.example.com/promo?id=1', 'active'), urls)
        self.assertIn(('111222333444', 'https://wa.me/628123456789', 'active'), urls)
        self.assertIn(('555666777888', 'https://tokopedia.link/produkA', 'inactive'), urls)
        self.assertEqual(len(urls), 3)
        self.assertEqual(clean_destination_url('https://www.facebook.com/ads/library/'), '')

        async def scenario():
            events = queue.Queue()
            bot = Bot(self.store, events)
            bot.sid = self.sid
            handler = bot._make_response_handler()
            resp = SimpleNamespace(
                url='https://www.facebook.com/api/graphql/',
                request=SimpleNamespace(resource_type='xhr'),
                text=AsyncMock(return_value=payload),
            )
            handler(resp)
            if bot._graphql_tasks:
                await asyncio.gather(*list(bot._graphql_tasks))
            self.assertEqual(self.store.get(self.sid)['count'], 3)
            self.assertEqual(bot.graphql_total_cards, 2)
        asyncio.run(scenario())


class SummaryTests(unittest.TestCase):
    def test_timeout_skips_and_cooldown_preserves_stop(self):
        from lite.summary import summaries
        from playwright.async_api import TimeoutError
        from types import SimpleNamespace
        async def scenario():
            bad=SimpleNamespace(evaluate=AsyncMock(return_value={'key':'a','eligible':True}),click=AsyncMock(side_effect=TimeoutError('unstable')),dispose=AsyncMock())
            good=SimpleNamespace(evaluate=AsyncMock(return_value={'key':'b','eligible':True}),click=AsyncMock(),dispose=AsyncMock())
            page=SimpleNamespace(get_by_role=lambda *a,**k:SimpleNamespace(element_handles=AsyncMock(return_value=[bad,good])),is_closed=lambda:False)
            logs=[];engine=SimpleNamespace(store=SimpleNamespace(log=lambda *a:logs.append(a)))
            with patch('lite.summary.close_summary',new=AsyncMock(return_value=True)),patch('lite.summary.capture',new=AsyncMock()) as capture,patch('lite.summary.asyncio.sleep',new=AsyncMock()):
                retries={}
                self.assertTrue(await summaries(engine,'s',page,'u',retries))
                self.assertTrue(await summaries(engine,'s',page,'u',retries))
                self.assertEqual(bad.click.await_count,1);self.assertEqual(good.click.await_count,1)
                self.assertEqual(capture.await_count,1);self.assertTrue(logs)
                bad.click.side_effect=asyncio.CancelledError()
                with self.assertRaises(asyncio.CancelledError):await summaries(engine,'s',page,'u',{})
        asyncio.run(scenario())

    def test_dialog_prevents_clicks(self):
        from lite.summary import summaries
        async def scenario():
            with patch('lite.summary.close_summary',new=AsyncMock(return_value=False)):
                self.assertFalse(await summaries(None,'s',None,'u'))
        asyncio.run(scenario())

if __name__=='__main__':unittest.main()
