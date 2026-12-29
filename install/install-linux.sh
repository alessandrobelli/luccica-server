#!/usr/bin/env bash
# Installs the Lùccica server (the Raccontami server before) on Linux, with an NVIDIA GPU or, with --cpu, without
# one. Safe to run again: whatever is already installed is kept, only what is missing is added.
#
#   RACCONTAMI_HOME=/srv/raccontami ./install/install-linux.sh [options]      (--help lists them)
#
# The models (about 20 GB, 3 GB with --cpu) go to $RACCONTAMI_HOME/models, or to RACCONTAMI_MODELS=/big/disk/models
# given the same way; a folder chosen so is kept in settings.txt, and a later run uses the one written there.
#
# --skip-phone-models, the usual now, is still accepted (README, "Phone models").
#
# Needs: python3.12 with venv, ffmpeg and, without --cpu, an NVIDIA driver for CUDA 12.8 (570+).
set -euo pipefail
usage() {
  cat <<'EOS'
Installs the Lùccica server on Linux. Safe to run again.

  ./install/install-linux.sh [options]

  --cpu               for a computer without an NVIDIA card, such as a small rented server: syncs on the processor
                      (slowly), keeps the library, positions, notes and groups, and does not narrate. About 6 GB.
  --with-voices       with --cpu: also install the narrator voices (30 GB more, and very slow without a card)
  --headless          no window, no browser: for a computer without a screen (it is found out by itself too)
  --public-url URL    the address phones use from outside this network, such as https://books.example.com or
                      https://203.0.113.10:8765
  --service           write and start a systemd service (asks for sudo)
  --skip-models       do not download the models now: each is downloaded when it is first needed
  --phone-models      also build the phone models here (the app downloads them from GitHub)
  --help              this text

RACCONTAMI_HOME=/srv/raccontami chooses the folder (default ~/raccontami), RACCONTAMI_MODELS=/big/disk/models
the models' folder. --cpu, --headless and --public-url are kept in settings.txt there.
EOS
}
REPO="$(cd "$(dirname "$0")/.." && pwd)"
H="${RACCONTAMI_HOME:-$HOME/raccontami}"
SKIP_MODELS=0; PHONE=0; SERVICE=0; CPU=0; VOICES=0; HEADLESS=0; PUBLIC_URL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-models) SKIP_MODELS=1;; --phone-models) PHONE=1;; --skip-phone-models) PHONE=0;; --service) SERVICE=1;;
    --cpu) CPU=1;; --with-voices) VOICES=1;; --headless) HEADLESS=1;;
    --public-url) [ $# -ge 2 ] || { echo "--public-url needs an address" >&2; exit 2; }; PUBLIC_URL="$2"; shift;;
    --public-url=*) PUBLIC_URL="${1#*=}"; [ -n "$PUBLIC_URL" ] || { echo "--public-url needs an address" >&2; exit 2; };;
    -h|--help) usage; exit 0;;
    *) echo "unknown option $1 (--help lists them)" >&2; exit 2;;
  esac
  shift
