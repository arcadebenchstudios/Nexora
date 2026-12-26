# Reddit Post — Ready to Publish (Once Repo Is Public)

## Title

```text
Introducing Nexora.
```

## Recommended Image Carousel Order (Upload to Reddit)

1. `docs/assets/reddit-cover.png` — Cover card ("Introducing Nexora.")
2. `docs/screenshots/dashboard.png` — Live Dashboard (connection status, NOVA telemetry, DashLaunch plugins, Quickinstall)
3. `docs/screenshots/game-manager.png` — Game Manager (real Aurora `content.db` sync & decoded DXT4/5 covers)
4. `docs/screenshots/dashlaunch.png` — DashLaunch Manager (lossless graphical `launch.ini` editor)
5. `docs/screenshots/skins.png` — Skin Manager (`XUIZ v1` `.xzp` inspector & Material You palette extraction)
6. `docs/screenshots/mobile-pwa.png` — Responsive Android / Mobile PWA view

---

## Post Body (Copy & Paste into Reddit)

> I built **Nexora** — a modern, local-first Xbox 360 management & utility suite that replaces juggling five different FTP tools, editors, and scripts with one clean app.
>
> **Runs standalone on Windows & Linux (no Python, Node, or extra runtimes needed), plus works as an installable PWA on Android/tablets over your local network.**
>
> **GitHub & Downloads:** https://github.com/arcadebenchstudios/Nexora/releases/latest
>
> ---
>
> ### What Nexora does
>
> - **Dashboard** — Live console status across **FTPDLL (`:7564`)**, **Aurora FTP (`:21`)**, and **Aurora NOVA (`:9999`)**, temps/RAM telemetry, DashLaunch plugins, Quickinstall status, and recently installed games.
> - **Game Manager** — Reads Aurora's real `content.db` and `settings.db`, decodes `RXEA v1` `.asset` covers and lazy `1280×720` backgrounds, handles favorites/categories/notes, flags duplicates & missing files, lets you launch titles through Aurora, and includes a one-click **Export TXT** library button.
> - **Quickinstall Automation** — Drop a game **`.zip`**, **`.rar`** (RAR4/RAR5), or **`.7z`** into the watch folder and Nexora validates it, prompts for a password in-memory if encrypted, safely extracts it, unwraps ripper wrapper folders, sanitizes filenames for **Xbox 360 FATX** (42-char ASCII limit, accents, collisions), uploads & size-verifies every file, detects `Cover/cover.png`, and applies covers in Aurora's real **Linear DXT4/5** format (plus a **Resend Cover** button for games Aurora hasn't scanned yet).
> - **Dual-Pane FTP File Manager & Transfer Engine** — Browse both your PC and console side-by-side, queue concurrent transfers, resume/retry safely, benchmark **FTPDLL vs Aurora FTP** throughput, and automatically handle Aurora FTP's signed `int32` overflow on **2–4 GiB files**.
> - **Aurora Asset Editor & Skin Manager** — Edit/replace covers, backgrounds, icons, and banners natively in **Linear DXT4/5** (no external image converters), inspect/backup/install `.xzp` (`XUIZ v1`) skins directly into `Aurora\Skins\`, and extract a matching **Material You** color palette straight from your Aurora skin.
> - **DashLaunch Manager** — Graphical editor for `launch.ini` with diff preview, automatic versioned backups, plugin slot management, and lossless preservation of unknown keys/sections.
> - **Storage Manager, Folder Organizer, Repos, Logs & Troubleshooting** — Interactive treemap visualization, uninstall candidates, curated + custom homebrew repos, centralized activity logs, and diagnostics.
> - **Multi-Device LAN Pairing (No Cloud, No Accounts)** — Pair your phone, tablet, or another PC once with a 6-digit approval code and manage/revoke sessions anytime.
>
> ---
>
> ### How to install & run (nothing else to install)
>
> 1. Go to **[Releases](https://github.com/arcadebenchstudios/Nexora/releases/latest)** and download the file for your OS:
>    - **Windows (x64):** `Nexora-Windows-x64.exe` — double-click it. It starts locally and opens Nexora in your default browser.
>    - **Linux (x64):** `Nexora-Linux-x64` — run:
>      ```bash
>      chmod +x Nexora-Linux-x64
>      ./Nexora-Linux-x64
>      ```
> 2. Open **Settings / FTPDLL Manager**, enter your Xbox 360's local IP (defaults: FTPDLL `7564`, Aurora FTP `21`, NOVA `9999`), and hit connect.
> 3. **Optional — Android / LAN PWA:** Open the LAN URL printed in the terminal (e.g. `http://192.168.x.x:8420`) on your phone, approve the 6-digit pairing code on your PC, and tap **Add to Home Screen**.
> 4. **Try it without an Xbox:** Run with `--sim` (e.g. `Nexora-Windows-x64.exe --sim`) to explore the entire app with the built-in Xbox 360 simulator.
>
> *Optional for `.rar` / `.7z` archives in Quickinstall:* `.zip` works out of the box everywhere; for `.rar`/`.7z`, install 7-Zip or WinRAR (Windows) or `sudo apt install p7zip-full unrar` (Linux).
>
> ---
>
> ### Safety & Hardware Testing
>
> - **No cloud, no telemetry, no accounts.** Everything runs locally (`%LOCALAPPDATA%\Nexora` on Windows, `~/.local/share/nexora` on Linux).
> - **Flash / NAND / SysExt / System partitions are write-protected by default.**
> - Hardware keys (`cpukey`, `dvdkey`, `serial`, `consoleid`, `xuid`) and passwords are automatically redacted from logs and diagnostics.
> - Tested against a real Trinity RGH Xbox 360 (`2.0.17559.0`, Aurora `0.7b.2`, DashLaunch `3.21`) including real FTPDLL/Aurora FTP/NOVA reads, `content.db`/`settings.db` sync, DXT4/5 `.asset` covers & backgrounds, `.xzp` skin installs, Quickinstall (including 2–4 GiB files), and FATX sanitization. *(Note: the Windows `.exe` is built cleanly by GitHub Actions CI — feedback from anyone running it on Windows is very welcome!)*
>
> Happy to answer any questions or take feedback/feature requests!
