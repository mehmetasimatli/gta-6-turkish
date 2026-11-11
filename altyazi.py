"""
Ekran cevirmeni: oyun goruntusundeki tum Ingilizce yazilari (altyazi, menu,
gorev yazilari...) okur, DeepL ile Turkceye cevirir ve OBS'te her yazinin
tam ustune Turkcesini yerlestirir.

Kullanim:
    python altyazi.py --liste                 # ekranlari ve kameralari listele
    python altyazi.py                         # 1. ekrani oku (test icin)
    python altyazi.py --kaynak kamera:1       # OBS Sanal Kamera (yayinda bunu kullanin)
    python altyazi.py --resim ekran.png       # tek bir ekran goruntusunu dene
    python altyazi.py --cevirmen test         # ceviri yapmadan yerlesimi dene

OBS: Kaynak ekle -> Tarayici -> URL: http://localhost:8765 , 1920x1080
     Bu kaynagi oyun goruntusunun USTUNE koyun.
"""
import argparse
import difflib
import json
import os
import queue
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

KLASOR = Path(__file__).resolve().parent
ONBELLEK = KLASOR / "ceviri_onbellek.json"


def env_oku():
    """.env dosyasindaki ANAHTAR=deger satirlarini ortam degiskenlerine yukler."""
    yol = KLASOR / ".env"
    if not yol.exists():
        return
    for satir in yol.read_text(encoding="utf-8-sig").splitlines():
        if "=" in satir and not satir.lstrip().startswith("#"):
            k, v = satir.split("=", 1)
            if v.strip():
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


# --------------------------------------------------------------------------- #
# Ceviri (onbellekli: ayni yazi iki kez cevrilmez, DeepL kotasi korunur)
# --------------------------------------------------------------------------- #
class Cevirmen:
    def __init__(self, tur):
        self.tur = tur
        self.onbellek = {}
        if ONBELLEK.exists():
            self.onbellek = json.loads(ONBELLEK.read_text(encoding="utf-8"))
        self._kayit_bekliyor = False
        self._kilit = threading.Lock()
        self._bekleyen = set()
        self._kuyruk = queue.Queue()
        threading.Thread(target=self._arka_plan, daemon=True).start()

        if tur == "deepl":
            import deepl

            anahtar = os.environ.get("DEEPL_API_KEY")
            if not anahtar:
                sys.exit("!! DEEPL_API_KEY bulunamadi. .env dosyasina ekleyin.")
            self._deepl = deepl
            self._t = deepl.DeepLClient(anahtar)
            k = self._t.get_usage().character
            print(f"DeepL kotasi   : {k.count:,} / {k.limit:,} karakter kullanildi")
        elif tur == "google":
            from deep_translator import GoogleTranslator

            self._t = GoogleTranslator(source="en", target="tr")

    def bul(self, anahtar):
        """Onbellekte birebir ya da cok benzer (OCR farki) bir ceviri var mi?"""
        with self._kilit:
            if anahtar in self.onbellek:
                return self.onbellek[anahtar]
            anahtarlar = list(self.onbellek)
        yakin = difflib.get_close_matches(anahtar, anahtarlar, n=1, cutoff=0.92)
        if yakin:
            with self._kilit:
                self.onbellek[anahtar] = self.onbellek[yakin[0]]  # sonraki sefer hizli bulunsun
                return self.onbellek[anahtar]
        return None

    def iste(self, metinler):
        """Ceviriyi arka planda baslatir; ekran okumasi beklemeden devam eder."""
        yeni = {k: v for k, v in metinler.items() if k not in self._bekleyen}
        if yeni:
            self._bekleyen.update(yeni)
            self._kuyruk.put(yeni)

    def _arka_plan(self):
        while True:
            metinler = self._kuyruk.get()
            try:
                self.cevir(metinler)
            finally:
                self._bekleyen.difference_update(metinler)

    def cevir(self, metinler):
        """{anahtar: ingilizce} -> {anahtar: turkce}. Tek istekte toplu ceviri."""
        if not metinler:
            return {}
        anahtarlar, ingilizce = list(metinler), list(metinler.values())
        if self.tur == "test":
            sonuc = [f"[TR] {m}" for m in ingilizce]
        elif self.tur == "deepl":
            try:
                yanit = self._t.translate_text(ingilizce, source_lang="EN", target_lang="TR")
            except self._deepl.QuotaExceededException:
                print("!! DeepL aylik kotasi doldu.")
                return {}
            except self._deepl.DeepLException as e:
                print(f"!! DeepL hatasi: {e}")
                return {}
            sonuc = [r.text for r in yanit]
        else:
            try:
                sonuc = self._t.translate_batch(ingilizce)
            except Exception as e:  # noqa: BLE001
                print(f"!! Google hatasi: {str(e)[:100]}")
                return {}

        cikti = dict(zip(anahtarlar, sonuc))
        with self._kilit:
            self.onbellek.update(cikti)
            self._kayit_bekliyor = True
        for en, tr in zip(ingilizce, sonuc):
            print(f"EN: {en}\nTR: {tr}\n")
        return cikti

    def kaydet(self):
        with self._kilit:
            if not self._kayit_bekliyor:
                return
            veri = json.dumps(self.onbellek, ensure_ascii=False, indent=0)
            self._kayit_bekliyor = False
        ONBELLEK.write_text(veri, encoding="utf-8")