done
PUBLIC_URL="${PUBLIC_URL%/}"
# as the server checks it (raccontami_sync/address.py): found now, not at its start
url_fits() (  # the whole value, not one of its lines; in a subshell, for the letters of ASCII only
  LC_ALL=C
  [[ "$1" =~ ^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:([0-9]{1,5}))?$ ]] || exit 1
  port="${BASH_REMATCH[3]:-443}"
  [ "${#1}" -le 200 ] && [[ "$1" != *..* ]] && ((10#$port > 0 && 10#$port < 65536))
)
if [ -n "$PUBLIC_URL" ] && ! url_fits "$PUBLIC_URL"; then
  echo "--public-url $PUBLIC_URL: write https:// or http://, the name or address, and the port if there is one, such as https://books.example.com" >&2
  exit 2
fi
step() { printf '\n== %s\n' "$1"; }
fail() { printf '\n%s\n' "$1" >&2; exit 1; }

mkdir -p "$H"
H="$(realpath -m "$H")"
SETTINGS="$H/settings.txt"
setting() {  # what settings.txt says for the name $1, read as the server reads it, or nothing
  [ -f "$SETTINGS" ] || return 0
  sed -n -E "s/^[[:space:]]*$1[[:space:]]*=(.*)\$/\1/p" "$SETTINGS" |
    sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//; s/^"+//; s/"+$//' | grep -v '^$' | tail -n 1 || true
}
keep_setting() {  # name value note: written to settings.txt, in place of the line that is there
  if grep -Eq "^[[:space:]]*$1[[:space:]]*=" "$SETTINGS"; then
    sed -i -E "s|^[[:space:]]*$1[[:space:]]*=.*\$|$1=$2|" "$SETTINGS"
  else
    printf '\n# %s\n%s=%s\n' "$3" "$1" "$2" >> "$SETTINGS"
  fi
}
# a server set to the processor stays so when this runs again without --cpu, and keeps narrating if it did
if [ "$(setting RACCONTAMI_DEVICE)" = cpu ]; then CPU=1; [ "$(setting RACCONTAMI_SKIP_NARRATION)" = 1 ] || VOICES=1; fi
[ "$CPU" = 1 ] || VOICES=1
if [ "$CPU" = 1 ]; then TORCH_INDEX=https://download.pytorch.org/whl/cpu; else TORCH_INDEX=https://download.pytorch.org/whl/cu128; fi
if [ "$VOICES" = 1 ]; then ALL_GB=35; ENVS_GB=15; MODELS_GB=20; else ALL_GB=6; ENVS_GB=3; MODELS_GB=3; fi

step "Checking the computer"
command -v python3.12 >/dev/null || fail "python3.12 not found (e.g. apt install python3.12 python3.12-venv)."
command -v ffmpeg >/dev/null || fail "ffmpeg not found (e.g. apt install ffmpeg)."
if [ "$CPU" = 1 ]; then
  echo "without a graphics card (--cpu)"
else
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || fail "No NVIDIA GPU found (nvidia-smi)."
  # the voices need CUDA 12.8, which drivers before 570 do not have: found now, not after 35 GB of downloads
  driver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -n 1 | cut -d. -f1)"
  case "$driver" in ''|*[!0-9]*) driver=0;; esac
  [ "$driver" -eq 0 ] || [ "$driver" -ge 570 ] || fail "The NVIDIA driver is version $driver; the server needs 570 or newer."
fi

# the folder the models download into must be the one the server reads, so settings.txt wins: the
# installer does not change a line that is already there
named="$(setting RACCONTAMI_MODELS)"
if [ -n "$named" ]; then
  M="$named"
  if [ -n "${RACCONTAMI_MODELS:-}" ] && [ "$(realpath -m "$RACCONTAMI_MODELS")" != "$(realpath -m "$named")" ]; then
    echo "settings.txt already puts the models in $named, so they stay there. To move them, stop the server, move the folder and change RACCONTAMI_MODELS in settings.txt."
  fi
elif [ -n "${RACCONTAMI_MODELS:-}" ]; then
  M="$(realpath -m "$RACCONTAMI_MODELS")"
else
  M="$H/models"
fi
mkdir -p "$M"
echo "Home folder: $H"
echo "Models:      $M"
# a chosen folder holds every model, as the server does (raccontami_sync/paths.py, model_homes); without
# one, a HF_HOME set here keeps the Hugging Face models, nearly all of what is downloaded
chosen=0
{ [ -n "$named" ] || [ "$(realpath -m "$M")" != "$H/models" ]; } && chosen=1
[ -z "${HF_HOME:-}" ] || [ "$chosen" = 1 ] || echo "             (the Hugging Face models go to $HF_HOME instead: HF_HOME is set here)"
if [ "$(realpath -m "$M")" != "$H/models" ] && [ -n "$(ls -A "$H/models" 2>/dev/null)" ]; then
  echo "The models already in $H/models stay there and are not used: delete that folder to free its space."
