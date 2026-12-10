# ⚡ Kilat — Pengurus Muat Turun Pantas

Download manager sendiri (gaya IDM), dengan UI moden dan empat enjin: Kilat, aria2, Video dan **Torrent**.

## Pasang (Windows 10/11)
1. Pasang **Python 3.10+** dari python.org (tanda **Add python.exe to PATH**).
2. Dua kali klik **`setup.bat`**. Ia memasang pywebview, yt-dlp dan miniupnpc, memuat turun aria2, dan bertanya sama ada mahu memasang FFmpeg.
3. Jalankan **`Kilat.bat`**, atau bina **`build.bat`** untuk dapat `dist\Kilat\Kilat.exe` (boleh pin ke taskbar).
4. Extension pelayar: buka `chrome://extensions` (atau `edge://extensions`), hidupkan **Developer mode**, klik **Load unpacked** dan pilih folder **`extension`**.

## Apa yang buat ia laju
| Ciri | Penerangan |
|---|---|
| Berbilang sambungan | Sehingga 32 sambungan untuk satu fail (HTTP Range) |
| Pembahagian dinamik + pusingan akhir | Sambungan yang habis awal ambil alih kerja, dan kepingan yang paling lama siap dipecah semula |
| **Ganti sambungan lembap** | Sambungan < 25% laju purata diputus dan disambung semula, dan IP yang lembap dielak |
| **Auto-tala** | Mula 4 sambungan, tambah ~50% setiap 2 saat selagi laju naik |
| **Keep-alive** | Sambungan TCP/TLS diguna semula, jadi tiada handshake baharu |
| **Multi-IP** | Sambungan diagih ke sehingga 4 IP pelayan/CDN |
| **Multi-mirror** | Tampal beberapa pautan untuk fail yang sama (butang ＋ Mirror). Saiz disahkan dulu |
| **Enjin aria2** | Pilih "aria2" pada bar pautan atau dalam Tetapan |
| **Video** | YouTube, Facebook, TikTok, Instagram, X, Vimeo dan .m3u8 melalui yt-dlp (16 cebisan serentak). Pilih kualiti dalam Tetapan |

## Torrent
| Ciri | Penerangan |
|---|---|
| Magnet & .torrent | Tampal magnet, klik **📎 .torrent**, atau seret fail .torrent ke tetingkap |
| Pembuka magnet | Tetapan → **Jadikan Kilat pembuka magnet & fail .torrent**. Selepas itu, klik pautan magnet di mana-mana pelayar terus membuka Kilat |
| Pilih fail | Torrent berbilang fail akan bertanya fail mana yang mahu dimuat turun (ada butang *Video sahaja*) |
| Tracker awam automatik | Senarai tracker terbaik (ngosang/trackerslist) dikemas kini setiap hari |
| UPnP | Port torrent dibuka sendiri pada router. Status ditunjukkan di bar sisi (terbuka / CGNAT / tertutup) |
| Seed | Terus berhenti, nisbah 1.0, 30 minit, atau sehingga anda hentikan |
| Pratonton | Awal dan akhir fail dimuat turun dahulu supaya video boleh ditonton lebih awal |
| Sambung semula | Jeda atau tutup app, dan sambung semula dari tempat terakhir (metadata magnet disimpan) |

Semua torrent berkongsi **satu** proses aria2 (satu port, satu DHT), sama seperti klien torrent sebenar.

**Laju torrent** bergantung terutamanya pada bilangan seeder dan sama ada port anda terbuka. Jika status menunjukkan **CGNAT**, ISP anda berkongsi IP awam (biasa untuk internet mudah alih/5G). Port tidak boleh dibuka tanpa minta IP awam daripada ISP.

## Ciri tambahan
| Ciri | Cara guna |
|---|---|
| **Segar pautan** | Pautan tamat tempoh (HTTP 403)? Tekan ↻ pada baris, tampal pautan baharu dan muat turun disambung dari tempat terakhir. Jika anda klik muat turun semula di pelayar, Kilat kenal fail yang sama dan tawarkan untuk menyambung secara automatik |
| **Pautan awan** | Google Drive, Dropbox, OneDrive/SharePoint, MediaFire dan Mega (dengan dekripsi) terus jadi muat turun berbilang sambungan. Tampal sahaja pautan kongsinya |
| **Susun ikut jenis** | Fail siap masuk sendiri ke Video / Muzik / Dokumen / Gambar / Program / Arkib / Torrent |
| **Ekstrak automatik** | ZIP, 7z dan TAR (RAR jika 7-Zip dipasang). Pilihan: padam arkib selepas diekstrak |
| **Checksum** | Masukkan SHA-256/MD5 semasa menambah, atau tekan *Sahkan dengan checksum* selepas siap. Arkib dengan checksum salah tidak akan diekstrak |
| **Pukal** | Lagi ▾ → Muat turun pukal. Satu pautan setiap baris, corak `[001-120]`, `[1-50:2]`, `[a-z]` |
| **Tangkap dari laman** | Lagi ▾ → Tangkap dari laman. Semua PDF/MP4/ZIP dalam satu laman (pilihan: 1 tahap laman berkaitan) |
| **Playlist YouTube** | Tampal pautan playlist atau saluran, pilih video, dan semuanya masuk ke satu folder. Sari kata BM/EN dalam Tetapan → Video |
| **Dulang sistem** | Tutup tetingkap dan Kilat terus berjalan. Notifikasi Windows bila siap atau gagal |
| **Kawalan jauh telefon** | Tetapan → Telefon → hidupkan, imbas kod QR (Wi-Fi sama). Tambah ke Skrin Utama untuk ikon |
| **Bot Telegram** | Tetapan → Telefon. Buat bot dengan @BotFather, tampal token, hantar kod pasangan. Kongsi pautan dari mana-mana dan anda dapat mesej "✅ Siap" |

## Tip
- Ctrl+V di mana-mana dalam app untuk tampal pautan. Pautan fail/video yang disalin juga ditawarkan secara automatik.
- Klik satu baris untuk lihat **peta sambungan**, laju setiap sambungan dan IP yang digunakan.
- Klik kanan dalam pelayar: **⚡ Muat turun dengan Kilat**. Di halaman YouTube dan seumpamanya: **⚡ Muat turun video halaman ini**.
- Data disimpan di `%APPDATA%\Kilat`. Fail lalai di `Downloads\Kilat`.

## Had
- Tidak boleh melebihi laju pakej internet anda. Kilat paling membantu bila pelayan yang menghadkan laju setiap sambungan.
- Muat turun video tertakluk pada terma laman berkenaan. Guna untuk kandungan yang anda berhak simpan.
- Torrent itu sah, tetapi memuat turun bahan cetak rompak melanggar Akta Hak Cipta 1987. Rangkaian pejabat/hospital biasanya menyekat torrent.
