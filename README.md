<div align="center">

<img src="docs/assets/banner.png" alt="Nexora — Xbox 360 Management & Utility Suite" width="100%" />

# Nexora

**A modern, local-first Xbox 360 management & utility suite.**  
Game library · Quickinstall (`.zip` / `.rar` / `.7z`) · Dual-pane FTP · Aurora Asset & Skin Manager · DashLaunch GUI · Storage Treemap · Multi-device PWA

![Version](https://img.shields.io/badge/version-0.9.2-6750A4?style=flat-square)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Android%20PWA-35E4A9?style=flat-square&labelColor=1E1B24)
![Backend](https://img.shields.io/badge/backend-Python%203.12%20%7C%20FastAPI%20%7C%20SQLite-2B2633?style=flat-square)
![Frontend](https://img.shields.io/badge/frontend-Zero--Build%20ES%20Modules%20%7C%20Material%20You-2B2633?style=flat-square)

</div>

---

## Quick Start (No Installation Required)

Download the standalone executable for your OS from the **[Releases](../../releases)** page and run it — **no Python, Node.js, or extra runtimes needed**:

| Platform | Download | How to Run |
|---|---|---|
| **Windows (x64)** | `Nexora-Windows-x64.exe` | Double-click `Nexora-Windows-x64.exe` — Nexora starts locally and opens in your default browser. |
| **Linux (x64)** | `Nexora-Linux-x64` | `chmod +x Nexora-Linux-x64 && ./Nexora-Linux-x64` |
| **Android / Tablets / LAN** | Installable PWA | Open the LAN URL printed in the terminal (e.g. `http://<pc-ip>:8420`), pair once, and tap **Add to Home Screen**. |

> **Built-in Simulator:** Launch with `--sim` (e.g. `Nexora-Windows-x64.exe --sim`) to explore every feature without a physical Xbox 360 connected.

### Where Data Is Stored
- **Windows:** `%LOCALAPPDATA%\Nexora`
- **Linux:** `~/.local/share/nexora`
- Override anytime with the `NEXORA_DATA_DIR` environment variable.

---

## Screenshots

<table>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/dashboard.png" alt="Nexora Dashboard" />
      <p align="center"><sub><b>Dashboard</b> — Live connection status, Aurora NOVA telemetry, DashLaunch plugins, and Quickinstall overview</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/game-manager.png" alt="Nexora Game Manager" />
      <p align="center"><sub><b>Game Manager</b> — Real Aurora <code>content.db</code> sync, decoded DXT4/5 covers, search, filtering, and TXT export</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/dashlaunch.png" alt="Nexora DashLaunch Manager" />
      <p align="center"><sub><b>DashLaunch Manager</b> — Lossless graphical editor for <code>launch.ini</code> with backups, diff preview, and plugin slots</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/skins.png" alt="Nexora Skin Manager" />
      <p align="center"><sub><b>Skin Manager</b> — <code>XUIZ v1</code> <code>.xzp</code> inspector, direct install/backup, and dynamic Material You palette extraction</sub></p>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/mobile-pwa.png" alt="Nexora Mobile PWA" width="240" />
  <br />
  <sub><b>Responsive Web / Android PWA</b> — Persistent device pairing with revocable sessions over your local network</sub>
</p>

---

## Key Features

- **Dual Xbox 360 Connectivity**
  - Supports **FTPDLL (`xFTPDll`, port `7564`)** and **Aurora FTP (port `21`)** with automatic drive mapping (`fHdd` ↔ `Hdd1:`), **Flash/SysExt/System write guards**, and **unsigned `uint32` `SIZE` handling** for 2–4 GiB files.
  - Supports **Aurora NOVA HTTP API (port `9999`)** for live console telemetry, temperatures, profiles, and DashLaunch info (sensitive keys like `cpukey`/`dvdkey`/`serial`/`xuid` are automatically redacted).
- **Game Manager**
  - Reads real Aurora `content.db` & `settings.db`, decodes `RXEA v1` `.asset` covers and lazy on-demand `1280×720` backgrounds, tracks favorites/categories/notes, flags duplicates/missing files, and exports your full library as `.txt`.
  - Non-destructive sync guard prevents transient Aurora FTP hiccups from overwriting your cached library.
- **Quickinstall Automation**
  - Folder watcher supporting **`.zip`**, **`.rar`** (RAR4/RAR5 via `unrar`/`7z`), and **`.7z`** archives, with in-memory password prompt support for encrypted archives.
  - Automatic **FATX filename sanitization** (42-character ASCII limit, accent transliteration, case-insensitive collision handling), ripper wrapper-folder unwrapping, `Cover/` subfolder detection, safe resume-on-retry, and **Resend Cover**.
- **Native Aurora Asset & Skin Tools**
  - Pure-Python **`Linear DXT4/5` (BC3, 8-in-16 swapped)** `.asset` encoder/decoder matching real Aurora `0.7b.2` `GC`/`BK`/`GL` files — no external image tools required.
  - Always targets Aurora's real `GameData/{TitleID}_{ContentIdHex}/` directory.
  - `XUIZ v1` `.xzp` skin parser, validator, direct installer (`Aurora\Skins\`), backup/restore, and Material You palette extraction.
- **DashLaunch Manager**
  - Graphical editor preserving unknown/unsupported `launch.ini` sections and keys verbatim, automatic timestamped backups, diff preview, and plugin slot management.
- **Transfer Engine, File Manager & Storage**
  - Dual-pane FTP file manager, shared concurrent transfer queue, FTP throughput speed test (`FTPDLL` vs `Aurora FTP`), interactive storage treemap, folder organizer, homebrew/repo catalog, notifications, logging, and troubleshooting assistant.
- **Multi-Device LAN Pairing**
  - Zero cloud, zero accounts. Pair phones, tablets, or secondary PCs once with a 6-digit approval code and manage/revoke sessions anytime.

---

## Architecture

```text
  ┌─────────────────────┐   ┌─────────────────────┐   ┌─────────────────────┐
  │  Native Linux App   │   │  Windows / Browser  │   │  Android / iOS PWA  │
  │  (GTK3+WebKit2GTK)  │   │  (Standalone .exe)  │   │  (LAN Paired)       │
  └──────────┬──────────┘   └──────────┬──────────┘   └──────────┬──────────┘
             └─────────────────────────┼─────────────────────────┘
                                       ▼
                     ┌───────────────────────────────────┐
                     │   Shared FastAPI + WebSocket Core │
                     │   SQLite (WAL) · Transfer Engine  │
                     │   Quickinstall · Asset/XZP Codec  │
                     └─────────────────┬─────────────────┘
                                       ▼
              ┌─────────────────────────────────────────────────┐
              │       Xbox 360 (RGH / JTAG, Local Network)      │
              │  FTPDLL :7564  ·  Aurora FTP :21  ·  NOVA :9999 │
              └─────────────────────────────────────────────────┘
```

- **No Node.js / npm dependencies** — the frontend is pure HTML, CSS custom properties, and ES modules.
- **Automated CI Builds** — GitHub Actions builds `Nexora-Windows-x64.exe` and `Nexora-Linux-x64` via PyInstaller on every push and publishes them to Releases on version tags (`v*`).

---

## Running from Source

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python nexora_standalone.py      # Add --sim for built-in Xbox 360 simulator
```

On Linux, you can also run the native desktop wrapper:

```bash
./scripts/run-desktop.sh
```

Run the test suite:

```bash
pytest -v tests/test_nexora.py
```

---

## Optional Tools for `.rar` / `.7z` Archives

`.zip` extraction works out of the box everywhere. To also extract `.rar` and `.7z` archives in Quickinstall:
- **Windows:** Install **7-Zip** (add `7z.exe` to `PATH`) or **WinRAR**.
- **Linux:** `sudo apt install p7zip-full unrar`

---

## Safety & Verification Notes

- Flash/NAND/SysExt/System partitions are write-protected by default.
- Original source archives and staging files are preserved until transfer & size verification succeed.
- Hardware-verified read/write flows on a real Trinity RGH Xbox 360 (`2.0.17559.0`, Aurora `0.7b.2`, DashLaunch `3.21`) cover FTPDLL, Aurora FTP, NOVA API, `content.db`/`settings.db`, DXT4/5 `.asset` covers/backgrounds, `.xzp` skins, Quickinstall (including 2–4 GiB files), and FATX sanitization.

---

## Like my work? Support me! / Gostou do meu trabalho? Me apoie!

If this project saved you time, helped you out, or just made your day a little better, consider tossing something into my donate box. Supporting also gives you access to my **bench**, where you can interact with me directly, chat, and get firsthand updates on my projects. Every bit helps keep these projects alive and free!

Se este projeto te economizou tempo, te ajudou ou apenas melhorou o seu dia, considere contribuir na minha vaquinha. Apoiar também te dá acesso à minha **bancada**, onde você pode interagir diretamente comigo, conversar e receber informações em primeira mão sobre os meus projetos. Qualquer ajuda mantém esses projetos vivos e gratuitos!

[![Support Me](https://img.shields.io/badge/Support%20Me-Donate%20Box-00b894?style=for-the-badge&logo=heart&logoColor=white)](https://vaquinha.arcadebench.workers.dev/)
[![Apoiar](https://img.shields.io/badge/Apoiar-Vaquinha-00b894?style=for-the-badge&logo=heart&logoColor=white)](https://vaquinha.arcadebench.workers.dev/)

> Directly / Diretamente: [Donate here / Doe aqui](https://vaquinha.arcadebench.workers.dev/)
