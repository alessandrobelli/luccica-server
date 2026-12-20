# Running the tests

```
python -m unittest discover tests
```

This is what the Tests workflow on GitHub runs (Linux, Python 3.12, only the small web packages). Tests of code that
needs the speech models or a desktop are skipped there.

## On Windows: the windows stay out of sight

Some tests open the server's real windows (the server window, the setup window) with a real message loop. They open
on a second Windows desktop of the same session, not on the one you are working on: nothing flashes, there is no
taskbar button and no focus is taken, and the tests check exactly what they checked before. `tests/quiet_desktop.py`
does it for every test that imports it (the two window tests do; import it in a new test that opens a window).

- `RACCONTAMI_TEST_VISIBLE=1` shows the windows again.
- A window that cannot be moved (its thread already has a window on your desktop) opens there as before and
  `quiet_desktop.failures` and a warning say so.
- Message boxes, the tray icon, a browser or Explorer started through the shell (`webbrowser.open`, `os.startfile`)
  are not covered: a test that triggers one should mock it.
- Anything a test starts with `subprocess` must pass `creationflags=subprocess.CREATE_NO_WINDOW` on Windows, or a
  console window can open when the test run itself has no console.

## A picture of a window without showing it

```
python tests\quiet_desktop.py run python -m some.entry.point      starts the program on the second desktop
python tests\quiet_desktop.py shots C:\some\folder                (other console) one PNG per open window
```

The program must not use port 8765 or the folders of a running server. From a script that opens the window itself:
`import quiet_desktop`, open it, then `quiet_desktop.screenshots(folder)` (the window needs its message loop running,
as a window in `mainloop()` has). The picture is taken from the window itself (`PrintWindow`), so nothing else on
the screen is in it. Message boxes the program opens are on that desktop too and are in the pictures.
