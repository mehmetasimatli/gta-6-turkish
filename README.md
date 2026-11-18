# GTA 6 Türkçe Ekran Çevirisi

PS5'ten Kick'e yayın yaparken oyundaki tüm İngilizce yazıları (altyazılar, menüler,
görev yazıları) okuyup DeepL ile Türkçeye çevirir ve OBS'te her yazının tam üstüne
Türkçesini koyar. İzleyici İngilizceyi hiç görmez.

## Nasıl çalışır

```
PS5 ─► Capture card ─► OBS "oyun" kaynağı
                          │
                          ├─► Sanal Kamera (gecikmesiz) ─► altyazi.py: ekrandaki yazıları okur (RapidOCR)
                          │                                   └─► DeepL ile çevirir (önbellekli)
                          │
                          └─► "Oyun Gecikmeli" sahnesi (2,5 sn gecikmeli) ─► yayın
                                   + "ceviri" tarayıcı kaynağı (http://localhost:8765) üstte
```

Yayın görüntüsü 2,5 sn geride olduğu için program her yazının çevirisini izleyici
o yazıyı görmeden hazırlar. Her yazının başlangıç/bitiş anı tutulur; sayfa Türkçeyi
tam o aralıkta gösterir. Çeviri henüz gelmediyse boş siyah kutu İngilizceyi kapatır.

## Kurulum (bir kez)

1. `.env` dosyası (GitHub'a yüklenmez):
   ```
   DEEPL_API_KEY=...:fx
   OBS_WS_PASSWORD=...
   ```
2. Python ortamı:
   ```
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
3. OBS:
   - Araçlar → WebSocket Sunucu Ayarları → etkin.
   - Sahnede `oyun` (oyun görüntüsü) ve `ceviri` (Tarayıcı, 1920x1080) kaynakları.
   - Sanal Kamera ⚙️ → Çıkış Türü: **Kaynak**, Kaynak: **oyun**.
   - `.venv\Scripts\python.exe obs_kurulum.py` → gecikmeli sahneyi, ses gecikmesini ve
     hizalamayı otomatik ayarlar. Capture card gelince:
     `obs_kurulum.py --oyun "<capture kaynağı>" --ses "<capture kaynağı>"`

## Kullanım

OBS'i açın, sonra `baslat.bat`'a (masaüstünde "GTA Ceviri") çift tıklayın.

Faydalı seçenekler (`altyazi.py`):
- `--liste` : ekranları/kameraları listeler (Sanal Kamera numarasını bulmak için)
- `--kaynak kamera:N` : Sanal Kamera numarası (capture kart takılıyken 2)
- `--resim dosya.png` : tek bir ekran görüntüsünü dener
- `--cevirmen test` : DeepL kullanmadan yerleşimi dener
- `--ayrinti` : her okumada ne görüldüğünü yazdırır

## Durum (Kasım 2026)

- [x] Ekran okuma + DeepL çeviri + önbellek
- [x] OBS'te birebir hizalı, gecikmeli yerleşim (testte 542 karede 0 İngilizce sızıntı)
- [x] OBS WebSocket ile otomatik kurulum
- [x] Capture card: UGREEN 25773 (OBS'te MJPEG 1080p60 seçili olmalı; YUY2 siyah ekran verir)
- [x] Yazı rengi/zemini oyundan ölçülüyor, başlıklar ayrı, kayan yazılar takip ediliyor
- [x] `sozluk.json`: DeepL'in yanlış çevirdiklerini elle düzeltme
- [x] `isimler.txt`: çevrilmeyecek isimler (oyun/yer/karakter adları). Büyük/küçük harfe
      duyarlı: "A Way Out" korunur, cümle içindeki "a way out" çevrilir. Elle doldurulur
      (otomatik öğrenme OCR hatalarını da isim sandığı için kaldırıldı).
- [x] Büyük başlık + küçük alt başlık, menü öğeleri ve konuşan kişinin adı ("ALEXIOS") ayrı kutularda
- [x] Çift altyazı (varsayılan): oyunun İngilizce altyazısı kalır, Türkçesi sarı yazıyla hemen
      üstünde. `?altyazi=ort` → İngilizceyi siyah kutuyla örter, `?altyazi=oyun` → eski renk ölçümlü hal
- [x] `sozluk.json`'da GTA 6 arayüz kelimeleri (Turn Left, View on map, Drink...), BÜYÜK harfli
      yazının çevirisi de büyük harf; DeepL'e GTA bağlamı + samimi dil
- [x] Altyazı şeridi (ekranın alt %28'i) ayrı bir iş parçacığında ~0,2 sn'de bir okunur;
      ekranın geri kalanı paralel. Testte çevirinin hazır olma süresi ort. 0,59 → 0,33 sn,
      en kötü 1,25 → 0,70 sn. Kapatmak için `--serit 0`
- [ ] GTA argosu için sözlük (ör. "bricks" → uyuşturucu paketi)
- [ ] Sanal Kamera numarasını otomatik bulma
