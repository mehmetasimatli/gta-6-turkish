"""
OBS'i ceviri icin hazirlar (bir kez calistirmak yeterli, tekrar calistirmak zararsiz):

- "Oyun Gecikmeli" adinda bir ic sahne olusturur, icine oyun kaynagini koyar ve
  goruntuyu GECIKME ms geciktirir. Ana sahnede oyun yerine bu gecikmeli hali gosterilir.
- Sanal Kamera ise oyunun GECIKMESIZ halini gormeye devam eder; program cevirisini
  boylece izleyici yaziyi gormeden once hazirlar.
- Oyunun sesini de ayni miktarda geciktirir (goruntuyle uyumlu kalsin diye).

Kullanim:
    python obs_kurulum.py                       # varsayilanlar: oyun / Masaustu Ses / 2500 ms
    python obs_kurulum.py --oyun "Capture Card" --ses "Capture Card" --gecikme 1000
"""
import argparse
import os
import sys

from altyazi import env_oku

ARA_SAHNE = "Oyun Gecikmeli"
FILTRE_MAKS = 500  # OBS "Gorunum Gecikmesi" filtresi en fazla 500 ms


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sahne", help="ana sahne (bos: su anki sahne)")
    p.add_argument("--oyun", default="oyun", help="oyun goruntusu kaynagi")
    p.add_argument("--ses", default="Masaüstü Ses", help="oyun sesinin geldigi kaynak")
    p.add_argument("--ceviri", default="ceviri", help="ceviri tarayici kaynagi")
    p.add_argument("--gecikme", type=int, default=2500, help="ms (canlida OCR okumasi 1.6 sn surebiliyor)")
    a = p.parse_args()

    env_oku()
    import obsws_python as obs

    c = obs.ReqClient(
        host="localhost",
        port=int(os.environ.get("OBS_WS_PORT", 4455)),
        password=os.environ.get("OBS_WS_PASSWORD", ""),
        timeout=5,
    )
    sahne = a.sahne or c.get_current_program_scene().scene_name

    # 1) Ic sahne + oyun kaynagi
    sahneler = [s["sceneName"] for s in c.get_scene_list().scenes]
    if ARA_SAHNE not in sahneler:
        c.create_scene(ARA_SAHNE)
    ic = {i["sourceName"]: i["sceneItemId"] for i in c.get_scene_item_list(ARA_SAHNE).scene_items}
    oyun_id = ic.get(a.oyun) or c.create_scene_item(ARA_SAHNE, a.oyun, True).scene_item_id
    # Sanal Kamera ("Kaynak" modu) kaynagi en-boy oranini koruyup ortalayarak sigdirir;
    # burada da birebir ayni yerlesim olmali ki ceviri kutulari tam ustune otursun.
    v = c.get_video_settings()
    c.set_scene_item_transform(ARA_SAHNE, oyun_id, {
        "positionX": 0, "positionY": 0, "rotation": 0, "alignment": 5,
        "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
        "boundsWidth": v.base_width, "boundsHeight": v.base_height,
        "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0,
    })

    # 2) Gecikme filtreleri (500 ms'lik parcalar halinde)
    for f in c.get_source_filter_list(ARA_SAHNE).filters:
        if f["filterName"].startswith("Ceviri Gecikmesi"):
            c.remove_source_filter(ARA_SAHNE, f["filterName"])
    kalan, n = a.gecikme, 1
    while kalan > 0:
        parca = min(kalan, FILTRE_MAKS)
        c.create_source_filter(ARA_SAHNE, f"Ceviri Gecikmesi {n}", "gpu_delay", {"delay_ms": parca})
        kalan -= parca
        n += 1

    # 3) Ana sahne: oyunun kendisini gizle, gecikmeli halini ceviri kaynaginin hemen altina koy
    ogeler = {i["sourceName"]: i for i in c.get_scene_item_list(sahne).scene_items}
    if a.oyun in ogeler:
        c.set_scene_item_enabled(sahne, ogeler[a.oyun]["sceneItemId"], False)
    if ARA_SAHNE not in ogeler:
        yeni_id = c.create_scene_item(sahne, ARA_SAHNE, True).scene_item_id
    else:
        yeni_id = ogeler[ARA_SAHNE]["sceneItemId"]
        c.set_scene_item_enabled(sahne, yeni_id, True)
    if a.ceviri in ogeler:
        ceviri_sira = c.get_scene_item_index(sahne, ogeler[a.ceviri]["sceneItemId"]).scene_item_index
        c.set_scene_item_index(sahne, yeni_id, max(ceviri_sira - 1, 0))
        # ceviri en ustte kalsin
        son = len(c.get_scene_item_list(sahne).scene_items) - 1
        c.set_scene_item_index(sahne, ogeler[a.ceviri]["sceneItemId"], son)
        c.set_input_settings(a.ceviri, {"url": f"http://localhost:8765/?gecikme={a.gecikme}"}, True)

    # 4) Ses gecikmesi
    try:
        c.set_input_audio_sync_offset(a.ses, a.gecikme)
        print(f"'{a.ses}' sesi {a.gecikme} ms geciktirildi")
    except Exception as e:  # noqa: BLE001
        print(f"!! Ses gecikmesi ayarlanamadi ({a.ses}): {e}")

    # 5) Sanal Kamera gecikmesiz oyunu gostermeli
    print(f"Hazir: '{sahne}' sahnesinde oyun {a.gecikme} ms gecikmeli gosteriliyor.")
    print(f"Sanal Kamera cikisinin 'Kaynak: {a.oyun}' oldugundan emin olun (gecikmesiz hali).")


if __name__ == "__main__":
    sys.exit(main())
