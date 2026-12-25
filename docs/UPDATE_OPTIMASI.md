# Optimasi scrape panjang

- Scan DOM dibatasi 2.500 node / sekitar 35 ms per putaran dan dilanjutkan dari posisi terakhir. Antrean dikuras sebelum scroll berlanjut; perubahan tidak dibuang saat antrean penuh.
- Mutasi yang sudah dicakup ancestor dalam antrean tidak diantrekan lagi.
- Scroll mendeteksi panel hasil yang dapat discroll; recovery mundur-maju memakai panel yang sama.
- Cooldown tombol footer dipersingkat dari 15 menjadi 3 detik.
- Menghapus modifikasi content-visibility pada kartu React agar tinggi/visibilitas kartu tidak berubah akibat optimasi extractor.
- Tidak reload otomatis saat stuck. Database dan deduplikasi tetap sama.

## Memasang
Stop dan tutup versi lama. Ekstrak paket ini. Data sesi yang terlampir dipertahankan dari file sumber. Jika versi lama memiliki data yang lebih baru, salin seluruh folder data versi lama ketika aplikasi tertutup ke folder paket ini. Jalankan start_windows.bat; jika dependency belum terpasang, jalankan install_windows.bat dahulu.

## Validasi
15 tes Python lulus dengan stub import Playwright (tes memakai mock, tanpa browser nyata). Tes JS: 8 seleksi footer, scroll panel/recovery/fallback, dan scan 18.000 text node bertahap tanpa terpotong. Syntax Python diperiksa.
Belum menjalankan crawl Meta live hingga 6.000+ iklan. Angka pasangan URL-iklan berbeda dari jumlah kartu: kartu tanpa URL atau pasangan duplikat tidak menambah hasil. Tidak ada jaminan seluruh hasil Meta dapat diambil.
