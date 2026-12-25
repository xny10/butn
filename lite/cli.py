"""Antarmuka terminal untuk AdRadar Lite (pengganti GUI Tkinter)."""
import argparse
import fcntl
import os
import queue
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .bot import Bot
from .storage import Store, validate_url

AD_LINK = 'https://www.facebook.com/ads/library/?id='
ROOT = Path(__file__).resolve().parent.parent
PROGRESS_LOG_INTERVAL = 30


class CliError(Exception):
    pass


# ---------- lock: satu crawler per folder data ----------

class Lock:
    """flock dilepas otomatis oleh OS saat proses mati. Isi file: '<pid> <id sesi>'."""

    def __init__(self, directory):
        self.path = directory / 'app.lock'
        self.file = None

    def acquire(self, sid='', wait=0.0):
        f = open(self.path, 'a+', encoding='ascii')
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    f.close()
                    return False
                time.sleep(0.1)
        if sid:
            f.truncate(0)
            f.write(f'{os.getpid()} {sid}')
            f.flush()
        self.file = f
        return True

    def release(self):
        if self.file:
            self.file.close()
            self.file = None

    def holder(self):
        """(pid, sid) crawler yang sedang berjalan, atau None."""
        if self.acquire():
            self.release()
            return None
        parts = self.path.read_text(encoding='ascii').split()
        return (int(parts[0]), parts[1]) if len(parts) == 2 else (0, '')


def open_store(directory):
    lock = Lock(directory)
    free = lock.acquire()
    try:
        return Store(directory / 'lite.sqlite3', recover=free)
    finally:
        lock.release()


def all_sessions(store):
    offset = 0
    while page := store.history(offset):
        yield from page
        offset += len(page)


def find_session(store, ref):
    sessions = list(all_sessions(store))
    if not sessions:
        raise CliError('Belum ada sesi. Mulai dengan: ./adradar start')
    if ref == 'last':
        return sessions[0]
    matches = [s for s in sessions if s['id'].startswith(ref.lower())]
    if not matches:
        raise CliError(f'Sesi "{ref}" tidak ditemukan. Lihat: ./adradar list')
    if len(matches) > 1:
        raise CliError(f'ID "{ref}" cocok dengan {len(matches)} sesi. Tulis lebih panjang.')
    return matches[0]


# ---------- output ----------

