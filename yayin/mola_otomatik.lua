-- Mola sahnesine gecince mikrofonu kapatir ve kamerayi gizler.
-- Sahneden cikinca (ornegin F5 ile ana sahneye donunce) eski haline getirir:
-- molaya girmeden once mikrofon zaten kapaliysa kapali kalir.
-- OBS > Araclar > Betikler > + ile eklenir. OBS acik oldugu surece calisir.

obs = obslua

local KAPALI_SAHNELER = { ["Mola"] = true }   -- istersen ["Başlıyor"] = true ekle
local MIKROFON = "Mic/Aux"
local KAMERA_SAHNESI = "Oyun Gecikmeli"
local KAMERA = "Kamera"

local kayitli = nil   -- molaya girmeden onceki durum

local function kamera_item()
    local src = obs.obs_get_source_by_name(KAMERA_SAHNESI)
    if src == nil then return nil, nil end
    local item = obs.obs_scene_find_source(obs.obs_scene_from_source(src), KAMERA)
    return item, src
end

local function durum_al()
    local d = {}
    local mic = obs.obs_get_source_by_name(MIKROFON)
    if mic ~= nil then
        d.mic_kapali = obs.obs_source_muted(mic)
        obs.obs_source_release(mic)
    end
    local item, src = kamera_item()
    if item ~= nil then d.kamera_acik = obs.obs_sceneitem_visible(item) end
    if src ~= nil then obs.obs_source_release(src) end
    return d
end

local function uygula(mic_kapali, kamera_acik)
    local mic = obs.obs_get_source_by_name(MIKROFON)
    if mic ~= nil then
        if mic_kapali ~= nil then obs.obs_source_set_muted(mic, mic_kapali) end
        obs.obs_source_release(mic)
    end
    local item, src = kamera_item()
    if item ~= nil and kamera_acik ~= nil then obs.obs_sceneitem_set_visible(item, kamera_acik) end
    if src ~= nil then obs.obs_source_release(src) end
end

local function sahne_degisti(olay)
    if olay ~= obs.OBS_FRONTEND_EVENT_SCENE_CHANGED then return end
    local sahne = obs.obs_frontend_get_current_scene()
    if sahne == nil then return end
    local ad = obs.obs_source_get_name(sahne)
    obs.obs_source_release(sahne)

    if KAPALI_SAHNELER[ad] then
        if kayitli == nil then kayitli = durum_al() end
        uygula(true, false)
        obs.script_log(obs.LOG_INFO, ad .. ": mikrofon kapandi, kamera gizlendi")
    elseif kayitli ~= nil then
        uygula(kayitli.mic_kapali, kayitli.kamera_acik)
        kayitli = nil
        obs.script_log(obs.LOG_INFO, ad .. ": mikrofon/kamera eski haline dondu")
    end
end

function script_description()
    return "Mola sahnesinde mikrofonu kapatir ve kamerayi gizler, cikinca geri acar."
end

function script_load(settings)
    obs.obs_frontend_add_event_callback(sahne_degisti)
end
