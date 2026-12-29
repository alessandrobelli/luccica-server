# Lùccica server

The free companion program of **Lùccica**, the Android reading app that highlights each word of
a book as it is spoken. It runs on a PC with an NVIDIA graphics card, or on a small
[Linux computer without one](#without-a-graphics-card) that syncs slowly and does not narrate.

**The app works without it:** reading is free, and the phone can sync an audiobook by itself. The
server does it faster, and is the only way to have a text read aloud:

| Job | What it does | Speed on an RTX 5080 |
|---|---|---|
| **Sync** | lines up an audiobook you already have with its text, word by word | a few minutes per book |
| **Narrate** | reads a text aloud with a natural voice, then syncs it | ~1 h of work per 3 h of audio |

**Building an app?** See the [API guides and reference](https://alessandrobelli.github.io/luccica-server/).

**Contents:** [Install](#install) · [Connect this phone](#connect-this-phone) · [Day to day](#day-to-day) ·
[Several readers](#several-readers) · [Your network](#your-network) · [Privacy](#privacy) · [Voices](#voices) · [Languages](#languages) ·
[Settings](#settings) · [Troubleshooting](#troubleshooting) · [How it works](#how-it-works)

## Install

**Came here from the app's button "1 · Get the server for your PC"?** These steps are for the PC,
not the phone. Open this page there: **github.com/alessandrobelli/luccica-server**

### What you need

| | Minimum | Recommended |
|---|---|---|
| GPU | NVIDIA, 8 GB with `RACCONTAMI_ONE_JOB=1` | 12–16 GB |
| Driver | 570 or newer (it brings CUDA 12.8; required for RTX 50) | latest |
| Disk | 35 GB, nearly all of it downloaded (20 GB are models, which can go on another drive) | 50 GB on a fast drive, plus [finished work](#disk-space) |
| Software | Windows 10 or 11: nothing else. Linux: Python 3.12, ffmpeg, git | |

No NVIDIA card? On Linux the server also runs [without one](#without-a-graphics-card). On Windows and on a Mac
there is no installer for that: sync on the phone instead, in the app under **Settings → Sync → On this phone**.

Tested on Windows 11 with an RTX 5080. The Linux installer and the Docker images have not been run
on real hardware yet, and neither has an Apple graphics card (`RACCONTAMI_DEVICE=mps`); reports welcome.

### Windows

1. **Download [Luccica-Server-Setup.exe](https://github.com/alessandrobelli/luccica-server/releases/download/installer/Luccica-Server-Setup.exe)**
   and open it. If *Windows protected your PC* appears, click **More info**, then **Run anyway**: the
   installer is [not signed](#code-signing-policy).
2. **Follow its pages.** The usual answers are already filled in.
   - **Folder:** holds the code, its own Python and ffmpeg, and the packages (about 15 GB). Nothing is
     installed in Windows itself, and no administrator is needed.
   - **Models:** can go on another drive, for example `E:\raccontami-models`.
   - **Languages:** only what they need is downloaded. English alone is about 17 GB in all; each
     further language adds a little over 1 GB, plus about 10 GB if it needs another voice model.
   - **Narrator:** only for a language whose [narrator is made on your PC](#narrators-made-on-your-pc).
   - **Graphics card:** only when there are several NVIDIA cards, or none that is suitable.
   - **Phones on your home network:** adds a firewall rule; Windows asks for an administrator once.
   - **Start at login:** the server starts without a window, as an icon next to the clock.

   The downloads take from half an hour to hours. If a step fails, or you press **Stop**, open the
   installer again: what is done is kept. `setup-log.txt` in the server's folder has the details.
3. Leave **Start the server now** ticked, then [connect the phone](#connect-this-phone).

To start it later: Start menu, **Lùccica server**.

**From a clone**, with git, Python 3.12 and ffmpeg installed (`-ModelsDir` is optional):

```powershell
git clone https://github.com/alessandrobelli/luccica-server
cd luccica-server
powershell -ExecutionPolicy Bypass -File install\install-windows.ps1 -RaccontamiHome D:\raccontami -ModelsDir E:\raccontami-models
```

**Scripted**, with the `.exe`: `Luccica-Server-Setup.exe /SILENT /DIR="D:\raccontami" /MODELSDIR="E:\raccontami-models"`.

### Linux

```bash
git clone https://github.com/alessandrobelli/luccica-server && cd luccica-server
RACCONTAMI_HOME=/srv/raccontami ./install/install-linux.sh --service
```

- `--service` installs a systemd service that starts at boot and restarts after a crash. Without it,
  start the server with `/srv/raccontami/start-server.sh`.
- `RACCONTAMI_MODELS=/big/disk/raccontami-models` in front puts the models elsewhere.
- `/srv/raccontami/readers.sh pair` shows what the app asks for: the address, the token, the code and a QR
  code, drawn in the terminal. It works over SSH, also while the server is stopped.
- `--help` lists every option.

### Without a graphics card

For a small rented computer or an old PC with Linux:

```bash
RACCONTAMI_HOME=/srv/raccontami ./install/install-linux.sh --cpu --headless --service
```

- `--cpu` installs about 6 GB instead of 35. The server syncs audiobooks on the processor, which is much slower,
  and keeps the library, reading positions, notes and groups. It does not narrate.
- `--with-voices` adds the narrator voices (30 GB more). Without a graphics card they are very slow, so it is
  only worth trying on a fast computer. New voices cannot be designed from the app there: it takes too long.
- `--skip-models` downloads no model until a sync needs it: for a server that only keeps your books.

### Without a screen

On Linux a server started without a display, or where nobody can type (a service, a container), opens no window
and no browser. `--headless`, or `RACCONTAMI_HEADLESS=1` in `settings.txt`, asks for it always; on Windows it is
the only way to have it.

- The token is not written to the log: a log gets shared when asking for help. `readers.sh pair` shows it.
- Phones that are not on the server's own network need an address the server cannot find out by itself. Give it
  with `--public-url https://203.0.113.10:8765`, or `RACCONTAMI_PUBLIC_URL` in `settings.txt`: `https://`, a name
  or address, and the port if there is one, without a path. The pairing code and the server's page then show it.

### Where the models are

A models folder chosen when installing is kept in `settings.txt` as `RACCONTAMI_MODELS`. To move the
models, stop the server, move the folder and change that line.

With no folder chosen, a set `HF_HOME` keeps the Hugging Face models (nearly all of the 20 GB). A server
from before 0.3.1 with both set has them in `HF_HOME`: move its `hub` folder into `<models folder>\hf`
to avoid downloading them again.

### Rented computer (Docker)

With an NVIDIA card:

```bash
docker build -f docker/Dockerfile -t raccontami-server .
docker run --gpus all -p 8765:8765 -v raccontami-data:/data raccontami-server
```

Without one (a slow sync, no narration, as [above](#without-a-graphics-card)):

```bash
docker build -f docker/Dockerfile.cpu -t raccontami-server-cpu .
docker run -p 8765:8765 -v raccontami-data:/data raccontami-server-cpu
```

Then `docker exec -it <container> readers pair` shows the address, the token and the pairing code.

- Pick a GPU with 16–24 GB. A 4090-class one narrates a 10-hour book in about 3.5–4 hours.
- The first start downloads ~20 GB before the server answers, or ~3 GB without a card. `docker logs -f <container>`
  shows the download. `-e RACCONTAMI_SKIP_MODELS=1` leaves it for when a job needs it.
- In a container the server only knows the container's own address: give the one phones use with
  `-e RACCONTAMI_PUBLIC_URL=https://100.x.y.z:8765`.
- **Mount a persistent volume on `/data`**: without it, every restart downloads the models again and
  the app has to be paired again.

**Keep port 8765 off the open internet.** Reach the server in one of two ways:

- **[Tailscale](https://tailscale.com)** on the server and the phone: use the server's Tailscale
  address in the app (`https://100.x.y.z:8765`) and pair as at home.
- **An HTTPS proxy** with a certificate everybody knows: see [below](#an-address-without-the-warning).

### Phone models (optional)

Only for a phone that can reach this computer but not GitHub, where the app normally gets its speech
models. Making them takes a few minutes, a few GB of memory and about 400 MB of disk. The app refuses
a copy that differs from the published one, which can happen when library versions differ.

- **Windows, from a clone:** add `-PhoneModels` to the install command.
- **Windows, after the `.exe`**, in PowerShell (for another folder, change both paths and first set
  `$env:RACCONTAMI_HOME` to it):
  ```powershell
  & "$env:USERPROFILE\raccontami\env\Scripts\python.exe" "$env:USERPROFILE\raccontami\raccontami-server\tools\export_phone_model.py" facebook/wav2vec2-base-960h
  ```
  Then again with `jonatasgrosman/wav2vec2-large-xlsr-53-italian` at the end.
- **Linux:** add `--phone-models` to the install command.
- **Docker:** add `-e RACCONTAMI_PHONE_MODELS=1` to `docker run`.

## Connect this phone

This is the app's button **2 · Connect this phone**. Keep the server running and the phone on the same
Wi-Fi. The server's window shows the three things the app asks for; without a window, open **Connect
the phone** from the icon next to the clock.

![The Connect the phone window: address, token and code, each with a Copy button, and a QR code to scan](docs/img/connect.png)

The window also shows a QR code (server 0.7.0 or later). In the app (0.5.0 or later), tap **Scan the code** at
the top of **Settings → Server** and point the phone at the code: the address, token and certificate are filled
in and tested in one go. The code holds the token, so do not share a photo of the window. To type the values
instead:

1. In the app, open **Settings → Server**.
2. Tap **Search local network**, then your server. Not found? Type the **Address**, like
   `https://192.168.1.20:8765`.
3. The app shows a code of twenty digits, like `0458 4939 0331 2265 6608`. Compare it with the server's
   **Code**. The same: tap **It is the same**. Different: do not continue, something between the phone
   and the computer is pretending to be the server. (With a typed address, this comes after step 4.)
4. Enter the **Token** and tap **Test and save**. The app answers *Connected to* and the server's name.

The server's name can be changed under **Name** on the same page, or for every phone with
`RACCONTAMI_NAME`.

**No window?** On a server without a screen, `readers.sh pair` (Linux) or `docker exec -it <container> readers pair`
shows the same three things and the QR code.

## Day to day

### The page

![The server's page: what it is working on, with a button to put it on hold](docs/img/page.jpg)

Open the server's address in a browser (`https://localhost:8765/` on the same computer) and enter the
token once. The browser warns about the certificate, which is the server's own: see
[The certificate warning](#the-certificate-warning). The page is in English, Italian or Turkish. Each job can be:

- **put on hold:** a narration stops within seconds and keeps every finished piece. A running sync
  can't be held; it ends by itself, usually within minutes;
- **continued** or **deleted**.

It also lists **Notes** kept for your other devices, with a **Delete** button for each book.

### Window, icon or console (Windows)

- **Window** (Start menu, **Lùccica server**): shows how to connect the phone and what happens.
  Closing it only hides it.
- **Icon next to the clock** (maybe behind the small arrow there): its colour says working, on hold or idle. A click opens the window; the
  menu also puts everything on hold, continues it, and stops the server. Started at login, the server
  shows only this.
- **Console** (Start menu, **Lùccica server (console)**, or `start-server.bat`): closing it stops
  the server.

Only one server runs on a data folder.

### After a restart

A narration goes on from the last finished paragraph. Who continues it depends on how the server starts:

| Started | Unfinished work |
|---|---|
| In a console | The server asks about each job. With no answer within a minute (`RACCONTAMI_ASK_SECONDS`), work that was running continues; nothing is deleted |
| With its window, or at login | It waits on hold: continue it from the icon or the page |
| As a service, or in Docker | It continues by itself |

### Sleep

Windows does not go to sleep by itself while a job runs (`RACCONTAMI_KEEP_AWAKE=0` switches this off).
Closing a laptop's lid still does; the narration continues when it wakes.

To have the PC turn off when a book is ready (Windows), tick **Turn off the PC when this book finishes** on the
book's card on the page. It turns off only if the book succeeds, unless you also tick **Turn off in case of
failure too**, and only once nothing else is running or waiting. Putting the book on hold or deleting it cancels
the choice. The page then counts 60 seconds, with a button to cancel, before the PC turns off. Programs are not
closed by force: one with unsaved work keeps the PC on and Windows asks what to do. After a restart of the
server, a book put on hold at the start loses the choice.

### Using the computer while it works

**Graphics card** on the page sets how much of the card the work may take: **Full speed**, **Half** or
**A quarter**. It applies at once, until the server stops; `RACCONTAMI_GPU_SHARE` sets it at each start.
At half, the work takes about twice as long. Graphics memory stays in use: for a game that needs it
all, use **Put everything on hold**.

### Listening before the end

A long narration is published in growing parts (a quarter of the book or 10 minutes, then doubling),
so listening can start within minutes.

### Disk space

A finished sync keeps the audiobook. A narration keeps about 30 MB per hour, and needs about 200–350 MB
per hour while it is made. The phone has its own copy once it has downloaded a story, so you can delete
a book on the page, under **Books on this computer**, which lists them with the space each takes, largest
first. A book that is also in the library (`RACCONTAMI_LIBRARY`) is listed once, and deleting it deletes both
copies: its audio is one file for both.

### Updating

**Check for a newer version** on the page asks GitHub. To update, stop the server, then:

- **Windows:** download the [installer](#windows) again and open it.
- **From a clone, or on Linux:** `git pull`, then run the install script again.

Settings, token, certificate, jobs and narrators are kept. An install from before the rename ("Raccontami
server") becomes **Lùccica server** in the Start menu and in Windows' installed apps; its folder and its
firewall rule ("Raccontami 8765") keep the old name. A new install uses them too: the default folder is still
`%USERPROFILE%\raccontami`. The release still has the installer under its old name too,
`Raccontami-Server-Setup.exe`: the same file. Everything that keeps the old name is listed in
[docs/api.md](docs/api.md#names-after-the-rename).

### Removing it

- **Windows:** **Settings → Apps → Installed apps → Lùccica server → Uninstall**. It asks before
  deleting the models and the data; keep the data to reinstall later without pairing again.
- **Installed with a script:** stop the server, then delete the home folder, the clone and the models
  folder (`RACCONTAMI_MODELS` in `settings.txt`). On Windows, also delete the shortcut in
  `shell:startup` and the inbound firewall rule "Raccontami 8765".

## Several readers

Everybody in the house can use the same server with a token of their own. Each has their own library, reading
positions, notes and groups. The voices, the languages and the queue of work are shared.

You, who installed the server, are its first reader: your token, stories and positions stay as they are. Add
somebody on the server's page, under **Readers**, with your own token: type a name, press **Add**, open **Connect a
phone** and let them scan the QR code. There you can also rename a reader, give them a **New token** (the old one
stops working at once: for a lost phone) or remove them. Tokens never change by themselves; after **New token**, a
reconnecting phone treats it as a fresh connection (it asks the library question again, and offline deletions queued
under the old token are not replayed).

The same from a terminal, also over SSH and while the server is stopped:

```bash
/srv/raccontami/readers.sh list
/srv/raccontami/readers.sh add Anna                   # shows Anna's token and QR code
/srv/raccontami/readers.sh pair Anna                  # shows them again; without a name, yours
/srv/raccontami/readers.sh rename anna "Anna B."
/srv/raccontami/readers.sh rotate anna                # a new token
/srv/raccontami/readers.sh remove anna --delete-data  # without --delete-data their files stay
```

`readers.sh` is made by the Linux installer. In Docker it is `docker exec -it <container> readers list`. On Windows,
in PowerShell (for another folder, change the paths and first set `$env:RACCONTAMI_HOME` to it):

```powershell
cd "$env:USERPROFILE\raccontami\raccontami-server"
& "$env:USERPROFILE\raccontami\env\Scripts\python.exe" -m raccontami_sync.readers list
```

- **Only the first reader** manages the server: readers, languages, how much of the graphics card the work takes,
  putting everything on hold, turning the PC off. The others see their own jobs and books, and can delete those.
- **Everybody can pause** a book they sent and continue it, unless somebody else on the server sent the same book, or
  you have set the PC to turn off after it: then it goes on. A pause ends when somebody else sends the book. What you
  explicitly put on hold, only you can continue; you can hold and continue everybody's work. A book held by no one
  (such as one held automatically on a hidden Windows start) can be continued from the phone by whichever reader who
  sent it taps Resume first.
- **Voices are shared** across every reader and are not restricted to the first reader for now: any reader can design
  voices, change a language's default voice, or delete a designed voice that no unfinished narration uses.
- **One reader per device.** Each device has one local shelf, so separate readers are meant for separate devices.
  Switching a device to another reader keeps the books, notes and shelf groups already on that device and shares them
  with the new reader; the app asks to confirm before switching.
- **Keeping a story on one device only** stops syncing its text, place and notes without removing the copy on the
  server. If you share that story again later, note deletions made in the meantime are synced to the server too.
- **You can see their work.** The first reader's page lists the jobs of everybody, with their titles, and the
  files are on your computer. Separate tokens keep the shelves apart; they do not hide a reader's books from the
  person who runs the server.
- **Removing a reader** leaves the jobs they sent, which you can delete on the page.
- Your own token does not change here: stop the server, delete `token.txt` in `server-data`, start it again and
  connect your phones again.

The readers are in `server-data/users.json` and `server-data/users/`: `users.json` holds their tokens, so keep it as
private as `token.txt`. On Linux and macOS the server makes both files readable only by the user it runs as.

## Your network

The link between the app and the server is encrypted. The server makes its own certificate, and the app
remembers the one it was paired with, by the code you compared.

### The certificate warning

A browser that opens the server's page says *Your connection is not private* or *Potential security risk*. That is
expected. A browser trusts a certificate when a public authority vouches for it, and authorities vouch for names on
the internet, not for a computer at home. The link is encrypted all the same: what the browser cannot tell is
**whose** computer is at the other end.

**On the server itself** (`https://localhost:8765/`), nothing is in between: go on with **Advanced → Proceed** (in
Firefox **Advanced → Accept the Risk and Continue**).

**From another device on your own network**, check once that it is your server:

1. On the server, show the certificate's `SHA-256`: `readers.sh pair` prints it, or the same command
   [on Windows or in Docker](#several-readers).
2. In the browser, click the warning beside the address, open the certificate and find its **SHA-256
   fingerprint** (for the certificate, not for the public key).
3. The same: go on. Different: stop, something between you and the server is pretending to be it. On a network you
   do not know, never go on without this check.

The **20-digit code** in the server's window is the same fingerprint made short for reading: its first 16
characters (letters and digits, without the colons), written as a decimal number with zeros in front up to 20 digits.
Browsers do not show it; the app does. To get it from what a browser shows, `3F:A0:F9:C2:32:19:51:60…` for example:
`python3 -c "print('%020d' % 0x3FA0F9C232195160)"` prints `04584939033122656608`.

**The app needs none of this.** It does not ask an authority: it remembers this one certificate (it *pins* it) after
you compared the code or scanned the QR code, and refuses any other. That is why there is no certificate to install
on the phone, and no authority of your own to set up.

### An address without the warning

Put a proxy with a certificate every browser knows in front of the server. The server then speaks plain HTTP, to the
proxy only. In `settings.txt`:

```
RACCONTAMI_TLS=0
RACCONTAMI_HOST=127.0.0.1
RACCONTAMI_PUBLIC_URL=https://books.example.com
```

`RACCONTAMI_HOST=127.0.0.1` lets only programs on the same computer reach the server. Then one of these:

- **[Caddy](https://caddyserver.com)**, with a domain name that points to the computer. It gets the certificate by
  itself. The `Caddyfile`:
  ```
  books.example.com {
      reverse_proxy 127.0.0.1:8765
  }
  ```
- **[Tailscale Serve](https://tailscale.com/kb/1312/serve)**, with no domain and nothing open to the internet:
  `tailscale serve --bg 8765`. It prints the address to write in `RACCONTAMI_PUBLIC_URL`, such as
  `https://my-pc.tail1234.ts.net`. Phones need Tailscale too.

In the app, type that address and the token. There is no code to compare and no QR code: the certificate is one the
phone already trusts, and the pairing code only carries the server's own.

With Docker, do not set `RACCONTAMI_HOST`: give the two others with `-e`, and publish the port to the computer only,
with `-p 127.0.0.1:8765:8765`.

### Also good to know

- **Plain HTTP** (`RACCONTAMI_TLS=0`): anyone on the network can read the token and the text. Use it
  only on a network you trust, or behind [an HTTPS proxy](#an-address-without-the-warning).
- **A new certificate** (the `tls-*.pem` files were deleted, or the data folder is new): the app refuses to connect
  until you pair it again, on purpose.
- **After an update from a version without the encrypted link:** run the installer again, then in the app
  search the network, or tap **Test and save**, and compare the code.
- **An app older than the encrypted link** cannot connect. Update it, or set `RACCONTAMI_TLS=0`.

## Privacy

Your books, audiobooks, narrations, reading positions, notes and shelf groups stay on your computer and the phones you pair
with it. Nothing is sent to the author or to any analytics service, and there are no accounts.

The server and its installer go on the internet only for these:

- **Installing and updating:** the Python packages (from [PyPI](https://pypi.org) and
  [download.pytorch.org](https://download.pytorch.org)), ffmpeg (from GitHub) and the models (from
  [Hugging Face](https://huggingface.co), and Whisper from OpenAI's download server).
- **Loading and adding models:** the Hugging Face library may ask whether a model has changed, and
  **Add** on the page downloads a language's model. Usage reports to Hugging Face are turned off.
- **Check for a newer version:** reads `version.json` from GitHub, only when you press it.

Each of these sites keeps its own logs (your IP address, the file asked for) under its own privacy
policy.

## Voices

| Language | Voice | Licence |
|---|---|---|
| Italian | [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2), cloned from `voices/voxcpm2_it_ref.wav` (made by VoxCPM2 itself, not a real person) | Apache 2.0 |
| English | VoxCPM2, cloned from `voices/voxcpm2_en_ref.wav` (made by VoxCPM2 itself, not a real person) | Apache 2.0 |
| English without VoxCPM2 | [Qwen3-TTS 1.7B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice), speaker *Aiden*, run with [faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/) | Apache 2.0 |

To change a voice, create `<home>/server-data/voices.json`:

```json
{
  "it": { "voice": "D:\\voices\\my_narrator.wav", "label": "My narrator" },
  "en": { "speaker": "ryan", "label": "Qwen3-TTS · Ryan" }
}
```

- `voice`: 10–15 s of one clear speaker, no music.
- `speaker`: aiden, dylan, eric, ono_anna, ryan, serena, sohee, uncle_fu or vivian.
- `model`: another model of the same family, by its Hugging Face id, for example the smaller
  `Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`. It must load with the same library (VoxCPM for
  Italian and English, faster-qwen3-tts for a `speaker`). Only the models in the table have been tried.

A new voice means new narrations; finished ones are kept.

## Languages

The server syncs and narrates only the languages chosen when installing:

| Language | Word timing | Voice | Tried on whole books |
|---|---|---|---|
| English | [facebook/wav2vec2-large-960h-lv60-self](https://huggingface.co/facebook/wav2vec2-large-960h-lv60-self) | VoxCPM2 (Qwen3-TTS without it) | yes |
| Italian | [jonatasgrosman/wav2vec2-large-xlsr-53-italian](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-italian) | VoxCPM2 (Qwen3-TTS without it) | yes |
| Spanish | [jonatasgrosman/wav2vec2-large-xlsr-53-spanish](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-spanish) | Qwen3-TTS | new |
| Turkish | [mpoyraz/wav2vec2-xls-r-300m-cv7-turkish](https://huggingface.co/mpoyraz/wav2vec2-xls-r-300m-cv7-turkish) (CC BY 4.0, by Muhammet Poyraz) | VoxCPM2 \* | new |
| German | [jonatasgrosman/wav2vec2-large-xlsr-53-german](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-german) | Qwen3-TTS | new |
| French | [jonatasgrosman/wav2vec2-large-xlsr-53-french](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-french) | Qwen3-TTS | new |
| Portuguese | [jonatasgrosman/wav2vec2-large-xlsr-53-portuguese](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-portuguese) | Qwen3-TTS | new |
| Russian | [jonatasgrosman/wav2vec2-large-xlsr-53-russian](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-russian) | Qwen3-TTS | new |
| Arabic | [jonatasgrosman/wav2vec2-large-xlsr-53-arabic](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-arabic) | VoxCPM2 \* | new |
| Danish | [Alvenir/wav2vec2-base-da-ft-nst](https://huggingface.co/Alvenir/wav2vec2-base-da-ft-nst) | VoxCPM2 \* | new |
| Dutch | [jonatasgrosman/wav2vec2-large-xlsr-53-dutch](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-dutch) | VoxCPM2 \* | new |
| Finnish | [Finnish-NLP/wav2vec2-xlsr-300m-finnish-lm](https://huggingface.co/Finnish-NLP/wav2vec2-xlsr-300m-finnish-lm) | VoxCPM2 \* | new |
| Greek | [lighteternal/wav2vec2-large-xlsr-53-greek](https://huggingface.co/lighteternal/wav2vec2-large-xlsr-53-greek) | VoxCPM2 \* | new |
| Hebrew | [imvladikon/wav2vec2-xls-r-300m-lm-hebrew](https://huggingface.co/imvladikon/wav2vec2-xls-r-300m-lm-hebrew) | VoxCPM2 \* | new |
| Hindi | [Harveenchadha/hindi_base_wav2vec2](https://huggingface.co/Harveenchadha/hindi_base_wav2vec2) | VoxCPM2 \* | new |
| Indonesian | [indonesian-nlp/wav2vec2-indonesian-javanese-sundanese](https://huggingface.co/indonesian-nlp/wav2vec2-indonesian-javanese-sundanese) | VoxCPM2 \* | new |
| Norwegian | [NbAiLab/nb-wav2vec2-300m-bokmaal](https://huggingface.co/NbAiLab/nb-wav2vec2-300m-bokmaal) | VoxCPM2 \* | new |
| Polish | [jonatasgrosman/wav2vec2-large-xlsr-53-polish](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-polish) | VoxCPM2 \* | new |
| Swahili | [Akashpb13/Swahili_xlsr](https://huggingface.co/Akashpb13/Swahili_xlsr) | VoxCPM2 \* | new |
| Swedish | [KBLab/wav2vec2-large-voxrex-swedish](https://huggingface.co/KBLab/wav2vec2-large-voxrex-swedish) (CC0) | VoxCPM2 \* | new |
| Tagalog | [Khalsuu/filipino-wav2vec2-l-xls-r-300m-official](https://huggingface.co/Khalsuu/filipino-wav2vec2-l-xls-r-300m-official) | VoxCPM2 \* | new |
| Vietnamese | [leduytan93/Fine-Tune-XLSR-Wav2Vec2-Speech2Text-Vietnamese](https://huggingface.co/leduytan93/Fine-Tune-XLSR-Wav2Vec2-Speech2Text-Vietnamese) | VoxCPM2 \* | new |

\* [Narrator made on your PC](#narrators-made-on-your-pc). All word-timing models are free for commercial
use (Apache 2.0 unless marked).

Chinese, Japanese, Korean and Thai are not offered yet, because they write no spaces between words.
Malay waits for a word-timing model that may be used commercially.

### Narrators made on your PC

VoxCPM2 copies its narrator from a short voice sample, and only English and Italian ship one. For the other
languages, describe the narrator ("a deep, slow storyteller", in any language) and VoxCPM2 designs the
voice, in a few minutes. It is kept in `server-data\narrators\`; the installer keeps it too, unless
**Replace the narrators already made** is ticked. Your own recording works too: see [Voices](#voices).

### Adding and removing languages

The languages installed here are the ones the phone app offers, also under **Voices for new stories**. To
add one, press **Add a language** in the server's window (or **Add or remove languages** in the menu of the
icon next to the clock): the server's page opens at **Languages**. There are two groups:

- **Add right here:** the language's voice is already on this computer. Press **Add** and wait.
- **Add with the installer:** the language needs another voice, about 10 GB. Stop the server, open
  [Luccica-Server-Setup.exe](https://github.com/alessandrobelli/luccica-server/releases/download/installer/Luccica-Server-Setup.exe)
  again, keep the same folder, tick the new language and leave the others ticked. The Linux install
  script installs both voices from the start, so there every language is in the first group.

**Remove**, next to an installed language, deletes its word-timing model and its narrator, and asks about a
voice model nothing else needs. Models in a Hugging Face folder that other programs share (`HF_HOME`) are kept.

**A language not in the list**, or another model for one that is: add a line to `settings.txt`, with the
language code at the end of the name.

```
RACCONTAMI_ALIGN_MODEL_FR=jonatasgrosman/wav2vec2-large-xlsr-53-french
```

The value is a Hugging Face name or a folder, of a CTC speech model that writes letters (see
[docs/phone-models.md](docs/phone-models.md)). With a model that does not fit, the server does not start
and names the wrong setting. The model is downloaded at the first sync and applies to audiobooks synced
from then on.

Older app versions send only English and Italian stories to the server, and sync others on the phone.

**Numbers** are spelled out when [num2words](https://pypi.org/project/num2words/) knows the language;
otherwise those words take their times from the words around them.

## Settings

(Turning the PC off after a book is not a setting: tick it on the book's card, see [Sleep](#sleep).)

Settings go in `settings.txt` in the home folder, one `NAME=value` per line, and are read when the server
starts. An environment variable (a service file, `docker run -e`) wins over the file. Don't edit the start
files: the installer rewrites them.

| Setting | Default | |
|---|---|---|
| `RACCONTAMI_NAME` | computer name | how the app names this server |
| `RACCONTAMI_LANGUAGES` | `en,it` | the installed [languages](#languages); set by the installer |
| `RACCONTAMI_GPU_SHARE` | 100 | [how much of the graphics card](#using-the-computer-while-it-works) the work may take, in %, from 10 to 100 |
| `RACCONTAMI_ONE_JOB` | off | `1`: syncs and narrations take turns, for GPUs under 12 GB (see below) |
| `RACCONTAMI_GPUS` | all | the NVIDIA card(s) to use, by their number in `nvidia-smi` (`1`) |
| `RACCONTAMI_TLS` | on | `0`: plain HTTP (see [Your network](#your-network)) |
| `RACCONTAMI_HOST`, `RACCONTAMI_PORT` | `0.0.0.0`, `8765` | where the server listens. The installer picks the next free port when 8765 is taken; if **Search local network** does not find it, type the address |
| `RACCONTAMI_TOKEN` | random, saved in `token.txt` | the app's password, of the [first reader](#several-readers): plain letters, digits and signs, or the server does not start |
| `RACCONTAMI_PUBLIC_URL` | the computer's address on its network | the address phones use from elsewhere, such as `https://books.example.com`: shown by the page, the window and the pairing code. One that does not fit stops the start, with the reason |
| `RACCONTAMI_HEADLESS` | found out on Linux | `1`: no window, icon or browser (see [Without a screen](#without-a-screen)); `0`: never so |
| `RACCONTAMI_DEVICE` | `auto` | what the models run on: `cuda` (NVIDIA), `mps` (Apple, not tried yet) or `cpu`; `auto` takes the first there is. Another word stops the start, with the reason |
| `RACCONTAMI_SKIP_NARRATION` | off | `1`: the server does not narrate, and the app is offered no voice |
| `RACCONTAMI_KEEP_AWAKE` | on | `0`: Windows may go to sleep while a job runs |
| `RACCONTAMI_TRAY` | on | `0`: no icon next to the clock |
| `RACCONTAMI_ASK_SECONDS` | 60 | how long a console start waits for an answer about unfinished work; 0 = for ever |
| `RACCONTAMI_PLAIN` | unset | `1`: plain lines in the console instead of the Windows 95 style |
| `RACCONTAMI_WHISPER_MODEL` | `turbo` | `small` or `medium` use less graphics memory; `large-v3` is a little more accurate and several times slower. Word times don't come from it, so turbo is enough |
| `RACCONTAMI_ALIGN_MODEL_<XX>` | English, Italian | the model that times the words of [language `XX`](#adding-and-removing-languages) |
| `RACCONTAMI_FIRST_PART_S` | 600 | maximum length of a narration's first part, in seconds |
| `RACCONTAMI_HOME` | `~/raccontami` | home folder for everything below (set where the server is started, not in the file) |
| `RACCONTAMI_DATA` | `<home>/server-data` | jobs, token, log, voices.json, and the [other readers](#several-readers) in `users.json` and `users/` |
| `RACCONTAMI_LIBRARY` | `<data>/library` | the copies of finished stories kept for your other phones (needs an app that sends them); `0`: keep none, for no reader. Those of the other readers are always in `<data>/users/` |
| `RACCONTAMI_MODELS` | `<home>/models` | [downloaded models](#where-the-models-are). When not set, a set `HF_HOME` or `TORCH_HOME` keeps theirs |
| `RACCONTAMI_ONNX` | `<home>/onnx` | phone models |
| `RACCONTAMI_TTS` | `<home>/tts` | voice environments `env-a` (VoxCPM2), `env-c` (Qwen3-TTS) |
| `RACCONTAMI_CACHE` | `<tts>/cache` | compiled voice kernels |

**Graphics memory:** Whisper turbo ~3 GB, wav2vec2 ~1.5 GB, VoxCPM2 ~6.5 GB, Qwen3-TTS ~5 GB. A sync and a
narration together take up to ~12 GB. Models leave the GPU after 10 idle minutes. With
`RACCONTAMI_ONE_JOB=1`, an audiobook sent during a narration waits until it ends, which can be hours.

## Troubleshooting

| You see | What to do |
|---|---|
| *Windows protected your PC* | See [Windows](#windows), step 1 |
| The setup window stops with an error | It names the step, often the connection or a full drive. Details are in `setup-log.txt`. Open the installer again: it continues from there |
| The app can't reach the server | Open the server's address in the phone's browser, with `https://` (`http://` with `RACCONTAMI_TLS=0`). A [certificate warning](#the-certificate-warning) is expected and means the server is reachable. No answer: the server is not running, the address or network is wrong, or the firewall blocks it (next line) |
| The page opens on the computer but not on the phone (Windows) | The firewall. Run the installer again and allow phones on your network (from a clone: run the `New-NetFirewallRule` line it prints, as administrator). Then, in *Windows Defender Firewall with Advanced Security → Inbound Rules*, delete any blocking rules named Python |
| "The server refused the token" | Copy the token again from the server's window and tap **Test and save**. It changes when `token.txt` is deleted, or with `RACCONTAMI_TOKEN`; another reader's with **New token** on the page |
| "Only the first reader of this server can do this …" | The page or a program used another reader's token for something that is [the first reader's](#several-readers) |
| The Linux log does not show the token | On purpose: `readers.sh pair` shows it, or `docker exec -it <container> readers pair` |
| "Server error 404: The server no longer has this story …" (before 0.3.0: "… unknown job") | The job was deleted, or the server uses another data folder. **Retry** in the app sends the story again |
| The first narration of a language "prepares the voice" for 3–4 min | VoxCPM2 is compiling. Later starts take under a minute |
| Narration below 1× real time | The GPU is busy, or on Windows `triton-windows` is missing in `tts\env-a`: run the installer again |
| A narration failed | The page gives known causes; the full story is in `<home>/server-data/jobs/<id>/narrate.log`. **Continue** on the page, or Retry in the app, keeps finished paragraphs |
| `property 'upsample' ... has no setter` | Wrong transformers in `env-c`: `pip install transformers==5.15.1` |
| Where the logs are | `<home>/server-data/server.log`; started at login, also `window.log` beside it; as a Linux service, `journalctl -u raccontami` |

## How it works

- **Sync:** Whisper transcribes the audiobook, a matcher finds where the transcript and the book agree,
  and wav2vec2 CTC forced alignment times every word between those anchors.
- **Narrate:** a worker speaks one paragraph at a time, saves it and aligns it with its words. A
  paragraph that does not match the text is read again once. The result is AAC with the usual sync file.

There are three Python environments because the voices need conflicting library versions. The app's API is
in [docs/api.md](docs/api.md).

Every Windows install gets the same files:

- **Packages** come from lock files (`requirements-…-lock-windows.txt`), checked by hash
  (`pip --require-hashes`). Edit the `requirements*.txt`, which Linux and Docker install, then run
  `tools/lock_windows.py`. For packages that come only as source, the build tools are not checked.
- **Models** in the tables are fixed at a commit (`REVISIONS` in
  [raccontami_sync/languages.py](raccontami_sync/languages.py)). Models you choose yourself, and the
  phone models, follow their repository.
- **PyTorch already installed** by an older installer is kept as it is, unchecked.

## Licence

Apache 2.0, see [LICENSE](LICENSE). The models are downloaded from their authors under their own
licences, all free for commercial use: Whisper (MIT), wav2vec2 aligners (Apache 2.0; the Turkish
one, by Muhammet Poyraz, CC BY 4.0), VoxCPM2 (Apache 2.0), Qwen3-TTS (Apache 2.0).

## Code signing policy

The Windows installer is not signed: the project has no code-signing certificate yet. That is why
Windows shows *Windows protected your PC* when it is opened (click **More info**, then **Run
anyway**).

The installer is built from this repository's source by GitHub Actions
([.github/workflows/installer.yml](.github/workflows/installer.yml)), not on a personal computer. To
check that your download is that build, compare its SHA-256 with `SHA256.txt` on the
[release page](https://github.com/alessandrobelli/luccica-server/releases/tag/installer). In
PowerShell, in your downloads folder:

```powershell
Get-FileHash .\Luccica-Server-Setup.exe
```

If the installer is signed later, only that GitHub build will be signed, and each release only after
a person approves it.

- Committers and reviewers: [Alessandro Belli](https://github.com/alessandrobelli)
- Approvers: [Alessandro Belli](https://github.com/alessandrobelli)

Privacy: see [Privacy](#privacy). This program does not send any information to other networked
systems unless the user asks it to, or as described there.
