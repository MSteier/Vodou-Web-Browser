# Vodou (containerized)

A privacy-first desktop web browser built on **PyQt6 / QtWebEngine**, packaged
to run in a container and viewed in your web browser — no host X server needed.

**Source & full docs:** https://github.com/MSteier/Vodou-Web-Browser

## Quick start

```bash
docker run -p 127.0.0.1:8080:8080 -v vodou-data:/home/vodou/.vodou msteier/vodou
```

Then open **http://localhost:8080/** in any browser. Vodou appears there,
running inside the container. Works the same on Windows, macOS, and Linux.

- `-p 127.0.0.1:8080:8080` — serves the noVNC web viewer on this computer only.
  The viewer has no password of its own, so keep the `127.0.0.1:` prefix unless
  an authenticating reverse proxy sits in front of it. For LAN access, the
  repo's `docker/setup` script generates that proxy's password on your machine
  (random per install, shown once; never baked into the image). See the full
  docs. Change
  the middle number to use a different local port (e.g.
  `-p 127.0.0.1:9000:8080` → http://localhost:9000/).
- `-v vodou-data:/home/vodou/.vodou` — persists your profile (bookmarks, vault,
  plugins) across runs. Drop it for a fully disposable session.
- `-e VNC_GEOMETRY=1920x1080` — optional, sets the virtual screen size.

## Tags
- `latest` — most recent build (includes the built-in web viewer)
- `1.54.19` — pinned version

Tags match Vodou's own version. A rebuild of the same Vodou version (a newer base
image or security-patched system packages) gets a revision suffix instead:
`1.54.10-r1`, `1.54.10-r2`, and so on. Same browser, updated image.

## Changelog
- **1.54.19** — Automatic updates on desktop: a new version downloads with a
  progress bar, shows what changed, and asks before restarting. The update
  buttons in About are greyed out when there is nothing to install. Docker
  users still update by pulling the newer image.
- **1.54.18** — Security: passwords captured for the vault no longer pass
  through the page's JavaScript console, so they can't appear in DevTools.
  Capture now uses a private QWebChannel that exists only in Vodou's
  isolated script world, out of reach of the site's own scripts. Replika's
  chat-panel flicker fix now also applies on its new my.replika.com domain.
- **1.54.17** — Fixes **Too Many Requests** on SearXNG search sites, including
  search.misttechnologies.net: Vodou now sends a standard Accept-Language
  header (`en-US,en;q=0.9`) like other browsers, so SearXNG's bot detection
  no longer mistakes it for a script. Location & region emulation still
  overrides it when turned on. The image now includes an emoji font, so
  emoji (including the 🛡 tracker shield in the status bar) render
  instead of empty boxes.
- **1.54.16** — Choosing **Cowl** or **SearXNG (local)** in ☰ → Settings →
  Search engine now switches the start page too, and the local option works
  from inside the container (bridged to the SearXNG stack on your computer).
  Adds **Exit** to the bottom of the ☰ menu. Inside Docker, the update notice
  and About box now say how to update: `docker pull msteier/vodou:latest`,
  then recreate the container (your profile volume keeps your data).
- **1.54.15** — Cowl (search.misttechnologies.net), Mist Technologies' private
  SearXNG search, is now the default start page and search engine. Adds a
  Settings toggle for Claude (MCP) access, and the updater now pairs
  PyQt6-WebEngine 6.140 with PyQt6 6.12 automatically.
- **1.54.14** — Full UI localization: the Check Bookmarks, Downloads,
  certificate viewer, first-run onboarding wizard, Chrome/Edge import, and
  Plugins dialogs are now translated into all 14 supported languages,
  joining the ☰ menu, password vault, and About/update dialog from earlier
  releases. Every dialog in the browser is now localized.
- **1.54.13** — Indian languages: Hindi for the interface (the ☰ menu,
  password vault, and About/update dialog), Hindi and Tamil spell check with
  offline dictionaries, and page translation into Hindi, Bengali, Tamil,
  Telugu, Marathi, and Gujarati. Bengali, Tamil, Telugu, Marathi, and Gujarati
  can be chosen as the interface language but show English until their
  translations are added.
- **1.54.12** — One-click import of bookmarks/passwords from Chrome or Edge;
  a first-run onboarding wizard; multi-language spell check with offline
  dictionaries bundled for 7 languages (nothing is ever downloaded); and
  local-AI page translation into 8 languages. Starts full UI localization:
  the ☰ menu, password vault, and About/update dialog are now available in
  Spanish, French, German, Portuguese, Chinese, Japanese, Russian, and Arabic
  (machine-translated so far; more dialogs follow in later releases).
  Background tabs now freeze after 15 minutes (up from 60 seconds), and the
  old discard-timeout setting is gone — tabs are always frozen, never
  discarded.
