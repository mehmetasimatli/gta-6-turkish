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
SOZLUK = KLASOR / "sozluk.json"
ISIMLER = KLASOR / "isimler.txt"  # cevrilmeyecek isimler (oyun, yer, karakter adlari)
BAGLAM_ON = ("Video game screen text from Grand Theft Auto VI (crime action game set in Vice City, "
             "Leonida). Dialogue is casual street talk; translate it informally and naturally. ")
ISIM_TEMIZLIK = KLASOR / "ceviri_onbellek_isimler.json"  # onbellegi hangi isimler icin temizledik


def isimleri_oku():
    if not ISIMLER.exists():
        return []
    return [s.strip() for s in ISIMLER.read_text(encoding="utf-8-sig").splitlines()
            if s.strip() and not s.lstrip().startswith("#")]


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
        # sozluk.json: {"ingilizce": "turkce"} - DeepL'in yanlis cevirdiklerini elle duzeltmek icin
        self.sozluk = {}
        if SOZLUK.exists():
            self.sozluk = {anahtar_yap(k): v for k, v in
                           json.loads(SOZLUK.read_text(encoding="utf-8-sig")).items()}
        self._kilit = threading.Lock()
        self._isimler_ayarla(isimleri_oku())
        self._kayit_bekliyor = False
        self._onbellegi_temizle()
        self._bekleyen = set()
        self._kuyruk = queue.Queue()
        threading.Thread(target=self._arka_plan, daemon=True).start()

        if tur == "deepl":
            import deepl

            anahtar = os.environ.get("DEEPL_API_KEY")
            if not anahtar:
                sys.exit("!! DEEPL_API_KEY bulunamadi. .env dosyasina ekleyin.")
            self._deepl = deepl
            # kutuphane varsayilani 5 kez tekrar dener, beklemeleri uzar; canli yayinda gec ceviri ise yaramaz
            self._t = deepl.DeepLClient(anahtar, max_retries=1, timeout_s=5.0)
            k = self._t.get_usage().character
            print(f"DeepL kotasi   : {k.count:,} / {k.limit:,} karakter kullanildi")
        elif tur == "google":
            from deep_translator import GoogleTranslator

            self._t = GoogleTranslator(source="en", target="tr")

    # ----- cevrilmeyecek isimler ------------------------------------------------
    def _isimler_ayarla(self, isimler):
        """Isimler buyuk/kucuk harfe duyarli aranir: "A Way Out" korunur ama cumle icindeki
        "we need to find a way out" normal cevrilir."""
        self.isimler = sorted(set(isimler), key=len, reverse=True)
        # OCR bosluklari yutabilir ("AWayOut", "Taleof TwoSons"): kelime aralari esnek
        self._isim_sade = {_sade(i): i for i in self.isimler}
        self._isim_anahtarlari = set(self._isim_sade)

        def desen(i):
            govde = r"\s*".join(re.escape(k) for k in i.split())
            return govde if " " in i else govde + r"(?!\w)"  # tek kelime: "Jasons" eslesmesin
        self._isim_desen = (re.compile(r"(?<!\w)(" + "|".join(desen(i) for i in self.isimler) + ")")
                            if self.isimler else None)

    def _onbellegi_temizle(self, yeni=None):
        """Isim listesine yeni eklenen bir isim eski cevirilerde cevrilmisse o ceviriler silinir,
        yazi tekrar gorulunce isim korunarak yeniden cevrilir. Her isim icin BIR KEZ yapilir
        (yoksa "find a way out" gibi normal cumleler her acilista bosuna yeniden cevrilirdi)."""
        try:
            yapilan = set(json.loads(ISIM_TEMIZLIK.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            yapilan = set()
        yeni = (self._isim_anahtarlari if yeni is None else {_sade(yeni)}) - yapilan
        if not yeni:
            return
        with self._kilit:
            silinecek = [k for k, v in self.onbellek.items()
                         if any(i in _sade(k) and i not in _sade(v) for i in yeni)]
            for k in silinecek:
                del self.onbellek[k]
            if silinecek:
                self._kayit_bekliyor = True
        if silinecek:
            print(f"Onbellek       : isim iceren {len(silinecek)} eski ceviri yenilenecek")
        ISIM_TEMIZLIK.write_text(json.dumps(sorted(yapilan | yeni), ensure_ascii=False), encoding="utf-8")

    def _isaretle(self, metin):
        """DeepL'e gidecek metinde isimleri <x>..</x> icine alir (DeepL bunlara dokunmaz)."""
        import html

        metin = html.escape(metin, quote=False)
        if self._isim_desen:
            metin = self._isim_desen.sub(r"<x>\1</x>", metin)
        return metin

    @staticmethod
    def _isaret_kaldir(metin):
        import html

        return html.unescape(re.sub(r"</?x>", "", metin))

    def isim_mi(self, metin):
        """Yazinin tamami listedeki bir isim mi? (harfe duyarli: logodaki "CONNECT" evet,
        menudeki "Connect" hayir). Isimse DeepL'e gonderilmez, oldugu gibi kalir."""
        return bool(self._isim_desen and self._isim_desen.fullmatch(metin.strip(" .,!?:;'\"")))

    # ----------------------------------------------------------------------------
    def bul(self, anahtar):
        """Once sozluk (elle duzeltmeler), sonra onbellek (birebir ya da OCR farki kadar benzer)."""
        if anahtar in self.sozluk:
            return self.sozluk[anahtar]
        with self._kilit:
            if anahtar in self.onbellek:
                return self.onbellek[anahtar]
            anahtarlar = list(self.onbellek)
        yakin = difflib.get_close_matches(anahtar, anahtarlar, n=1, cutoff=0.92)
        # uzun paragraflarda basa eklenmis bir baslik da %92 benzer cikar; uzunluk farki
        # sadece OCR hatasi kadar (birkac harf) olmali
        if yakin and abs(len(yakin[0]) - len(anahtar)) > max(4, 0.03 * len(anahtar)):
            yakin = []
        if yakin:
            with self._kilit:
                self.onbellek[anahtar] = self.onbellek[yakin[0]]  # sonraki sefer hizli bulunsun
                return self.onbellek[anahtar]
        return None

    def iste(self, metinler, baglam=None):
        """Ceviriyi arka planda baslatir; ekran okumasi beklemeden devam eder."""
        yeni = {k: v for k, v in metinler.items() if k not in self._bekleyen}
        if yeni:
            self._bekleyen.update(yeni)
            self._kuyruk.put((yeni, baglam))

    ISTEK_SURESI = 10  # sn: DeepL bu surede cevap vermezse istek birakilir, sonraki gorulmede tekrar denenir

    def _arka_plan(self):
        # Ilk canli yayinda bir DeepL istegi cevapsiz kalip ceviriyi tumden durdurdu (OCR calismaya
        # devam etti, ekranda hep Ingilizce). Istek ayri is parcaciginda yapilir; takilirsa beklenmez.
        while True:
            metinler, baglam = self._kuyruk.get()

            def is_(metinler=metinler, baglam=baglam):
                try:
                    self.cevir(metinler, baglam)
                except Exception as e:  # noqa: BLE001 - tek bir hata ceviriyi tumden durdurmasin
                    print(f"!! ceviri hatasi: {e!r}"[:200])

            # daemon: takilan istek programin kapanmasini da engellemesin
            calisan = threading.Thread(target=is_, daemon=True)
            calisan.start()
            calisan.join(self.ISTEK_SURESI)
            if calisan.is_alive():
                print(f"!! ceviri {self.ISTEK_SURESI} sn'de gelmedi, birakildi (tekrar denenecek)")
            self._bekleyen.difference_update(metinler)

    def cevir(self, metinler, baglam=None):
        """{anahtar: ingilizce} -> {anahtar: turkce}. Tek istekte toplu ceviri.
        baglam: ekrandaki diger yazilar; DeepL kisa basliklari buna gore cevirir
        ("SENTENCE" -> cumle degil ceza). Baglam kotadan dusmez."""
        if not metinler:
            return {}
        anahtarlar, ingilizce = list(metinler), list(metinler.values())
        if self.tur == "test":
            sonuc = [f"[TR] {m}" for m in ingilizce]
        elif self.tur == "deepl":
            try:
                # baglam: oyunun turu + ekrandaki diger yazilar. Diyaloglar sokak agzi; kisa ve
                # samimi ceviri ister ("dostum", "abi"), resmi "siz" degil
                ek = {"context": BAGLAM_ON + baglam} if baglam else {}
                yanit = self._t.translate_text([self._isaretle(m) for m in ingilizce],
                                               source_lang="EN", target_lang="TR",
                                               tag_handling="xml", ignore_tags=["x"],
                                               formality="prefer_less", **ek)
            except self._deepl.QuotaExceededException:
                print("!! DeepL aylik kotasi doldu.")
                return {}
            except self._deepl.DeepLException as e:
                print(f"!! DeepL hatasi: {e}")
                return {}
            sonuc = [self._isaret_kaldir(r.text) for r in yanit]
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
def ocr_yukle(**ayar):
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(**ayar)


HARF = re.compile(r"[A-Za-z]")
CEVRILMEZ = re.compile(r"^[\d\s$€£%.,:;/+\-x()#]*$")  # sayi, para, saat vb.


def anahtar_yap(metin):
    return re.sub(r"\s+", " ", metin.lower()).strip(" .,!?-:;'\"")


def _sade(metin):
    """Isim karsilastirmasi icin: kucuk harf, bosluk ve noktalama yok ("A Way Out" == "awayout")."""
    return re.sub(r"[\W_]+", "", metin.lower())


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
        s = {"x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys), "metin": metin}
        s["renk"], s["zemin"] = renkleri_olc(kare, s)
        satirlar.append(s)
    return satirlar


def renkleri_olc(kare, s):
    """Satirin yazi rengini ve arkasindaki zemin rengini (BGR) olcer.
    Zemin: kutunun hemen disindaki ince seridin ortanca rengi.
    Yazi : kutunun icinde zeminden en cok ayrisan piksellerin ortanca rengi."""
    yuk, gen = kare.shape[:2]
    x1, y1 = max(int(s["x"]), 0), max(int(s["y"]), 0)
    x2, y2 = min(int(s["x"] + s["w"]), gen), min(int(s["y"] + s["h"]), yuk)
    if x2 - x1 < 2 or y2 - y1 < 2:
        return (255, 255, 255), (0, 0, 0)
    p = max(3, int(0.25 * (y2 - y1)))
    dx1, dy1, dx2, dy2 = max(x1 - p, 0), max(y1 - p, 0), min(x2 + p, gen), min(y2 + p, yuk)
    dis = kare[dy1:dy2, dx1:dx2].astype(np.int16)
    maske = np.ones(dis.shape[:2], bool)
    maske[y1 - dy1:y2 - dy1, x1 - dx1:x2 - dx1] = False
    serit = dis[maske] if maske.any() else dis.reshape(-1, 3)
    zemin = np.median(serit, axis=0)
    ic = kare[y1:y2, x1:x2].reshape(-1, 3).astype(np.int16)
    uzak = np.abs(ic - zemin).sum(axis=1)
    esik = np.percentile(uzak, 85)
    yazi = np.median(ic[uzak >= esik], axis=0)
    return tuple(int(v) for v in yazi), tuple(int(v) for v in zemin)


def _renk_farki(a, b):
    return sum(abs(x - y) for x, y in zip(a, b))


def _hex(bgr):
    b, g, r = bgr
    return f"#{r:02x}{g:02x}{b:02x}"


def _buyuk_harf(metin):
    harfler = [c for c in metin if c.isalpha()]
    return len(harfler) >= 2 and sum(c.isupper() for c in harfler) >= 0.8 * len(harfler)


def harf_uydur(en, tr):
    """Ingilizce yazi BUYUK harfliyse Turkcesi de oyle olsun ("VIEW ON MAP" -> "HARİTADA GÖR").
    Turkce kurali: i -> İ (Python'un upper()'i "i"yi "I" yapar)."""
    if not tr:
        return tr
    # cevrilmemis bir isim onbellekte baska harf/bosluk duzeniyle duruyorsa ("KEYLENTO" ~
    # "Keyl ento"): oyundaki yazi oldugu gibi kalsin (TR == EN -> kutu cizilmez)
    if _sade(tr) == _sade(en):
        return en
    if _buyuk_harf(en) and not _buyuk_harf(tr):
        return tr.replace("i", "İ").upper()
    # tersi: onbellekteki ceviri BUYUK harfli bir tabeladan geldiyse normal yaziya cevir
    if _buyuk_harf(tr) and not _buyuk_harf(en) and any(c.islower() for c in en):
        kucuk = tr.replace("I", "ı").replace("İ", "i").lower()
        return kucuk[:1].replace("i", "İ").upper() + kucuk[1:]
    return tr


def _harf_genisligi(s):
    return s["w"] / max(len(s["metin"].replace(" ", "")) + 0.5 * s["metin"].count(" "), 1)


def yan_yana_birlestir(satirlar):
    """Ayni satirda yan yana duran parcalari tek satir yapar. Oyunlar cumlenin icine renkli
    kelime ve tus simgesi koyar ("CROUCH (O) to become less visible and HIDE in"); OCR bunu
    parca parca okur, parcalar ayri cevrilince anlamsiz olur. Menu sekmeleri (Map / Quests)
    de yan yana durur ama tek kelimedir; cumle parcasi ya uzundur ya kucuk harfle baslar."""
    satirlar = sorted(satirlar, key=lambda s: s["x"])
    sonuc = []
    for s in satirlar:
        for t in sonuc:
            h = min(s["h"], t["h"])
            ayni_hiza = abs((s["y"] + s["h"] / 2) - (t["y"] + t["h"] / 2)) < 0.35 * h
            bosluk = s["x"] - (t["x"] + t["w"])
            cumle = (len(t["metin"].split()) >= 4 or len(s["metin"].split()) >= 4
                     or s["metin"][:1].islower())
            if ayni_hiza and -0.5 * h < bosluk < 2.2 * h and cumle and 0.7 < s["h"] / max(t["h"], 1) < 1.43:
                parcalar = t.setdefault("_parcalar", [dict(t)]) + [s]
                x1, y1 = min(p["x"] for p in parcalar), min(p["y"] for p in parcalar)
                x2 = max(p["x"] + p["w"] for p in parcalar)
                y2 = max(p["y"] + p["h"] for p in parcalar)
                en_uzun = max(parcalar, key=lambda p: len(p["metin"]))  # rengi asil metinden al
                t.update(x=x1, y=y1, w=x2 - x1, h=y2 - y1, metin=" ".join(p["metin"] for p in parcalar),
                         renk=en_uzun["renk"], zemin=en_uzun["zemin"], _parcalar=parcalar)
                break
        else:
            sonuc.append(dict(s))
    for s in sonuc:
        s.pop("_parcalar", None)
    return sonuc


def bloklara_birlestir(satirlar):
    """Alt alta duran ve ayni hizadaki satirlari (iki satirlik altyazi gibi) birlestirir."""
    satirlar = sorted(yan_yana_birlestir(satirlar), key=lambda s: (s["y"], s["x"]))
    bloklar = []
    for s in satirlar:
        for b in bloklar:
            son = b["son"]
            bosluk = s["y"] - (son["y"] + son["h"])
            ust_uste = min(son["x"] + son["w"], s["x"] + s["w"]) - max(son["x"], s["x"])
            # Ayni paragrafin satirlari ayni yazi boyutundadir. Kutu yuksekligi "g,y,p" gibi
            # harflerle biraz oynar; harf basina genislik ise yazi boyunu daha iyi gosterir.
            # Buyuk baslik + kucuk alt baslik ("Continue - A Way Out" / "Select Character") ayri kalir.
            benzer_boy = (0.77 < s["h"] / max(son["h"], 1) < 1.3
                          and 0.7 < _harf_genisligi(s) / _harf_genisligi(son) < 1.43)
            # farkli renkteki satirlar (sari baslik + beyaz metin, secili menu ogesi) ayri kalir
            ayni_renk = _renk_farki(s["renk"], son["renk"]) < 80
            # Paragraf satirlari sik durur (bosluk < ~yarim satir); menu ogeleri daha seyrek
            # Menu ogeleri (Play Local / Play Online / Options) de sik dizilir ama her biri
            # kisa ve tek basinadir; iki kisa satir paragraf degil, ayri ogedir.
            # Alt satir kucuk harfle basliyorsa ("What are you / doing here?") cumlenin devamidir.
            menu = (len(son["metin"].split()) <= 3 and len(s["metin"].split()) <= 3
                    and not s["metin"][:1].islower())
            # Konusan kisinin adi ("ALEXIOS") altyazinin ustunde BUYUK harfle durur: ayri kalir
            konusan = _buyuk_harf(son["metin"]) and not _buyuk_harf(s["metin"])
            # Kucuk harfle baslayan kisa son satir ("reward!", "keep.") cumlenin devamidir; tek
            # kelimede kutu yuksekligi/harf genisligi cok oynar, boy kontrolunu gevset.
            # Kisa satirin rengi de guvenilir olculemiyor (arka plan karisiyor); ortalari ya da sol
            # kenarlari hizaliysa rengi de sayma.
            hizali = min(abs(s["x"] - son["x"]),
                         abs(s["x"] + s["w"] / 2 - son["x"] - son["w"] / 2)) < 0.5 * son["h"]
            devam = (s["metin"][:1].islower() and not _buyuk_harf(son["metin"]) and hizali
                     and 0.6 < s["h"] / max(son["h"], 1) < 1.5)
            if (-0.3 * s["h"] < bosluk < 0.45 * s["h"] and ust_uste > 0.3 * min(s["w"], son["w"])
                    and (benzer_boy or devam) and (ayni_renk or devam) and (devam or not menu)
                    and not konusan):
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
            "satir_sayisi": len(ss),
            "renk": ss[0]["renk"],
            "zemin": tuple(int(np.median([s["zemin"][i] for s in ss])) for i in range(3)),
            "metin": metin, "anahtar": anahtar_yap(metin),
        })
    return sonuc


def altyazi_satirlarini_birlestir(bloklar):
    """Sadece-altyazi modunda: ekranin ortasinda alt alta duran bloklar ayni altyazidir.
    bloklara_birlestir renk/boy olcumune bakar; oyun arka plani degistikce renk olcumu oynar ve
    iki satirlik altyazi bir okumada tek, bir okumada iki parca cikar -> Turkce yarim cumle ile
    tam cumle arasinda gidip gelir. Burada renge bakmadan, sadece araliga bakarak birlestirilir."""
    bloklar = sorted(bloklar, key=lambda b: b["y"])
    sonuc = []
    for b in bloklar:
        if sonuc:
            u = sonuc[-1]
            satir = max(u["satir_boyu"], b["satir_boyu"])
            bosluk = b["y"] - (u["y"] + u["h"])
            if -0.3 * satir < bosluk < 0.6 * satir:
                x1, y1 = min(u["x"], b["x"]), u["y"]
                x2, y2 = max(u["x"] + u["w"], b["x"] + b["w"]), max(u["y"] + u["h"], b["y"] + b["h"])
                n = u["satir_sayisi"] + b["satir_sayisi"]
                metin = u["metin"] + " " + b["metin"]
                u.update(x=x1, y=y1, w=x2 - x1, h=y2 - y1, satir_sayisi=n,
                         satir_boyu=(u["satir_boyu"] * u["satir_sayisi"]
                                     + b["satir_boyu"] * b["satir_sayisi"]) / n,
                         metin=metin, anahtar=anahtar_yap(metin))
                continue
        sonuc.append(dict(b))
    return sonuc


# --------------------------------------------------------------------------- #
# Goruntu kaynaklari
# --------------------------------------------------------------------------- #
_KARE_KILIDI = threading.Lock()


class EkranKaynagi:
    def __init__(self, no):
        import mss

        self._mss = mss.MSS()
        self._ekran = self._mss.monitors[no]
        self.ad = f"Ekran {no} ({self._ekran['width']}x{self._ekran['height']})"

    def kare(self):
        with _KARE_KILIDI:   # mss ayni anda iki is parcacigindan kullanilamaz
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


def _kutu(tr):
    """OBS sahne ogesinin ekrandaki kutusu (piksel): x, y, w, h."""
    if tr["boundsType"] != "OBS_BOUNDS_NONE":
        w, h = tr["boundsWidth"], tr["boundsHeight"]
    else:
        w, h = tr["width"], tr["height"]
    hz = tr["alignment"]   # 1 sol, 2 sag, 4 ust, 8 alt, 0 orta
    x = tr["positionX"] - (0 if hz & 1 else w if hz & 2 else w / 2)
    y = tr["positionY"] - (0 if hz & 4 else h if hz & 8 else h / 2)
    return x, y, w, h


def engel_izle(yayinci, sahne="Oyun Gecikmeli", ogeler=("Kamera",)):
    """Kamera oyunun ustunde durur ama ceviri katmani en ustte: kameranin arkasinda kalan
    oyun yazisinin Turkce kutusu kameranin ustune cizilmesin. Kameranin yeri/acik-kapali
    durumu her 2 sn OBS'ten okunur (tasinirsa ya da F10 ile kapatilirsa uyar)."""
    sifre = os.environ.get("OBS_WS_PASSWORD")
    if not sifre:
        return

    def dongu():
        import obsws_python as obs

        c = None
        while True:
            try:
                if c is None:
                    c = obs.ReqClient(host="localhost", port=int(os.environ.get("OBS_WS_PORT", 4455)),
                                      password=sifre, timeout=3)
                v = c.get_video_settings()
                gen, yuk = v.base_width, v.base_height
                yeni = []
                for ad in ogeler:
                    try:
                        i = c.get_scene_item_id(sahne, ad).scene_item_id
                    except Exception:  # noqa: BLE001  (oge yok)
                        continue
                    if not c.get_scene_item_enabled(sahne, i).scene_item_enabled:
                        continue
                    x, y, w, h = _kutu(c.get_scene_item_transform(sahne, i).scene_item_transform)
                    yeni.append([round(x / gen, 4), round(y / yuk, 4), round(w / gen, 4), round(h / yuk, 4)])
                if yeni != Yayinci.engeller:
                    Yayinci.engeller = yeni
                    yayinci.gonder({"ogeler": yayinci._son.get("ogeler", [])})
            except Exception:  # noqa: BLE001  (OBS kapandi vs.: sonra tekrar dene)
                c = None
            time.sleep(2)

    threading.Thread(target=dongu, daemon=True).start()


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

    engeller = []   # yayinda yazinin ustunu kapatan seyler (kamera): 0-1 arasi [x, y, w, h]

    def gonder(self, veri):
        veri = {**veri, "engeller": self.engeller}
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
        self._onceki = {}    # bolge -> o bolgenin bir onceki okuma zamani
        self.kilit = threading.Lock()
        self._oturum = int(time.time())
        self._sayac = 0
        # son gorulen yazilar: bir sonraki cumlenin cevirisine baglam olur (konusmanin akisi,
        # "o/onu" kimi kastediyor, ayni hitap). DeepL'de baglam kotadan dusmez.
        self._gecmis = []

    def _eslestir(self, b, kullanilan, bolge="tam"):
        """Ayni yaziyi bir onceki okumada bul. Once ayni yerde arar; bulamazsa kayan yazi
        (jenerik, kayan liste) olabilir diye ayni hizada, yukari/asagi kaymis halini arar."""
        aday, aday_mesafe = None, None
        for o in self.ogeler.values():
            if o["bitis"] is not None or o["id"] in kullanilan or o["bolge"] != bolge:
                continue
            benzerlik = difflib.SequenceMatcher(None, o["blok"]["anahtar"], b["anahtar"]).ratio()
            if benzerlik <= 0.9:  # sadece OCR farklari; yeni cumle yeni oge olur
                continue
            ob = o["blok"]
            if _ortusme(ob, b) > 0.4:
                return o
            yatay = min(ob["x"] + ob["w"], b["x"] + b["w"]) - max(ob["x"], b["x"])
            mesafe = abs((b["y"] + b["h"] / 2) - (ob["y"] + ob["h"] / 2))
            if yatay > 0.5 * min(ob["w"], b["w"]) and mesafe < max(8 * b["h"], 150):
                if aday is None or mesafe < aday_mesafe:
                    aday, aday_mesafe = o, mesafe
        return aday

    def guncelle(self, bloklar, t, bolge="tam", serit_y=None):
        """bolge="tam": tum ekran okumasi, "serit": sadece alttaki altyazi seridi (daha sik okunur).
        serit_y: seridin ust kenari (piksel). Her yazinin tek bir sahibi olur: serit icindeki
        yazilar seridin, digerleri (ve seride kayarak giren jenerik gibi yazilar) tam okumanin.
        Boylece iki okuma ayni yaziyi iki kez gostermez; her biri sadece kendi yazilarinin
        kayboldugunu soyleyebilir."""
        aktif_tam = [o for o in self.ogeler.values() if o["bolge"] == "tam" and o["bitis"] is None]
        if serit_y is not None:
            if bolge == "tam":
                # serit icinde kalan yazi seridin isi; yalniz zaten takip ettigimiz (kayan) yazi kalir
                bloklar = [b for b in bloklar
                           if b["y"] < serit_y or self._eslestir(b, set(), "tam") is not None]
            else:
                # seridin ust kenarina degen (yarim okunmus) ya da tam okumanin bir yazisiyla
                # cakisan satirlar seridin degil
                bloklar = [b for b in bloklar if b["y"] > serit_y + 2
                           and not any(_kesisir(o["blok"], b) for o in aktif_tam)]
        gorulen = set()
        simdiki = [b["metin"] for b in bloklar]
        onceki = [m for m in self._gecmis if m not in simdiki]
        baglam = (" | ".join(simdiki)
                  + (" || Previous lines: " + " | ".join(onceki) if onceki else ""))[:2000]
        for m in simdiki:
            if m not in self._gecmis:
                self._gecmis.append(m)
        del self._gecmis[:-6]
        onceki_t = self._onceki.get(bolge)
        for b in bloklar:
            o = self._eslestir(b, gorulen, bolge)
            if o is None:
                self._sayac += 1
                basla = (onceki_t if onceki_t is not None else t) - self.PAY
                o = {"id": f"{self._oturum}-{self._sayac}", "basla": basla, "bitis": None,
                     "tr": None, "bolge": bolge, "sabit": 0}
                self.ogeler[o["id"]] = o
                if bolge == "tam" and serit_y is not None and b["y"] + b["h"] > serit_y:
                    # serit sinirina tasan yeni yazi: seridin ayni yerdeki yarim okumasi biter
                    for k in self.ogeler.values():
                        if k["bolge"] == "serit" and k["bitis"] is None and _kesisir(k["blok"], b):
                            k["bitis"] = t
            # Dunyadaki yazilar (tisort, tabela, araba plakasi) kamera dondukce ekranda yana kayar;
            # oyun arayuzu ve altyazi yerinde durur. Yazi ayni hizada (sol, orta ya da sag kenari
            # ~12 px icinde) tekrar gorulurse "sabit" sayilir. Yukari-asagi kayan jenerik de sabit
            # sayilir (x degismez). Ekrana sadece en az 2 kez sabit gorulen yazilar konur.
            onceki = o.get("blok")
            if onceki is None or min(abs(onceki["x"] - b["x"]),
                                     abs(onceki["x"] + onceki["w"] - b["x"] - b["w"]),
                                     abs(onceki["x"] + onceki["w"] / 2 - b["x"] - b["w"] / 2)) < 12:
                o["sabit"] += 1
            o.update(blok=b, kayip=0, ilk_kayip=None)
            # konum gecmisi: sayfa kayan yazilarin aradaki konumunu buradan hesaplar
            o.setdefault("iz", []).append((t, b["x"], b["y"]))
            del o["iz"][:-12]
            gorulen.add(o["id"])
            tr = b["metin"] if self.cevirmen.isim_mi(b["metin"]) else self.cevirmen.bul(b["anahtar"])
            # OCR ayni yaziyi her okumada biraz farkli okur ("I know" / "I knowI'm"); her okumanin
            # cevirisi de biraz farkli olur -> ekrandaki Turkce titrer. Ceviri bir kez konduysa
            # Ingilizce gercekten degismedikce (%90+ benzer) eskisi kalir.
            eski = o.get("tr_anahtar")
            ayni_yazi = bool(o["tr"]) and eski is not None and (
                eski == b["anahtar"]
                or difflib.SequenceMatcher(None, _sade(eski), _sade(b["anahtar"])).ratio() >= 0.9)
            if ayni_yazi:
                pass
            elif tr is not None:
                o["tr"] = harf_uydur(b["metin"], tr)
                o["tr_anahtar"] = b["anahtar"]
            elif o["tr"] is None:
                self.cevirmen.iste({b["anahtar"]: b["metin"]}, baglam)

        for o in list(self.ogeler.values()):
            if o["id"] in gorulen:
                continue
            if o["bitis"] is None:
                if o["bolge"] != bolge:
                    continue          # baska okumanin yazisi; onun kayboldugunu o soyler
                o["kayip"] += 1
                if o["kayip"] == 1:
                    o["ilk_kayip"] = t
                elif o["kayip"] >= 2:
                    o["bitis"] = o["ilk_kayip"]
            elif t - o["bitis"] > 5:
                del self.ogeler[o["id"]]

        self._onceki[bolge] = t
        return list(self.ogeler.values())


def _kesisir(a, b):
    return (min(a["x"] + a["w"], b["x"] + b["w"]) > max(a["x"], b["x"])
            and min(a["y"] + a["h"], b["y"] + b["h"]) > max(a["y"], b["y"]))


def ogelere_cevir(ogeler, gen, yuk):
    """Piksel kutularini 0-1 arasina cevirir; Ingilizceyi tam ortmek icin kutuyu biraz buyutur."""
    cikti = []
    # bir kez gorulup kaybolan ya da surekli yana kayan yazi (dunyadaki tabela, OCR copu) gonderilmez.
    # Yayin gecikmeli oldugu icin bu bekleme Ingilizceyi gostermez: kutu yine yazinin
    # ilk goruldugu andan itibaren cizilir.
    # Istisna: seritte ekranin tam ortasina hizali yazi altyazidir (dunyadaki yazi tam ortada
    # nadiren durur); onu ilk okumada gondermek ~0.3 sn kazandirir.
    def _altyazi_mi(o):
        b = o["blok"]
        return o.get("bolge") == "serit" and abs(b["x"] + b["w"] / 2 - gen / 2) < 0.02 * gen
    ogeler = [o for o in ogeler if o.get("sabit", 2) >= 2 or (o.get("sabit", 0) >= 1 and _altyazi_mi(o))]
    aktif = [o["blok"] for o in ogeler if o["bitis"] is None]
    for o in ogeler:
        b = o["blok"]
        pay = 0.25 * b["satir_boyu"]
        # Hemen ustte/altta baska yazi varsa (altyazinin ustundeki "MARKOS") pay aradaki
        # boslugun yarisini gecmesin; yoksa kutu komsu yaziyi yarim kapatir
        ust = alt = pay
        for k in aktif:
            if k is b or min(k["x"] + k["w"], b["x"] + b["w"]) <= max(k["x"], b["x"]):
                continue
            if k["y"] + k["h"] <= b["y"] + 2:
                ust = min(ust, max(1.0, (b["y"] - (k["y"] + k["h"])) / 2))
            elif k["y"] >= b["y"] + b["h"] - 2:
                alt = min(alt, max(1.0, (k["y"] - (b["y"] + b["h"])) / 2))
        cikti.append({
            "id": o["id"],
            "x": (b["x"] - pay) / gen, "y": (b["y"] - ust) / yuk,
            "w": (b["w"] + 2 * pay) / gen, "h": (b["h"] + ust + alt) / yuk,
            "kenar": [ust < pay, alt < pay],
            "satir": b["satir_boyu"] / yuk, "satir_sayisi": b["satir_sayisi"],
            "renk": _hex(b["renk"]), "zemin": _hex(b["zemin"]),
            "tr": o["tr"] or "", "en": b["metin"],
            "iz": [[int(t * 1000), (x - pay) / gen, (y - ust) / yuk] for t, x, y in o.get("iz", [])],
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
    baglam = " | ".join(b["metin"] for b in bloklar)[:2000]
    ceviri = cevirmen.cevir({b["anahtar"]: b["metin"] for b in bloklar
                             if not cevirmen.isim_mi(b["metin"]) and cevirmen.bul(b["anahtar"]) is None}, baglam)
    for b in bloklar:
        tr = b["metin"] if cevirmen.isim_mi(b["metin"]) else ceviri.get(b["anahtar"]) or cevirmen.bul(b["anahtar"])
        tr = harf_uydur(b["metin"], tr)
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
    p.add_argument("--serit", type=float, default=0.72,
                   help="altyazi seridinin ust kenari (ekran yuksekliginin orani). Bu seritteki "
                        "yazilar ayri ve daha sik okunur (konusmalar daha cabuk yakalanir). 0 = kapali")
    p.add_argument("--hepsi", action="store_true",
                   help="tum ekrani cevir (menu, telefon, gorev yazilari...). Varsayilan: sadece altyazilar "
                        "(alt seritte ekranin ortasina hizali yazilar)")
    a = p.parse_args()
    if not a.hepsi and not a.resim:
        a.serit = a.serit or 0.72

    if a.liste:
        kaynaklari_listele()
        return
    env_oku()
    cevirmen = Cevirmen(a.cevirmen)
    # 8 cekirdek / 16 is parcacigi icin olculdu: serit 4 + tam ekran 8 is parcacigi en hizlisi
    # (serit ~0,22 sn, tam ~0,44 sn; ikisi de tum cekirdekleri isteyince birbirini yavaslatiyor)
    if a.resim:
        ocr = ocr_yukle()
    elif a.hepsi:
        ocr = ocr_yukle(intra_op_num_threads=8) if a.serit else ocr_yukle()
    else:
        ocr = None  # sadece altyazi: tam ekran okunmaz

    if a.resim:
        tek_resim(a.resim, ocr, cevirmen)
        return

    yayinci = Yayinci()
    sunucu_baslat(yayinci, a.port)
    if a.kaynak.startswith("kamera"):
        obs_hazirla()
        engel_izle(yayinci)
    kaynak = kaynak_ac(a.kaynak)
    takipci = Takipci(cevirmen)

    print(f"Goruntu kaynagi: {kaynak.ad}")
    print(f"Cevirmen       : {a.cevirmen}")
    print(f"OBS adresi     : http://localhost:{a.port}")
    print("Durdurmak icin Ctrl+C\n")

    def isle(kare, t, bolge, serit_y, y0, ocr_):
        yuk, gen = kare.shape[:2]
        parca = np.ascontiguousarray(kare[y0:]) if y0 else kare
        bloklar = bloklara_birlestir(yazilari_bul(ocr_, parca))
        for b in bloklar:
            b["y"] += y0
        if not a.hepsi:
            # altyazilar ekranin ortasina hizalidir; kosedeki tus ipuclari, harita, sag alttaki
            # gorev adi gibi yazilar Ingilizce kalir
            bloklar = [b for b in bloklar if abs(b["x"] + b["w"] / 2 - gen / 2) < 0.04 * gen]
            # plaka / kod gibi bosluksuz ve rakamli yazilar altyazi degildir (orn. "J264B7")
            bloklar = [b for b in bloklar
                       if " " in b["metin"].strip() or not any(c.isdigit() for c in b["metin"])]
            bloklar = altyazi_satirlarini_birlestir(bloklar)
        with takipci.kilit:
            ogeler = takipci.guncelle(bloklar, t, bolge, serit_y)
            yayinci.gonder(ogelere_cevir(ogeler, gen, yuk))
        if a.ayrinti:
            print(f"[{bolge} {time.time() - t:.2f} sn] okunan={[b['metin'][:30] for b in bloklar]}")

    def serit_dongusu():
        # serit kucuk: OCR'in onu buyutmesine gerek yok (buyutunce tam ekrandan yavas oluyordu)
        # tam ekran okunmuyorsa butun cekirdekler seridin
        ocr_s = ocr_yukle(det_limit_side_len=1920, det_limit_type="max",
                          intra_op_num_threads=4 if a.hepsi else 8)
        while True:
            t = time.time()
            kare = kaynak.kare()
            if kare is None:
                time.sleep(0.5)
                continue
            y0 = int(kare.shape[0] * a.serit)
            try:
                isle(kare, t, "serit", y0, y0, ocr_s)
            except Exception as e:  # noqa: BLE001 - serit hatasi tum programi durdurmasin
                print(f"!! serit okuma hatasi: {e}")
                time.sleep(1)
            time.sleep(max(0.0, 0.05 - (time.time() - t)))

    if a.serit:
        threading.Thread(target=serit_dongusu, daemon=True).start()
        print(f"Altyazi seridi : ekranin alt %{round((1 - a.serit) * 100)}'i ayrica okunuyor")
    print("Mod            : " + ("tum ekran cevriliyor (--hepsi)" if a.hepsi
                                 else "sadece altyazilar (tum ekran icin --hepsi)"))

    son_kayit = time.time()
    try:
        while True:
            t = time.time()
            if not a.hepsi:  # okuma serit is parcaciginda; burada sadece onbellek kaydedilir
                time.sleep(1)
                if time.time() - son_kayit > 30:
                    cevirmen.kaydet()
                    son_kayit = time.time()
                continue
            kare = kaynak.kare()
            if kare is None:
                time.sleep(0.5)
                continue
            serit_y = int(kare.shape[0] * a.serit) if a.serit else None
            isle(kare, t, "tam", serit_y, 0, ocr)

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
