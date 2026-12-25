import contextlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from lite import cli
from lite.storage import Store

URL = 'https://www.facebook.com/ads/library/?active_status=active&country=ID&q=sepatu'
ROW = {'adId': '123456', 'destinationUrl': 'https://example.com/a'}


class FakeBot:
    def __init__(self, store, events):
        self.store, self.events = store, events

    running = property(lambda self: self.thread.is_alive())

    def start(self, sid, config):
        FakeBot.config = config

        def work():
            self.store.save_rows(sid, [ROW])
            self.events.put(('count', sid, 1))
            self.events.put(('done', sid, 'Selesai.'))
        self.thread = threading.Thread(target=work)
        self.thread.start()

    def stop(self):
        pass


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(['--data', str(self.dir), *args])
        return code, out.getvalue(), err.getvalue()

    def seed(self, name='Tes'):
        store = Store(self.dir / 'lite.sqlite3')
        sid = store.create(name, URL)
        store.save_rows(sid, [ROW])
        return store, sid

    def test_start_passes_options_and_exports(self):
        csv = self.dir / 'hasil.csv'
        with patch('lite.cli.Bot', FakeBot), patch('lite.cli.check_browser'):
            code, out, err = self.run_cli('start', URL, '-n', 'Sepatu', '--ultra-fast', '--mobile',
                                          '--scroll', '0,5', '--export', str(csv))
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(FakeBot.config, dict(headless=True, block_media=True, summary=False, mobile_mode=True,
                                              ultra_fast=True, browser='chromium', scroll=0.5, refresh=60))
        self.assertIn('123456', csv.read_text(encoding='utf-8-sig'))
        self.assertIn('Sepatu', self.run_cli('list')[1])

    def test_bad_input_creates_no_session(self):
        for url in ('https://example.com/', 'https://www.facebook.com/ads/library/'):
            self.assertEqual(self.run_cli('start', url)[0], 1)
        self.assertIn('Belum ada sesi', self.run_cli('list')[1])

    def test_headed_without_display_is_rejected(self):
        env = {k: v for k, v in os.environ.items() if k not in ('DISPLAY', 'WAYLAND_DISPLAY')}
        with patch.dict(os.environ, env, clear=True):
            code, _, err = self.run_cli('start', URL, '--headed')
        self.assertEqual(code, 1)
        self.assertIn('display', err)

    def test_session_lookup_show_and_export_overwrite(self):
        _, sid = self.seed()
        self.assertIn('https://example.com/a\t', self.run_cli('show', sid[:6])[1])
        self.assertEqual(self.run_cli('show', 'zzz')[0], 1)
        out = str(self.dir / 'x.csv')
        self.assertEqual(self.run_cli('export', '-o', out)[0], 0)
        self.assertEqual(self.run_cli('export', '-o', out)[0], 1)
        self.assertEqual(self.run_cli('export', '-o', out, '--force')[0], 0)

    def test_running_session_is_protected(self):
        store, sid = self.seed()
        lock = cli.Lock(self.dir)
        self.assertTrue(lock.acquire(sid))
        self.addCleanup(lock.release)
        store.status(sid, 'running')
        self.assertIn('running', self.run_cli('list')[1])
        self.assertEqual(self.run_cli('delete', sid, '--yes')[0], 1)
        self.assertIn(sid[:8], self.run_cli('start', URL)[2])
        lock.release()
        self.assertIn('stopped', self.run_cli('list')[1])
        self.assertEqual(self.run_cli('delete', sid, '--yes')[0], 0)
        self.assertIn('Tidak ada', self.run_cli('stop')[1])


if __name__ == '__main__':
    unittest.main()