fi
if [ ! -x "$H/env/bin/python" ]; then
  existing() { p="$1"; while [ ! -e "$p" ]; do p="$(dirname "$p")"; done; echo "$p"; }
  free_gb() { df -Pk "$1" | awk 'NR==2 {print int($4 / 1048576)}'; }
  device() { df -P "$1" | awk 'NR==2 {print $1}'; }
  if [ -n "${HF_HOME:-}" ] && [ "$chosen" = 0 ]; then hf="$(existing "$HF_HOME")"; else hf="$M"; fi
  if [ "$(device "$H")" = "$(device "$hf")" ]; then
    [ "$(free_gb "$H")" -ge "$ALL_GB" ] || fail "A new install needs about $ALL_GB GB ($ENVS_GB GB of Python environments, $MODELS_GB GB of models) on the drive of $H and it has $(free_gb "$H") GB free. Free some space, or choose other folders with RACCONTAMI_HOME and RACCONTAMI_MODELS."
  else
    [ "$(free_gb "$H")" -ge "$ENVS_GB" ] || fail "The Python environments need about $ENVS_GB GB on the drive of $H and it has $(free_gb "$H") GB free. Free some space, or set RACCONTAMI_HOME to another drive."
    [ "$(free_gb "$hf")" -ge "$MODELS_GB" ] || fail "The models need about $MODELS_GB GB on the drive of $hf and it has $(free_gb "$hf") GB free. Free some space, or set RACCONTAMI_MODELS to another drive."
  fi
  printf '\nThis installs into %s, with the models in %s, and downloads about %s GB.\nIt can be stopped and run again: what is already there is kept.\n' "$H" "$M" "$ALL_GB"
fi
mkdir -p "$H"/{server-data,onnx,tts}
export PIP_DISABLE_PIP_VERSION_CHECK=1 RACCONTAMI_HOME="$H"
# the model download and the phone models do not read settings.txt: they are told the folder only when one
# was chosen, so that without one they follow a HF_HOME set here, as the server does
if [ "$chosen" = 1 ]; then export RACCONTAMI_MODELS="$M"; else unset RACCONTAMI_MODELS; fi

# the settings file is written before anything downloads, so a run stopped halfway and started again
# finds the models folder it chose
if [ ! -f "$SETTINGS" ]; then
  cat > "$SETTINGS" <<'EOS'
# Settings of the Lùccica server: one per line, NAME=value. Lines starting with # are notes.
# The installer writes here only what it is given: the models folder, --cpu, --headless and --public-url.
# The README lists every setting.
# The server reads it when it starts: restart the server after a change.

# How the app names this server
# RACCONTAMI_NAME=My server

# Plain HTTP instead of the encrypted link (behind a proxy, or for an older app)
# RACCONTAMI_TLS=0

# GPU under 12 GB: run syncs and narrations one at a time
# RACCONTAMI_ONE_JOB=1
EOS
  # settings written into a start file made by an earlier version move here, so they are not lost
  if [ -f "$H/start-server.sh" ] && grep -Eq '^export RACCONTAMI_(NAME|TLS|ONE_JOB)=' "$H/start-server.sh"; then
    { echo; echo "# Kept from the earlier start file"
      grep -E '^export RACCONTAMI_(NAME|TLS|ONE_JOB)=' "$H/start-server.sh" | sed -e 's/^export //' -e 's/"//g'; } >> "$SETTINGS"
    echo "settings kept from the earlier start file"
  fi
fi
if [ "$(realpath -m "$M")" != "$H/models" ] && [ -z "$(setting RACCONTAMI_MODELS)" ]; then
  printf '\n# Where the models are, chosen when installing. To move them: stop the server, move the folder, change this line.\nRACCONTAMI_MODELS=%s\n' "$M" >> "$SETTINGS"
fi
if [ "$CPU" = 1 ]; then
  keep_setting RACCONTAMI_DEVICE cpu "No graphics card: everything runs on the processor (--cpu)."
  keep_setting RACCONTAMI_SKIP_NARRATION "$((1 - VOICES))" "1: this server does not narrate (--cpu without --with-voices)."
  if [ "$VOICES" = 0 ]; then export RACCONTAMI_SKIP_NARRATION=1; fi  # the model download below does not read settings.txt
fi
[ "$HEADLESS" = 0 ] || keep_setting RACCONTAMI_HEADLESS 1 "No window and no browser (--headless)."
[ -z "$PUBLIC_URL" ] || keep_setting RACCONTAMI_PUBLIC_URL "$PUBLIC_URL" "The address phones use from outside this network (--public-url)."

