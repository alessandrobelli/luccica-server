# Testing the Windows installer before a release

Do this before a new `Luccica-Server-Setup.exe` replaces the one on the release `installer`. Scanning the
file is not enough: Defender's behaviour monitoring blocked the old `.cmd` only while it ran
(*Trojan:PowerShell/Sacepos.C*).

## Where

A clean Windows 11, not the developer's PC:

- **A virtual machine** (Hyper-V, with Microsoft's Windows 11 evaluation image) is the closest to a new user,
  and the only one that shows Smart App Control. Leave Defender as it comes, with cloud protection on.
- **Windows Sandbox** is quicker but resets on close. Check that Defender runs inside it:
  `Get-MpComputerStatus | Select RealTimeProtectionEnabled`.

Neither has an NVIDIA card: open the installer from a terminal with `/SKIPGPUCHECK`. Add `/DRYRUN` to stop
before the Python packages and models (about 35 GB).

## Steps

1. Download the installer **with Edge**, from the build's artifact or the release, so it carries the Mark of
   the Web.
2. Open it. Write down exactly what Windows shows: *Windows protected your PC*, or a Smart App Control block.
3. Go through the pages. Tick the firewall option once: the permission prompt must name *Network Command
   Shell* (netsh), from Microsoft.
4. Let it finish and start the server from the last page. Check that:
   - in the setup window the bar or the clock always moves, also during long downloads;
   - no console window appears or flashes;
   - `setup-log.txt` in the server's folder holds the steps' output;
   - in the server's window the Copy buttons work, closing it leaves the server next to the clock, and the
     icon's **Show the server's window** opens it again.
5. Look for detections in PowerShell. 1116/1117 are detections, 1121/1122 blocks by attack-surface-reduction
   rules:

   ```powershell
   Get-MpThreatDetection | Format-List InitialDetectionTime, ThreatID, Resources
   Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Windows Defender/Operational'; Id=1116,1117,1121,1122} -MaxEvents 20 |
     Format-List TimeCreated, Id, Message
   ```
6. Run the installer again over the same folder: no models question, nothing downloaded again. Click **Stop**
   during a step: after Yes the window closes, and Task Manager shows no `python.exe` of the step.
7. **Over an install from before the rename** (0.6.0 or earlier, "Raccontami server", with *Start the server when I
   log in* ticked): install the new one over it. The Start menu then has only the folder **Lùccica server**, the
   Startup folder (`shell:startup`) only `Lùccica server.lnk`, and **Settings → Apps** one entry, **Lùccica server**,
   by Brage Studio. The firewall rule keeps its name, `Raccontami 8765`.
8. Uninstall from **Settings → Apps**: the folder holds only what you chose to keep, and no Start menu folder of
   either name is left.

## When Defender flags it

- Note the threat name and the command line from the event.
- Submit the file as a developer false positive: <https://www.microsoft.com/wdsi/filesubmission>.
- Do not publish that build. Change what the installer does, not how it looks: hiding behaviour is not a fix.

## Building

`installer\build.ps1 -Iscc <path to ISCC.exe>` builds it locally (Inno Setup 6.7.4). The *Windows installer*
workflow builds the same file on GitHub, scans it, and keeps it with its SHA-256 as a download of the run, also
under the old name `Raccontami-Server-Setup.exe` (a copy, made after signing when it signs).

Publish both names, so links to the old one keep working:

```powershell
gh release upload installer Luccica-Server-Setup.exe Raccontami-Server-Setup.exe SHA256.txt --clobber
```

## The Windows app package (MSIX)

`installer\build-package.ps1`, after `installer\build.ps1`, builds the server as a Windows app package; the
workflow builds it too, unsigned. It holds only Python and the server's code, and sets itself up in a data
folder at its first start.

To install a build, sign it with a certificate the PC trusts, whose subject is the package's `-Publisher`. Keep
the certificate and its password outside this repository. Use a scratch data folder and another port in its
`settings.txt` (for example 8799), never the folder of a server in use. Then check, in this order:

1. **First start:** the folder window (it suggests the folder of a server installed with the `.exe`, else the
   drive with the most free space), the list of downloads, the setup window, then the server starts by itself.
   A narration works, with the package's own `<data folder>\packages\ffmpeg\ffmpeg.exe` (Task Manager, Details,
   the command line column).
2. **Second start:** no windows before the server's own. Started while it runs, it brings up the running
   server's window.
3. **Update:** stop the server and install a higher version over it. The next start runs no setup unless the
   version, the languages, a lock file or ffmpeg's pin changed.
4. **The icon's menu:** *Report a problem* opens GitHub; *Remove the downloaded programs and models* asks twice
   (the downloads, then the stories) and frees the space after the server stopped.
5. **Uninstall** (Settings, Apps): the package, its firewall rule and its startup entry go; the data folder
   stays. Installed again with the same folder, it starts with no setup.

Unlike the `.exe`'s rule, the package's firewall rule opens the port on every network, not only the local one;
the token and the encrypted link protect it.