# --------------------------------------------------------------------------- #
# Yazi okuma (OCR) ve satirlari bloklara birlestirme
# --------------------------------------------------------------------------- #
def ocr_yukle():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


HARF = re.compile(r"[A-Za-z]")
CEVRILMEZ = re.compile(r"^[\d\s$€£%.,:;/+\-x()#]*$")  # sayi, para, saat vb.


def anahtar_yap(metin):
    return re.sub(r"\s+", " ", metin.lower()).strip(" .,!?-:;'\"")


def yazilari_bul(ocr, kare, en_dusuk_guven=0.6):
    """Karedeki yazi satirlarini [{x,y,w,h,metin}] olarak dondurur (piksel)."""
    sonuc, _ = ocr(kare)
    satirlar = []
    for kutu, metin, guven in sonuc or []:
        metin = metin.strip()
        if float(guven) < en_dusuk_guven or len(HARF.findall(metin)) < 2:
            continue
        if CEVRILMEZ.match(metin):
            continue
        xs = [p[0] for p in kutu]
        ys = [p[1] for p in kutu]
        satirlar.append(
            {"x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys), "metin": metin}
        )
    return satirlar


def bloklara_birlestir(satirlar):
    """Alt alta duran ve ayni hizadaki satirlari (iki satirlik altyazi gibi) birlestirir."""
    satirlar = sorted(satirlar, key=lambda s: (s["y"], s["x"]))
    bloklar = []
    for s in satirlar:
        for b in bloklar:
            son = b["son"]
            bosluk = s["y"] - (son["y"] + son["h"])
            ust_uste = min(son["x"] + son["w"], s["x"] + s["w"]) - max(son["x"], s["x"])
            benzer_boy = 0.7 < s["h"] / max(son["h"], 1) < 1.4
            # Paragraf satirlari sik durur (bosluk < ~yarim satir); menu ogeleri daha seyrek
            if -0.3 * s["h"] < bosluk < 0.45 * s["h"] and ust_uste > 0.3 * min(s["w"], son["w"]) and benzer_boy:
                b["satirlar"].append(s)
                b["son"] = s
                break
        else:
            bloklar.append({"satirlar": [s], "son": s})

    sonuc = []
    for b in bloklar:
        ss = b["satirlar"]
        x1 = min(s["x"] for s in ss)
        y1 = min(s["y"] for s in ss)
        x2 = max(s["x"] + s["w"] for s in ss)
        y2 = max(s["y"] + s["h"] for s in ss)
        metin = " ".join(s["metin"] for s in ss)
        sonuc.append({
            "x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1,
            "satir_boyu": sum(s["h"] for s in ss) / len(ss),
            "metin": metin, "anahtar": anahtar_yap(metin),
        })
    return sonuc


# --------------------------------------------------------------------------- #
# Goruntu kaynaklari
# --------------------------------------------------------------------------- #
class EkranKaynagi:
    def __init__(self, no):
        import mss

        self._mss = mss.MSS()
        self._ekran = self._mss.monitors[no]
        self.ad = f"Ekran {no} ({self._ekran['width']}x{self._ekran['height']})"

    def kare(self):
        return np.asarray(self._mss.grab(self._ekran))[:, :, :3]


class KameraKaynagi:
    def __init__(self, no):
        import cv2

        self._k = cv2.VideoCapture(no, cv2.CAP_DSHOW)
        self._k.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        self._k.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        if not self._k.isOpened():
            sys.exit(f"!! Kamera {no} acilamadi. OBS'te 'Sanal Kamerayi Baslat'a bastiniz mi?")
        self.ad = f"Kamera {no}"
        # Kameradan surekli okuyup en yeni kareyi tutar; boylece hep guncel kare islenir
        self._son = None
        threading.Thread(target=self._oku, daemon=True).start()

    def _oku(self):
        while True:
            ok, kare = self._k.read()
            self._son = kare if ok else None

    def kare(self):
        return self._son


def kaynaklari_listele():
    import cv2
    import mss

    print("\nEKRANLAR (--kaynak ekran:N):")
    for i, m in enumerate(mss.MSS().monitors[1:], 1):
        print(f"  ekran:{i}  {m['width']}x{m['height']}")
    print("\nKAMERALAR (--kaynak kamera:N)  - OBS Sanal Kamera bunlardan biri:")
    for i in range(6):
        k = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        if k.isOpened():
            ok, kare = k.read()
            boyut = f"{kare.shape[1]}x{kare.shape[0]}" if ok else "goruntu yok"
            print(f"  kamera:{i}  {boyut}")
        k.release()
    print()


def obs_hazirla(kaynak_adi="ceviri"):
    """OBS WebSocket aciksa: Sanal Kamerayi baslatir ve ceviri sayfasini yeniler."""
    sifre = os.environ.get("OBS_WS_PASSWORD")
    if not sifre:
        return
    try:
        import obsws_python as obs

        c = obs.ReqClient(
            host="localhost", port=int(os.environ.get("OBS_WS_PORT", 4455)), password=sifre, timeout=3
        )
        if not c.get_virtual_cam_status().output_active:
            c.start_virtual_cam()
            time.sleep(2)
            print("OBS            : Sanal Kamera baslatildi")
        c.press_input_properties_button(kaynak_adi, "refreshnocache")
        print(f"OBS            : '{kaynak_adi}' kaynagi yenilendi")
    except Exception as e:  # noqa: BLE001
        print(f"OBS            : baglanilamadi ({type(e).__name__}). OBS acik mi, WebSocket etkin mi?")


def kaynak_ac(tanim):
    tur, _, no = tanim.partition(":")
    no = int(no or 1)
    return KameraKaynagi(no) if tur == "kamera" else EkranKaynagi(no)


# --------------------------------------------------------------------------- #
# OBS ekrani (yerel web sunucusu + Server-Sent Events)
# --------------------------------------------------------------------------- #
class Yayinci:
    def __init__(self):
        self._kilit = threading.Lock()
        self._dinleyiciler = []
        self._son = {"ogeler": []}

    def ekle(self):
        q = queue.Queue()
        q.put(self._son)
        with self._kilit:
            self._dinleyiciler.append(q)
        return q

    def cikar(self, q):
        with self._kilit:
            if q in self._dinleyiciler:
                self._dinleyiciler.remove(q)

    def gonder(self, veri):
        self._son = veri
        with self._kilit:
            for q in self._dinleyiciler:
                q.put(veri)


def sunucu_baslat(yayinci, port):
    class Isleyici(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if not self.path.startswith("/events"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write((KLASOR / "overlay.html").read_bytes())  # her seferinde guncel
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")  # OBS "Yerel dosya" icin
            self.end_headers()
            q = yayinci.ekle()
            try:
                while True:
                    try:
                        mesaj = f"data: {json.dumps(q.get(timeout=15), ensure_ascii=False)}\n\n"
                    except queue.Empty:
                        mesaj = ": ping\n\n"
                    self.wfile.write(mesaj.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                yayinci.cikar(q)

    class Sunucu(ThreadingHTTPServer):
        allow_reuse_address = False  # Windows'ta ikinci kopyanin ayni portu almasini engeller

    try:
        sunucu = Sunucu(("127.0.0.1", port), Isleyici)
    except OSError:
        sys.exit(f"!! Program zaten acik gorunuyor (port {port} kullanimda). Once digerini kapatin.")
    sunucu.daemon_threads = True
    threading.Thread(target=sunucu.serve_forever, daemon=True).start()


# --------------------------------------------------------------------------- #
# Ana dongu
# --------------------------------------------------------------------------- #
def _ortusme(a, b):
    """Iki kutunun kesisim alani / kucuk kutunun alani."""
    gen = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    yuk = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    if gen <= 0 or yuk <= 0:
        return 0.0
    return gen * yuk / max(min(a["w"] * a["h"], b["w"] * b["h"]), 1)


class Takipci:
    """
    Ekrandaki her yaziya bir yasam suresi verir: basla / bitis (saniye, saat zamani).
    Yayin goruntusu GECIKME kadar geride oldugu icin, sayfa her yaziyi tam
    [basla+GECIKME, bitis+GECIKME) araliginda gosterir. Araligi bilerek genis tutuyoruz:
    - basla: yazinin GORULMEDIGI son okumanin zamani (yazi bu ikisinin arasinda belirdi)
    - bitis: yazinin ilk kayboldugu okumanin zamani (2 okuma ust uste yoksa kesinlesir)
    Boylece Ingilizce yazi izleyiciye hic gorunmez. Ceviri gelmediyse bos siyah kutu ortur.
    """

    PAY = 0.1  # sn: sanal kamera gecikmesi + emniyet payi

    def __init__(self, cevirmen):
        self.cevirmen = cevirmen
        self.ogeler = {}
        self.onceki_t = None
        self._oturum = int(time.time())
        self._sayac = 0

    def _eslestir(self, b):
        for o in self.ogeler.values():
            if o["bitis"] is None and _ortusme(o["blok"], b) > 0.4:
                benzerlik = difflib.SequenceMatcher(None, o["blok"]["anahtar"], b["anahtar"]).ratio()
                if benzerlik > 0.9:  # sadece OCR farklari; yeni cumle yeni oge olur
                    return o
        return None

    def guncelle(self, bloklar, t):
        gorulen = set()
        for b in bloklar:
            o = self._eslestir(b)
            if o is None:
                self._sayac += 1
                basla = (self.onceki_t if self.onceki_t is not None else t) - self.PAY
                o = {"id": f"{self._oturum}-{self._sayac}", "basla": basla, "bitis": None, "tr": None}
                self.ogeler[o["id"]] = o
            o.update(blok=b, kayip=0, ilk_kayip=None)
            gorulen.add(o["id"])
            tr = self.cevirmen.bul(b["anahtar"])
            if tr is not None:
                o["tr"] = tr
            elif o["tr"] is None:
                self.cevirmen.iste({b["anahtar"]: b["metin"]})

        for o in list(self.ogeler.values()):
            if o["id"] in gorulen:
                continue
            if o["bitis"] is None:
                o["kayip"] += 1
                if o["kayip"] == 1:
                    o["ilk_kayip"] = t
                elif o["kayip"] >= 2:
                    o["bitis"] = o["ilk_kayip"]
            elif t - o["bitis"] > 5:
                del self.ogeler[o["id"]]

        self.onceki_t = t
        return list(self.ogeler.values())


def ogelere_cevir(ogeler, gen, yuk):
    """Piksel kutularini 0-1 arasina cevirir; Ingilizceyi tam ortmek icin kutuyu biraz buyutur."""
    cikti = []
    for o in ogeler:
        b = o["blok"]
        pay = 0.25 * b["satir_boyu"]
        cikti.append({
            "id": o["id"],
            "x": (b["x"] - pay) / gen, "y": (b["y"] - pay) / yuk,
            "w": (b["w"] + 2 * pay) / gen, "h": (b["h"] + 2 * pay) / yuk,
            "satir": b["satir_boyu"] / yuk, "tr": o["tr"] or "", "en": b["metin"],
            "basla": int(o["basla"] * 1000),
            "bitis": int(o["bitis"] * 1000) if o["bitis"] is not None else None,
        })
    return {"ogeler": cikti}


def tek_resim(yol, ocr, cevirmen):
    import cv2

    kare = cv2.imdecode(np.fromfile(yol, dtype=np.uint8), cv2.IMREAD_COLOR)
    t = time.time()
    bloklar = bloklara_birlestir(yazilari_bul(ocr, kare))
    print(f"{len(bloklar)} yazi bloku bulundu ({time.time() - t:.2f} sn):\n")
    ceviri = cevirmen.cevir({b["anahtar"]: b["metin"] for b in bloklar if cevirmen.bul(b["anahtar"]) is None})
    for b in bloklar:
        tr = ceviri.get(b["anahtar"]) or cevirmen.bul(b["anahtar"])
        print(f"  ({b['x']:.0f},{b['y']:.0f}) {b['metin']!r} -> {tr!r}")
    cevirmen.kaydet()


def main():
    p = argparse.ArgumentParser(description="Oyun ekrani cevirmeni")
    p.add_argument("--liste", action="store_true", help="ekranlari ve kameralari listele")
    p.add_argument("--kaynak", default="ekran:1", help="ekran:N veya kamera:N")
    p.add_argument("--cevirmen", choices=["deepl", "google", "test"], default="deepl")
    p.add_argument("--resim", help="tek bir ekran goruntusunu isle ve cik")
    p.add_argument("--aralik", type=float, default=0.15, help="iki okuma arasi en az sure (sn)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--ayrinti", action="store_true", help="her okumada ne goruldugunu yazdir")
    a = p.parse_args()

    if a.liste:
        kaynaklari_listele()
        return
    env_oku()
    cevirmen = Cevirmen(a.cevirmen)
    ocr = ocr_yukle()

    if a.resim:
        tek_resim(a.resim, ocr, cevirmen)
        return

    yayinci = Yayinci()
    sunucu_baslat(yayinci, a.port)
    if a.kaynak.startswith("kamera"):
        obs_hazirla()
    kaynak = kaynak_ac(a.kaynak)
    takipci = Takipci(cevirmen)

    print(f"Goruntu kaynagi: {kaynak.ad}")
    print(f"Cevirmen       : {a.cevirmen}")
    print(f"OBS adresi     : http://localhost:{a.port}")
    print("Durdurmak icin Ctrl+C\n")

    son_kayit = time.time()
    try:
        while True:
            t = time.time()
            kare = kaynak.kare()
            if kare is None:
                time.sleep(0.5)
                continue
            yuk, gen = kare.shape[:2]
            bloklar = bloklara_birlestir(yazilari_bul(ocr, kare))
            ogeler = takipci.guncelle(bloklar, t)
            yayinci.gonder(ogelere_cevir(ogeler, gen, yuk))
            if a.ayrinti:
                print(f"[{time.time() - t:.2f} sn] okunan={[b['metin'][:30] for b in bloklar]} "
                      f"takip={[(o['tr'] or '...')[:20] for o in ogeler if o['bitis'] is None]}")

            if time.time() - son_kayit > 30:
                cevirmen.kaydet()
                son_kayit = time.time()
            time.sleep(max(0.0, a.aralik - (time.time() - t)))
    except KeyboardInterrupt:
        print("\nDurduruldu.")
    finally:
        cevirmen.kaydet()


if __name__ == "__main__":
    sys.exit(main())