ensure_env() {  # dir requirements label
  step "Python environment: $3 ($1)"
  [ -x "$1/bin/python" ] || python3.12 -m venv "$1"
  if [ "$CPU" = 1 ]; then
    if "$1/bin/python" -c "import torch,sys; sys.exit(0 if torch.__version__.startswith('2.11') else 1)" 2>/dev/null; then
      echo "PyTorch: already there"
    else
      echo "installing PyTorch for the processor (about 200 MB)..."
      "$1/bin/pip" install torch==2.11.0 torchaudio==2.11.0 --index-url "$TORCH_INDEX"
    fi
  elif "$1/bin/python" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() and torch.__version__.startswith('2.11') else 1)" 2>/dev/null; then
    echo "PyTorch with CUDA: already there"
  else
    echo "installing PyTorch with CUDA (about 3 GB)..."
    "$1/bin/pip" install torch==2.11.0 torchaudio==2.11.0 --index-url "$TORCH_INDEX"
  fi
  echo "installing the other packages (a few minutes, nothing is shown meanwhile)..."
  "$1/bin/pip" install -q -r "$REPO/$2"
  echo ok
}
ensure_env "$H/env" requirements.txt "server"
if [ "$VOICES" = 1 ]; then
  ensure_env "$H/tts/env-a" requirements-voxcpm.txt "Italian voice (VoxCPM2)"
  ensure_env "$H/tts/env-c" requirements-qwen.txt "English voice (Qwen3-TTS)"
else
  printf '\nThe narrator voices are left out: this server syncs and keeps the library. --with-voices adds them.\n'
fi

if [ "$SKIP_MODELS" = 0 ]; then
  step "Downloading the models (about $MODELS_GB GB the first time)"
  "$H/env/bin/python" "$REPO/tools/prefetch.py"
fi
if [ "$PHONE" = 0 ]; then
  printf '\nPhone models: not built here. The app downloads them from GitHub; --phone-models builds them here too.\n'
else
  step "Phone models (a second source for the app, which downloads them from GitHub first)"
  for m in facebook/wav2vec2-base-960h jonatasgrosman/wav2vec2-large-xlsr-53-italian; do
    n="${m##*/}"
    if [ -f "$H/onnx/$n.int8.onnx" ]; then echo "$n: already there"; else "$H/env/bin/python" "$REPO/tools/export_phone_model.py" "$m" "$H/onnx"; fi
  done
fi

step "Settings and start script"
echo "$SETTINGS"
cat > "$H/readers.sh" <<EOS
#!/usr/bin/env bash
# The readers of the Lùccica server: ./readers.sh pair shows what the app asks for, ./readers.sh add NAME gives
# somebody a token of their own, ./readers.sh --help the rest. Made by install-linux.sh.
export RACCONTAMI_HOME="$H" PYTHONIOENCODING=utf-8
cd "$REPO"
exec "$H/env/bin/python" -m raccontami_sync.readers "\$@"
EOS
chmod +x "$H/readers.sh"
echo "$H/readers.sh"
cat > "$H/start-server.sh" <<EOS
#!/usr/bin/env bash
# Starts the Lùccica server (port 8765). Made by install-linux.sh, which writes it anew at every
# run: settings go in settings.txt beside this file, not here.
export RACCONTAMI_HOME="$H" PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1
cd "$REPO"
exec "$H/env/bin/python" -m raccontami_sync.serve
EOS
chmod +x "$H/start-server.sh"
echo "$H/start-server.sh"

if [ "$SERVICE" = 1 ]; then
  step "systemd service"
  sudo tee /etc/systemd/system/raccontami.service >/dev/null <<EOS
[Unit]
Description=Lùccica server
After=network-online.target

[Service]
User=$(id -un)
ExecStart=$H/start-server.sh
Restart=always
Nice=10

[Install]
WantedBy=multi-user.target
EOS
  sudo systemctl daemon-reload && sudo systemctl enable --now raccontami
  echo "running: journalctl -u raccontami -f shows its log (without the token)"
fi

step "Done"
echo "Start the server: $H/start-server.sh"
echo "Connect a phone:  $H/readers.sh pair  (the address, the token, the code and a QR code; add NAME for somebody else)"
echo "Settings:         $H/settings.txt"
