# GTA 6 Live Translation Overlay

Real-time Turkish translation of everything written on screen in a console game, for live streams.

While streaming from a PS5 to Kick, the tool reads all English text in the game (subtitles, menus,
mission text), translates it with DeepL and places the Turkish translation exactly on top of each
piece of text in OBS. Viewers follow the game in Turkish.

[Türkçe README](README.tr.md)

## How it works

```
PS5 ─► Capture card ─► OBS "game" source
                          │
                          ├─► Virtual Camera (no delay) ─► altyazi.py: reads the text on screen (RapidOCR)
                          │                                   └─► translates it with DeepL (cached)
                          │
                          └─► "Delayed game" scene (2.5 s delay) ─► stream
                                   + "translation" browser source (http://localhost:8765) on top
```

The stream runs 2.5 seconds behind the game, so every translation is ready before viewers see the
original text. The start and end time of each piece of text is tracked, and the overlay shows the
Turkish version during exactly that window. If a translation is not ready yet, a blank box hides the
English.

## Highlights

- OCR on a live 1080p60 capture, translation through DeepL with a cache, and an overlay positioned
  over each piece of text
- No English text leaked across 542 test frames
- Subtitles are read on their own thread about every 0.2 s while the rest of the screen is read in
  parallel. In tests the average time until a translation is ready dropped from 0.59 s to 0.33 s,
  and the worst case from 1.25 s to 0.70 s
- Text colour and background are measured from the game; titles, menu items and speaker names get
  their own boxes; scrolling text is tracked
- Dual subtitles by default: the game's English subtitle stays and the Turkish one appears above it
- A manual dictionary (`sozluk.json`) fixes wrong translations, and a list of names (`isimler.txt`)
  keeps game, place and character names untranslated, case-sensitive
- OBS is configured automatically over the OBS WebSocket API (delayed scene, audio delay, alignment)

## Tech

Python, RapidOCR, DeepL API, OBS WebSocket, HTML/JavaScript overlay

## Setup

1. Create a `.env` file (never committed):
   ```
   DEEPL_API_KEY=...
   OBS_WS_PASSWORD=...
   ```
2. Python environment (Windows):
   ```
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
3. OBS:
   - Tools → WebSocket Server Settings → enabled.
   - In the scene, a `oyun` source (game capture) and a `ceviri` source (Browser, 1920x1080).
   - Virtual Camera settings → Output type: **Source**, Source: **oyun**.
   - Run `.venv\Scripts\python.exe obs_kurulum.py` to set up the delayed scene, the audio delay and
     the alignment. With a capture card:
     `obs_kurulum.py --oyun "<capture source>" --ses "<capture source>"`

## Usage

Start OBS, then double-click `baslat.bat`.

Useful options for `altyazi.py`:
- `--liste`: list screens and cameras (to find the Virtual Camera number)
- `--kaynak kamera:N`: Virtual Camera number
- `--resim file.png`: test a single screenshot
- `--cevirmen test`: test the layout without calling DeepL
- `--ayrinti`: print what was read on every pass
- `--serit 0`: turn off the separate subtitle reader

## Status

- [x] Screen reading, DeepL translation and cache
- [x] Pixel-aligned, delayed overlay in OBS
- [x] Automatic OBS setup over WebSocket
- [x] Capture card support (MJPEG 1080p60)
- [x] Manual dictionary and protected names
- [x] Parallel subtitle reader
- [ ] Slang dictionary for GTA
- [ ] Automatic detection of the Virtual Camera number
