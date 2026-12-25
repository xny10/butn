# AdRadar Lite CLI · Ubuntu

Meta Ads Library → URL tujuan + link iklan → CSV, sepenuhnya dari terminal. Tidak butuh desktop, cocok untuk server/VPS lewat SSH. Browser yang dipakai hanya Chromium. Mesin crawler dan format database sama dengan versi Windows.

## Instalasi

Butuh Ubuntu 22.04+ (Python 3.10+) dan internet.

```bash
unzip adradar-lite-ubuntu-cli.zip
cd adradar-lite-cli
./install_ubuntu.sh   # termasuk Chromium
```

Jangan awali dengan `sudo`. Installer meminta sudo sendiri untuk paket sistem.

## Pakai

```bash
./adradar start                      # URL dan nama sesi ditanyakan
./adradar start 'https://www.facebook.com/ads/library/?active_status=active&country=ID&q=sepatu' -n "Sepatu" --export sepatu.csv
```

**URL wajib diapit tanda kutip tunggal.** Tanpa itu, `&` memotong URL di shell. Ctrl+C menghentikan crawl; hasil tetap tersimpan.

| Perintah | Fungsi |
|---|---|
| `start [URL]` | Mulai sesi baru |
| `resume [SESI]` | Lanjutkan sesi; pencarian diulang dari atas, hasil lama tidak digandakan |
| `stop` | Hentikan sesi yang berjalan, termasuk dari terminal lain |
| `list [--all]` | Daftar sesi |
| `show [SESI] [-p 2]` | Lihat hasil, 100 baris per halaman |
| `export [SESI] [-o FILE.csv] [--force]` | Ekspor CSV, bisa saat crawl berjalan |
| `delete SESI [-y]` | Hapus sesi dan hasilnya |

`SESI` boleh berupa awal ID dari `list`. Jika dikosongkan, dipakai sesi yang paling baru dibuat.

### Opsi `start` dan `resume`

| Opsi | Padanan di GUI Windows |
|---|---|
| `--headed` | Headless dimatikan; butuh display atau `xvfb-run` |
| `--allow-media` | Blokir gambar/video/font dimatikan |
| `--summary` | Buka detail ringkasan |
| `--mobile` | Mode mobile |
| `--ultra-fast` | Ultra Fast |
| `--scroll 1` | Jeda scroll, 0.3–30 detik |
| `--refresh 60` | Tunggu saat macet, 10–3600 detik |
| `--export FILE.csv` | Ekspor otomatis saat selesai atau dihentikan |
| `-d`, `--detach` | Jalan di latar belakang; tetap hidup setelah SSH ditutup |

Pengaturan tidak disimpan per sesi. Tulis lagi opsinya saat `resume`.

### Latar belakang

```bash
./adradar start 'URL' -d --export hasil.csv
tail -f data/adradar.log
./adradar stop
```

## Data

- Hasil ada di `data/lite.sqlite3`. Ganti folder dengan `--data FOLDER` (sebelum nama perintah) atau variabel `ADRADAR_LITE_DATA`.
- **Pindah dari Windows:** tutup aplikasi Windows, lalu salin seluruh folder `data` ke folder ini.
- Hanya satu crawl per folder data.
- Backup: jalankan `stop`, lalu salin folder `data`.

## Perlu diketahui

- Bot berhenti sendiri setelah tiga kali pemulihan scroll tanpa kartu baru. Itu bukan bukti semua iklan sudah terambil.
- Bot tidak melewati login atau CAPTCHA. Jika hasil nol terus, coba `--allow-media`, jeda `--scroll` lebih panjang, atau `--headed`.
- Error yang tidak dikenali dicoba ulang tiap 30 detik sampai dihentikan.

## Tes

```bash
.venv/bin/python -m unittest discover -s tests
```

Folder `docs/` berisi catatan perubahan dari versi Windows; petunjuk `.bat` dan tombol GUI di dalamnya tidak berlaku di sini.
