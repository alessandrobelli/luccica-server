"""Starts the server:  python -m raccontami_sync.serve

Encrypted by default, with the server's own certificate (see tls.py), on the same port as before.
Settings, in <home>/settings.txt (see settings.py) or as environment variables:
  RACCONTAMI_TLS=0     plain HTTP: behind a proxy that does the encryption (Caddy, tailscale serve),
                       or for an app that is older than the encrypted link
  RACCONTAMI_HOST      address to listen on (default 0.0.0.0, every network of this computer)
  RACCONTAMI_PORT      port (default 8765)
  RACCONTAMI_HEADLESS=1       no window, no icon (headless.py); by itself where there is no desktop
  RACCONTAMI_PUBLIC_URL       the address phones use from outside this network (address.py)
"""

from __future__ import annotations

import atexit
import os
import sys

OFF = ("0", "off", "no", "false")
current = None  # the server that main() runs (httpserver.Server); it stays set while the program ends
_asked = False  # request_exit() was called


def options(env=os.environ) -> dict:
    """What uvicorn is started with; TLS files are added by main() when the link is encrypted."""
    return {"host": env.get("RACCONTAMI_HOST", "0.0.0.0"), "port": int(env.get("RACCONTAMI_PORT", "8765")),
            "access_log": False, "log_level": "warning",
            "timeout_graceful_shutdown": 2}  # seconds an answer under way gets to finish when the server stops


def request_exit() -> bool:
    """Asks the server that main() runs to stop, from any thread. False when there is none: it was started by the
    uvicorn command itself, which only listens to a signal."""
    global _asked
    if current is None:
        return False
    _asked = True
    current.should_exit = True
    return True


def _end_here() -> None:
    """The very end of a server that was asked to stop: everything has been closed, and only Python taking itself
    apart is left. A library that hangs in that (the graphics card's) could not be helped any more, since Python no
    longer runs other threads then, app.py's last resort included. So it is left out."""
    if _asked:
        for out in (sys.stdout, sys.stderr):
            try:
                out.flush()
            except (AttributeError, OSError, ValueError):  # no window, or closed already
                pass
        os._exit(0)


def wants_tls(env=os.environ) -> bool:
    return env.get("RACCONTAMI_TLS", "1").strip().lower() not in OFF


def quiet_drops(loop, context) -> None:
    """Keeps one harmless error out of the server's window (Windows).

    A phone that only looks at the server's certificate (the app's search of the network, pairing,
    a browser at the certificate warning) hangs up without a goodbye. Python on Windows then prints
    "Exception in callback _ProactorBasePipeTransport._call_connection_lost" with a traceback and
    "ConnectionResetError: [WinError 10054]" for each one: nothing is wrong, the connection is
    already gone, and the lines look like a crash. Only that case is dropped; everything else is
    shown as before."""
    gone = isinstance(context.get("exception"), (ConnectionResetError, ConnectionAbortedError))
    if gone and "_call_connection_lost" in str(context.get("message", "")):
        return
    loop.default_exception_handler(context)


def use_own_tools(env=None, is_packaged=None) -> str | None:
    """Puts the ffmpeg that the setup brought first on the PATH of this server and of what it starts, and
    returns that folder; None when there is none, and the computer's own ffmpeg is used as before. The .exe
    installer brings it to <home>/tools/ffmpeg/bin, a Windows app package's setup to <home>/packages/ffmpeg
    (install.py). Done here and not in a start file, so that it also holds for the start without a window."""
    from . import envs, settings

    env = os.environ if env is None else env
    is_packaged = envs.packaged() if is_packaged is None else is_packaged
    home = settings.home(env)
    folder = home / envs.PACKAGES / "ffmpeg" if is_packaged else home / "tools" / "ffmpeg" / "bin"
    if not folder.is_dir():
        return None
    env["PATH"] = str(folder) + os.pathsep + env.get("PATH", "")
    return str(folder)


def main() -> None:
    global current, _asked
    atexit.register(_end_here)  # before anything else registers something: the first one in is called last
    from . import address, device, headless, settings

    settings.load()  # before anything reads a setting: paths.py does when it is imported
    settings.use_gpus()  # before torch is imported: CUDA reads it once
    use_own_tools()
    from .paths import DATA
    from .readers import ReaderError, primary_token

    try:
        address.public_url()
        device.wanted()
        primary_token(os.environ, DATA)
    except (ValueError, ReaderError) as e:
        sys.exit(str(e))  # a typing mistake in the settings: a sentence, not a traceback
    no_desktop = headless.wanted()
    if not no_desktop:
        from . import serverwindow

        serverwindow.install()  # the Windows 95 window, in a real console; before uvicorn, so its messages pass through it
        from . import desktopwindow

        desktopwindow.install()  # without a console (background.py): the same look in a real window, shown when asked

    start = options()
    if wants_tls():
        from . import tls

        try:
            cert, key = tls.ensure_certificate(DATA)
            start.update(ssl_certfile=str(cert), ssl_keyfile=str(key))
            # app.py prints it in its start-up lines, to compare with the code the app shows;
            # the whole fingerprint goes into the pairing code that the windows show (pairing.py)
            fp = tls.fingerprint(cert)
            os.environ["RACCONTAMI_TLS_CODE"] = tls.digit_code(fp)
            os.environ["RACCONTAMI_TLS_PIN"] = fp
        except ImportError:
            # an install from before the encrypted link, updated without its new package
            print('          NOT ENCRYPTED: the "cryptography" package is missing. Run the installer again '
                  "(or: pip install cryptography), or set RACCONTAMI_TLS=0 to silence this.", flush=True)
    import uvicorn

    from .httpserver import Server

    # what uvicorn.run() does, with a server that also ends when a phone does not answer (httpserver.py)
    config = uvicorn.Config("raccontami_sync.app:app", **start)
    config.load()  # the app is imported here, before the loop runs
    current = Server(config)
    try:
        current.run()
    except KeyboardInterrupt:  # Ctrl+C in the window: uvicorn has stopped, and passes it on
        pass
    if not current.started:
        sys.exit(3)  # as uvicorn.run() does when the start failed; it has said why
    if no_desktop:  # stopped by a signal: the same quick end as when asked from the icon (_end_here)
        _asked = True


if __name__ == "__main__":
    # not this copy, which is called __main__: app.py asks the module of this name to stop (request_exit)
    from raccontami_sync import serve

    serve.main()
