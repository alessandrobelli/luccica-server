""""Turn off the PC when this book finishes" (Windows), chosen on the server's page for one job.

The computer is turned off when the chosen book has finished, or also when it has failed if that was asked
too, and only once nothing is running or waiting. Putting the chosen book on hold or deleting it cancels the
choice. The server itself waits SECONDS first, while the page says so and can cancel; then it asks Windows
with "shutdown /s /t 0". Not with a time: /t above 0 implies /f, which closes programs with unsaved work. So a
program with unsaved work can keep the computer on.

The choice is kept in the job's status.json, so it survives a restart. A start never turns the computer off:
the choice is forgotten before the command is given, and a finished book with nothing left to wait for loses
it at the start.

A job here is anything with state, power_off, power_off_on_fail and save().
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time

from . import unfinished

SECONDS = 60
WORK = ("queued", "running")


def available(platform=None) -> bool:
    return (sys.platform if platform is None else platform) == "win32"


def to_status(job) -> dict:
    """What status.json keeps of the choice: nothing for a job without it."""
    if not job.power_off:
        return {}
    return {"powerOff": True, **({"powerOffOnFail": True} if job.power_off_on_fail else {})}


def from_status(job, status: dict) -> None:
    job.power_off = bool(status.get("powerOff"))
    job.power_off_on_fail = job.power_off and bool(status.get("powerOffOnFail"))


class Switch:
    """One for the server. [run] stands for subprocess.run, [timer] for threading.Timer."""

    def __init__(self, run=None, clock=time.monotonic, log=print, timer=threading.Timer):
        self.run, self.clock, self.log, self.timer = run or subprocess.run, clock, log, timer
        self.until = 0.0  # when Windows is asked to turn the computer off
        self.waiting = None  # the timer counting down to it
        self.lock = threading.RLock()  # both workers can end a job at the same moment

    def choose(self, job, on: bool, on_fail: bool) -> str | None:
        """Sets or takes back the choice of one job; returns why not, or None."""
        with self.lock:
            if on and not job.power_off and job.state not in WORK:
                return f"this job is {job.state}: there is nothing to wait for"
            job.power_off, job.power_off_on_fail = on, on and on_fail
            job.save()
            return None

    def check(self, jobs: list) -> bool:
        """After anything that ends a job or takes one out of the line: cancels the choices that no longer
        hold, and turns the computer off when a chosen book has ended and no work is left. True when it did."""
        with self.lock:
            self._cancel_choices(jobs)
            ready = [j for j in jobs if j.power_off and j.state in ("done", "failed")]
            if not ready or any(j.state in WORK for j in jobs):
                return False
            for j in ready:  # before the command: the next start must not find it
                self._forget(j)
            if self.waiting is not None:
                return True
            self.until = self.clock() + SECONDS
            self.waiting = self.timer(SECONDS, self._turn_off)
            self.waiting.daemon = True  # a server that is stopped meanwhile leaves the computer on
            self.waiting.start()
            self.log(f"the chosen book has ended and no work is left: the computer turns off in {SECONDS} s "
                     "(cancel on the server's page)")
            return True

    def at_start(self, jobs: list) -> None:
        """When the jobs have been read again: never turns the computer off."""
        with self.lock:
            self._cancel_choices(jobs)
            if not any(j.state in WORK for j in jobs):  # else it would turn off after some later, unrelated job
                for j in jobs:
                    if j.power_off:
                        self._forget(j)

    def pending(self) -> bool:
        return self.waiting is not None and self.clock() < self.until

    def cancel(self) -> bool:
        """Stops the countdown; False when there was none left to stop."""
        with self.lock:
            if self.waiting is None:
                return False
            self.waiting.cancel()
            self.waiting, self.until = None, 0.0
            self.log("turning the computer off: cancelled")
            return True

    def _turn_off(self) -> None:
        """When the countdown has ended. Not forced: see the top of this file."""
        with self.lock:
            if self.waiting is None:  # cancelled at the last moment
                return
            self.waiting, self.until = None, 0.0
            if self._command(["shutdown", "/s", "/t", "0"]) != 0:
                self.log("turning the computer off did not work")

    def _cancel_choices(self, jobs: list) -> None:
        for j in jobs:
            if j.power_off and (j.state == unfinished.HELD or (j.state == "failed" and not j.power_off_on_fail)):
                self._forget(j)

    def _forget(self, job) -> None:
        job.power_off = job.power_off_on_fail = False
        try:
            job.save()
        except OSError as e:  # a start forgets it too, when nothing is left to wait for
            self.log(f"the status of a job could not be saved: {e}")

    def _command(self, argv: list[str]) -> int | None:
        """The command's exit code; None when it could not be run. Never raises: a worker calls this."""
        try:
            return self.run(argv, capture_output=True, timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"{argv[0]} could not be run: {e}")
            return None