class Printer:
    """Terminal: baris progres ditimpa. Log/pipe: progres dibatasi agar log tidak membengkak."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.tty = self.stream.isatty()
        self.last_progress = float('-inf')
        self.open_line = False

    def progress(self, text):
        line = f'[{datetime.now():%H:%M:%S}] {text}'
        if self.tty:
            width = shutil.get_terminal_size().columns - 1
            self._write('\r\033[K' + line[:width])
            self.open_line = True
        elif time.monotonic() - self.last_progress >= PROGRESS_LOG_INTERVAL:
            self.last_progress = time.monotonic()
            self._write(line + '\n')

    def line(self, text):
        prefix = '\n' if self.open_line else ''
        self.open_line = False
        self._write(f'{prefix}[{datetime.now():%H:%M:%S}] {text}\n')

    def _write(self, text):
        try:
            self.stream.write(text)
            self.stream.flush()
        except OSError:
            pass  # terminal/pipe sudah tertutup; crawl tetap harus berhenti dengan rapi


def is_progress(message):
    return 'pasangan URL–iklan tersimpan' in message or message.startswith('Drain DOM')


# ---------- crawl ----------

def crawl_config(args):
    return dict(headless=not args.headed, block_media=not args.allow_media, summary=args.summary,
                mobile_mode=args.mobile, ultra_fast=args.ultra_fast, browser='chromium',
                scroll=args.scroll, refresh=args.refresh)


def check_browser(args):
    if args.headed and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        raise CliError('--headed butuh display. Di server, hapus --headed atau pakai: xvfb-run ./adradar …')
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        path = p.chromium.executable_path
    if not Path(path).exists():
        raise CliError('Chromium belum terpasang. Jalankan: ./install_ubuntu.sh')


def check_export_path(path, force):
    if path.is_dir():
        raise CliError(f'{path} adalah folder. Tulis nama file CSV.')
    if not path.parent.is_dir():
        raise CliError(f'Folder {path.parent} tidak ada.')
    if path.exists() and not force:
        raise CliError(f'{path} sudah ada. Tambahkan --force untuk menimpa.')


def busy_error(holder):
    sid = holder[1][:8] if holder else '?'
    return CliError(f'Masih ada sesi berjalan ({sid}). Hentikan dulu: ./adradar stop')


def run_crawl(directory, store, sid, args):
    lock = Lock(directory)
    if not lock.acquire(sid, wait=1.5):
        raise busy_error(lock.holder())
    out = Printer()
    events = queue.Queue()
    bot = Bot(store, events)
    stopping = False

    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True
        bot.stop()

    signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous = {s: signal.signal(s, request_stop) for s in signals}
    try:
        out.line(f'Sesi {sid[:8]} dimulai. Ctrl+C untuk berhenti; hasil tersimpan otomatis.')
        bot.start(sid, crawl_config(args))
        announced = False
        while True:
            if stopping and not announced:
                announced = True
                out.line('Menghentikan proses dan menutup browser…')
            try:
                kind, _, value = events.get(timeout=0.3)
            except queue.Empty:
                if not bot.running and events.empty():
                    break
                continue
            if kind == 'done':
                out.line(value)
                break
            if kind == 'count':
                out.progress(f'{value} pasangan URL–iklan tersimpan')
            elif kind == 'status':
                (out.progress if is_progress(value) else out.line)(value)
        bot.thread.join(15)
        out.line(f"Total: {store.get(sid)['count']} pasangan URL–iklan.")
        if args.export:
            count = store.export(sid, args.export)
            out.line(f'CSV tersimpan: {count} baris · {args.export}')
        else:
            out.line(f'Ekspor: ./adradar export {sid[:8]}')
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)
        lock.release()


def run_detached(directory, sid, args):
    log = directory / 'adradar.log'
    command = [sys.executable, str(ROOT / 'run.py'), '--data', str(directory), 'resume', sid,
               '--scroll', str(args.scroll), '--refresh', str(args.refresh)]
    for flag in ('headed', 'allow_media', 'summary', 'mobile', 'ultra_fast'):
        if getattr(args, flag):
            command.append('--' + flag.replace('_', '-'))
    if args.export:
        command += ['--export', str(args.export), '--force']
    with open(log, 'a', encoding='utf-8') as f:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=f,
                                 start_new_session=True)
    lock = Lock(directory)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        holder = lock.holder()
        if holder and holder[1] == sid:
            print(f'Sesi {sid[:8]} berjalan di latar belakang (PID {child.pid}).')
            print(f'Pantau : tail -f "{log}"')
            print('Hentikan: ./adradar stop')
            return
        if child.poll() is not None:
            break
        time.sleep(0.2)
    raise CliError(f'Proses latar belakang gagal dimulai. Periksa: {log}')


def launch(directory, args, pick_session):
    if args.export:
        args.export = args.export.expanduser().resolve()
        check_export_path(args.export, args.force)
    lock = Lock(directory)
    if holder := lock.holder():
        raise busy_error(holder)
    check_browser(args)
    store = open_store(directory)
    sid = pick_session(store)
    if args.detach:
        run_detached(directory, sid, args)
    else:
        run_crawl(directory, store, sid, args)


# ---------- perintah ----------

def cmd_start(directory, args):
    url = args.url
    if not url:
        if not sys.stdin.isatty():
            raise CliError('URL Ads Library wajib diisi.')
        url = input('URL Ads Library: ')
        if args.name is None:
            args.name = input('Nama sesi (opsional): ')
    url = validate_url(url)
    if '?' not in url:
        raise CliError('URL tidak punya filter pencarian. Tempel URL lengkap dari browser, dalam tanda kutip.')
    if '&' not in url:
        print("Peringatan: URL hanya berisi satu parameter. Jika terpotong, apit URL dengan tanda kutip tunggal.",
              file=sys.stderr)
    launch(directory, args, lambda store: store.create((args.name or '').strip(), url))


def cmd_resume(directory, args):
    launch(directory, args, lambda store: find_session(store, args.session)['id'])


def cmd_list(directory, args):
    store = open_store(directory)
    sessions = list(all_sessions(store))
    if not sessions:
        print('Belum ada sesi.')
        return
    print(f"{'ID':<10}{'JUMLAH':>8}  {'STATUS':<9}{'DIBUAT':<18}NAMA")
    for s in sessions if args.all else sessions[:20]:
        created = datetime.fromisoformat(s['created']).astimezone()
        print(f"{s['id'][:8]:<10}{s['count']:>8}  {s['status']:<9}{created:%Y-%m-%d %H:%M}  {s['name']}")
    if not args.all and len(sessions) > 20:
        print(f'… {len(sessions) - 20} sesi lagi. Tampilkan semua: ./adradar list --all')


def cmd_show(directory, args):
    store = open_store(directory)
    session = find_session(store, args.session)
    offset = (args.page - 1) * 100
    rows = store.rows(session['id'], offset)
    for r in rows:
        print(f"{r['url']}\t{AD_LINK}{r['ad_id']}")
    first = offset + 1 if rows else 0
    print(f"{session['name']}: baris {first}–{offset + len(rows) if rows else 0} dari {session['count']}", file=sys.stderr)


def cmd_export(directory, args):
    store = open_store(directory)
    session = find_session(store, args.session)
    path = (args.output or Path(f"adradar_{session['id'][:8]}.csv")).expanduser().resolve()
    check_export_path(path, args.force)
    count = store.export(session['id'], path)
    print(f'CSV tersimpan: {count} baris · {path}')


def cmd_delete(directory, args):
    store = open_store(directory)
    session = find_session(store, args.session)
    holder = Lock(directory).holder()
    if holder and holder[1] == session['id']:
        raise CliError('Sesi ini masih berjalan. Hentikan dulu: ./adradar stop')
    if not args.yes:
        if not sys.stdin.isatty():
            raise CliError('Tambahkan --yes untuk menghapus tanpa konfirmasi.')
        answer = input(f"Hapus \"{session['name']}\" beserta {session['count']} hasil? [y/N] ")
        if answer.strip().lower() not in ('y', 'ya', 'yes'):
            print('Dibatalkan.')
            return
    store.delete(session['id'])
    print(f"Sesi {session['id'][:8]} dihapus.")


def cmd_stop(directory, args):
    lock = Lock(directory)
    holder = lock.holder()
    if not holder:
        print('Tidak ada sesi yang berjalan.')
        return
    pid, sid = holder
    if not pid:
        raise CliError('Proses baru dimulai. Coba lagi sebentar.')
    os.kill(pid, signal.SIGTERM)
    print(f'Menghentikan sesi {sid[:8]}…')
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if not lock.holder():
            print('Berhenti. Hasil tersimpan.')
            return
        time.sleep(0.3)
    raise CliError(f'Proses {pid} belum berhenti setelah 40 detik.')


# ---------- parser ----------

def number(cast, low, high):
    def parse(value):
        try:
            result = cast(value.replace(',', '.'))
        except ValueError:
            raise argparse.ArgumentTypeError(f'"{value}" bukan angka yang valid')
        if not low <= result <= high:
            raise argparse.ArgumentTypeError(f'harus {low}–{high}')
        return result
    return parse


def build_parser():
    parser = argparse.ArgumentParser(prog='adradar', description='AdRadar Lite CLI: Meta Ads Library → CSV.')
    parser.add_argument('--data', type=Path, metavar='FOLDER',
                        help='folder database (default: ADRADAR_LITE_DATA atau ./data di folder aplikasi)')
    sub = parser.add_subparsers(dest='command', required=True, metavar='PERINTAH')

    crawl = argparse.ArgumentParser(add_help=False)
    crawl.add_argument('--ultra-fast', action='store_true', help='jeda lebih singkat, blokir media otomatis')
    crawl.add_argument('--mobile', action='store_true', help='mode mobile, lebih ringan')
    crawl.add_argument('--summary', action='store_true', help='buka detail ringkasan (lebih berat)')
    crawl.add_argument('--allow-media', action='store_true', help='jangan blokir gambar/video/font')
    crawl.add_argument('--headed', action='store_true', help='tampilkan jendela browser (butuh display)')
    crawl.add_argument('--scroll', type=number(float, 0.3, 30), default=1.0, metavar='DETIK', help='jeda scroll 0.3–30 (default: 1)')
    crawl.add_argument('--refresh', type=number(int, 10, 3600), default=60, metavar='DETIK', help='tunggu saat macet 10–3600 (default: 60)')
    crawl.add_argument('--export', type=Path, metavar='FILE.csv', help='ekspor otomatis saat selesai atau dihentikan')
    crawl.add_argument('--force', action='store_true', help='timpa file --export yang sudah ada')
    crawl.add_argument('-d', '--detach', action='store_true', help='jalankan di latar belakang')

    p = sub.add_parser('start', parents=[crawl], help='mulai sesi baru')
    p.add_argument('url', nargs='?', help='URL Ads Library dalam tanda kutip; kosongkan untuk ditanya')
    p.add_argument('-n', '--name', help='nama sesi')
    p.set_defaults(func=cmd_start)

    def session_arg(p, optional=True):
        p.add_argument('session', metavar='SESI', help='ID sesi (boleh awalnya saja) atau "last"',
                       **(dict(nargs='?', default='last') if optional else {}))

    p = sub.add_parser('resume', parents=[crawl], help='lanjutkan sesi lama')
    session_arg(p)
    p.set_defaults(func=cmd_resume)
    p = sub.add_parser('stop', help='hentikan sesi yang berjalan')
    p.set_defaults(func=cmd_stop)
    p = sub.add_parser('list', help='daftar sesi')
    p.add_argument('--all', action='store_true', help='tampilkan semua sesi')
    p.set_defaults(func=cmd_list)
    p = sub.add_parser('show', help='lihat hasil, 100 baris per halaman')
    session_arg(p)
    p.add_argument('-p', '--page', type=number(int, 1, 10**9), default=1)
    p.set_defaults(func=cmd_show)
    p = sub.add_parser('export', help='ekspor ke CSV')
    session_arg(p)
    p.add_argument('-o', '--output', type=Path, metavar='FILE.csv')
    p.add_argument('--force', action='store_true', help='timpa file yang sudah ada')
    p.set_defaults(func=cmd_export)
    p = sub.add_parser('delete', help='hapus sesi dan hasilnya')
    session_arg(p, optional=False)
    p.add_argument('-y', '--yes', action='store_true', help='tanpa konfirmasi')
    p.set_defaults(func=cmd_delete)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    directory = (args.data or Path(os.environ.get('ADRADAR_LITE_DATA') or ROOT / 'data')).expanduser().resolve()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        args.func(directory, args)
    except (CliError, ValueError, OSError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print('\nDibatalkan.', file=sys.stderr)
        return 130
    return 0
