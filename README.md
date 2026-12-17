# OMEe-Music---YT-Music-Downloader
Youtube Music Downloader
# 🎵 OMEe Music

<div align="center">

**Clean, fast YouTube & YouTube Music to MP3 downloader with CustomTkinter UI**

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-CustomTkinter-1F6FEB?style=for-the-badge)
![Engine](https://img.shields.io/badge/Engine-yt--dlp-FF0000?style=for-the-badge)
![Format](https://img.shields.io/badge/Output-MP3%20(ID3)-00B894?style=for-the-badge)

</div>

---

## ✨ Features

* **Single Songs, Albums & Playlists:** Paste a song, album, or playlist URL (or playlist/album ID) and download tracks in parallel.
* **Selectable MP3 Bitrates:** Choose between **320 kbps**, **256 kbps**, **192 kbps**, and **128 kbps**.
* **Automatic Metadata & Square Album Art:** Embeds Title, Artist, Album Artist, Album, Release Year, and a cropped `1:1` JPEG cover into ID3 tags.
* **Smart Retry & Client Fallback:** Automatically retries failed tracks and cycles through YouTube client profiles when needed.
* **Built-in `yt-dlp` Updater:** Update the downloader engine right from the app interface when running from source.

---

## 📦 Prerequisites

Before running **OMEe Music**, make sure you have:

1. **Python 3.9+** installed (`python --version`)
2. **FFmpeg** installed and added to your system **PATH** (required for MP3 conversion) — download from [ffmpeg.org](https://ffmpeg.org)

---

## 🚀 Installation

### 1. Clone or Download the Repository

```bash
git clone [https://github.com/YOUR_USERNAME/YOUR_REPO.git](https://github.com/YOUR_USERNAME/YOUR_REPO.git)
cd YOUR_REPO
```

*(Or download the ZIP from GitHub, extract it, and open a terminal inside the folder.)*

### 2. Install Python Dependencies

```bash
pip install customtkinter yt-dlp mutagen pillow
```

---

## ▶️ How to Run

### Run via Python

```bash
python omee_music.py
```

### Run via `run.bat` (Windows)

Double-click `run.bat` or run it from Command Prompt:

```bat
run.bat
```

---

## 📂 Where Downloads Are Saved

By default, converted MP3 files are saved to:

```text
~/Downloads/OMEe Music
```

*(Example on Windows: `C:\Users\<YourUsername>\Downloads\OMEe Music`)*

---

## 🛠️ Troubleshooting

* **`FFmpeg not found` warning:** Install FFmpeg and add its `bin` folder to your system `PATH`, then restart your terminal/app.
* **YouTube extraction / 403 / age-related errors:** Click **Update Engine (yt-dlp)** inside the app (or run `pip install -U yt-dlp`), then restart **OMEe Music**.
* **Missing module error:** Re-run `pip install customtkinter yt-dlp mutagen pillow` using the same Python environment you use to launch the script.

---

## ⚠️ Disclaimer

This tool is intended for personal and educational use. Please respect copyright laws and YouTube's Terms of Service.
````[cite: 2]

---

### 💡 Podu Upadesayak
* Oyage repo eke `run.bat` file ekak thiyenawa nam, eke athule thiyena path/commands anuwa **How to Run** section eka thawa tikak exact karaganna puluwan[cite: 1].
* GitHub **Releases** walin `.exe` file ekak bedanna hithanawa nam, `README.md` ekata **Download Pre-built `.exe` (Releases)** kiyala section ekakuth lesiyen ekathu karanna puluwan.

Meka oyage repo ekata galapenawada, nathnam `run.bat` / `.exe` release gana thawa wisthara ekathu karannada?