- **1.54.11** — Automatically applies the glass-blur workaround on my.replika.ai
  to address flickering chat inputs and messages. Panels remain translucent
  without the blur. Removes the Graphics submenu.
- **1.54.10** — **Check Bookmarks** now shows a progress bar ("9 / 20 checked
  (45%)") and clearly reports when the scan is complete, with how many
  bookmarks failed. While a scan runs, Stop scan is the only active button;
  when it finishes or is stopped, the others come back and Stop scan greys out.
- **1.54.9** — Trimmed the image further: GTK 3, CUPS, ATK, gdk-pixbuf, cairo,
  and pango are no longer installed. Only two optional Qt plugins could use
  them (the GNOME desktop theme and the CUPS printer backend), and a running
  Vodou loads neither. Docker Scout: 5 High / 7 Medium / 66 Low, down from
  5 / 14 / 85, still with nothing fixable. The 5 High findings are in core
  Debian libraries (libxml2, expat, zlib, perl) awaiting upstream fixes.
- **1.54.8** — Removed **Review with local AI** from Manage bookmarks. It was
  slow, needed Ollama, and its verdicts were only suggestions; **Check
  Bookmarks** already finds broken links with plain HTTP checks and needs no
  AI. Local AI chat, search summaries, and "Check this site" are unchanged.
- **1.54.7** — Security hardening of the image, cutting Docker Scout's findings
  from 13 High / 19 Medium / 102 Low to 5 High / 14 Medium / 85 Low, with no
  fixable vulnerability of any severity left. pip is now removed once the
  dependencies are installed: even the newest pip vendors msgpack 1.1.2 and
  setuptools 70.3.0's pkg_resources (both High), and nothing in the container
  needs pip at runtime. The window manager is now **evilwm** instead of
  fluxbox: fluxbox pulled in imlib2 and, through it, the libheif, librsvg, and
  jpeg-xl image decoders (9 High/Medium CVEs), none of which anything else
  uses. Vodou's window now has a thin border instead of a title bar; move it
  with Alt+drag. The 5 remaining High findings are in core Debian libraries
  (expat, libxml2, perl, zlib) that Debian hasn't fixed yet.
- **1.54.6** — Fixed an intermittent crash in **Check Bookmarks**: freeing a
  finished link check mid-scan let Qt reuse its memory for a newer check
  before PyQt was done with the old one. On Linux (including this image) that
  aborted the scan with "wrapped C/C++ object of type QNetworkReply has been
  deleted"; on Windows it could close the whole browser. Finished checks are
  now kept until the scan ends and freed together. The Qt & WebEngine
  updater window and its diagnostics report now also show the Chromium
  **security-patch** version, matching About Vodou.
- **1.54.5** — Moved the image to Python 3.14: the base is now
  `python:3.14-slim` (still the slim Debian variant, pinned by digest) instead
  of `python:3.13-slim`, matching the Python the desktop app is developed and
  tested on. The required dependency-audit check now resolves against 3.14 too,
  so it audits the same interpreter the image ships. About Vodou also gained a
  **Security patches** row: Qt WebEngine backports Chrome's security fixes onto
  an older Chromium base, so this shows the Chrome release the engine is
  actually patched through, next to the base Chromium version.
- **1.54.4** — Removed roughly 40 more vulnerabilities by no longer installing
  noVNC and websockify via apt: Debian's `novnc` package hard-depends on
  `websockify`, which drags in `python3-numpy`, `python3-redis`,
  `python3-jwcrypto`, and Node.js — none of which noVNC's static web assets or
  websockify's actual runtime use — plus stale duplicate copies of
  `cryptography`/`urllib3` alongside the current ones Vodou's own dependencies
  install. websockify is now installed via pip (same upstream project, no
  extra baggage); noVNC's web assets are fetched directly from its pinned,
  checksum-verified upstream release — the same v1.6.0 Debian's package
  shipped. No functional change to the web viewer.
- **1.54.3** — Docker Scout found 249 vulnerabilities in the 1.54.2 image, all
  in third-party OS packages and Python libraries, none in Vodou's own code.
  Root causes: the pinned `python:3.13-slim` base digest had gone stale since
  it was set, freezing in since-patched Debian `perl`/`glibc`/`openssl` CVEs
  (all 6 critical findings were here); and a reused Docker build-cache layer
  meant `pip install` never re-resolved `cryptography`/`urllib3` to newer
  patched releases despite floating version requirements. This build bumps
  the base image digest and forces a clean dependency install.
- **1.54.2** — Security and reliability fixes from a full-repo review: a
  deceptive-site warning that could get stuck disabled for the rest of a tab
  after leaving it any way other than its own buttons; a Safe Browsing cache
  that never actually hit for known-safe sites and could lose a feed's
  malware hosts if only one of two feeds failed to refresh; a cross-site
  confirmation for password capture/update on shared-suffix domains (e.g.
  `*.github.io`), matching the existing fill-time warning; vault auto-lock no
  longer stays deferred just because an unrelated dialog is open; a hung
  security-key ceremony can no longer freeze the whole window; the vault file
  gets the same permission hardening on Windows that it already had on Linux;
  a malformed bookmarks file can no longer crash startup; a TOCTOU symlink
  race in secure delete is closed; and credential capture no longer risks
  grabbing an unrelated form field as the username.
- **1.54.1** — **Manage bookmarks… → Check Bookmarks…**, a fast HEAD/GET link
  checker that needs no AI model: only failed bookmarks are listed (HTTP
  errors, DNS failures, timeouts, SSL errors, redirect loops), with adjustable
  timeout and concurrency. A rate-limited or overloaded server (429/503) is
  backed off and retried on the same method — honoring `Retry-After` — instead
  of being hammered or misreported as broken. Also adds **Review with local
  AI…**, which compares fetched page text against the saved title/URL via your
  local Ollama model to flag replaced pages, parked domains, or soft error
  pages that a status-code check alone would miss; failures are retried up to
  three times before being shown for review, and removal always requires
  confirmation. Local AI chat also gained an optional **Search web** toggle
  that sends only the latest typed question through SearXNG to upstream search
  engines for current results and source links — inference stays local, and
  the toggle is remembered.
- **1.53.1** — The **☰ menu → Bookmarks** submenu and the **▤ toolbar
  dropdown** now list saved bookmarks alphabetically by title (case-
  insensitively); the stored order, and bookmarks-bar drag ordering, are
  unchanged. This build also refreshes the bundled PyQt6 / Qt WebEngine
  runtime wheels.
- **1.53.0** — New coordinated updater for the Qt stack (**About → "Qt &
  WebEngine…"**). It treats PyQt6, PyQt6-WebEngine and their bundled Qt +
  Chromium runtime as one dependency group: resolves a mutually compatible
  set from PyPI, never upgrades Python or mixes incompatible versions, backs
  up the current packages before touching anything, verifies every download
  against PyPI's published SHA-256, and finishes on restart via a separate
  helper that rolls back automatically and relaunches Vodou if anything
  fails. Adds a copy-paste diagnostics report (versions, OS, packaging,
  install directory). This image ships the updated **Qt WebEngine 6.11.2**
  runtime. *In the container you update by pulling a newer image tag — the
  in-app Qt updater is for source installs and reports itself unavailable
  here.*
- **1.52.0** — Password vault overhaul: local strength analysis, a strong-
  password generator, cross-site password-reuse detection, automatic exact-
  duplicate cleanup, and a redesigned dashboard (Website / Website Safety /
  Username-Email / Password / Strength / Duplicated / Last Changed columns).
  Ask AI gained "Check this site," which grounds answers about a page's
  safety in Vodou's own local spoofcheck/Safe Browsing/certificate checks
  instead of the model guessing. Fixed a credential-capture race where a
  fast post-login redirect could occasionally attribute a submitted
  password to the wrong site.
- **1.50.0** — Fixed a crash-loop on Linux hosts with no desktop keyring
  (Secret Service/KWallet unavailable, e.g. this VNC image): the session
  autosave and setting-protection snapshot writers only caught `OSError`
  around at-rest sealing, but a missing keyring raises a different
  exception — it escaped a Qt timer slot and crashed the app every ~13s,
  which under `--restart unless-stopped` looked like the container
  restarting forever. Both writers now fail closed the same way the
  cookie jar already did: skip the write, keep running.

## How it works

The image carries its own virtual display: **Xvfb** (headless X server) + a
light window manager + **x11vnc** + the **noVNC** web client. The container
renders Vodou onto the virtual display and streams it to your browser over the
port you published. There is nothing to install on the host.

## Security note — Chromium sandbox

To run with **no special flags**, this image starts with Chromium's sandbox
**OFF** (`QTWEBENGINE_DISABLE_SANDBOX=1`); the container prints a notice saying
so at startup. To keep the sandbox on, run with:

```bash
docker run -p 127.0.0.1:8080:8080 --cap-add SYS_ADMIN \
  -e QTWEBENGINE_DISABLE_SANDBOX=0 \
  -v vodou-data:/home/vodou/.vodou msteier/vodou
```

Runs as a **non-root** user (`vodou`, uid 10001).

## Notes
- One Windows-only feature — unlocking the vault with a **FIDO2 security key** —
  is not available in the Linux container (the vault still works via password);
  everything else runs normally.
- Prefer a native window (Linux host with its own X server, no VNC)? The
  repository ships a minimal `./Dockerfile` for that; build it yourself and run
  with `-e DISPLAY` + `--cap-add SYS_ADMIN`. See the repo for details.

## License / issues
See the GitHub repository for source, license, and issue tracking:
https://github.com/MSteier/Vodou-Web-Browser
