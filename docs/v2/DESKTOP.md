# System Factory for Windows

A window around the same dashboard and backend. It adds no functions of its own and changes none of the rules: model code still runs only while it is locked in, and a person still approves every result.

## Install

| Form | File | Needs administrator rights | Data |
|---|---|---|---|
| Installer | `SystemFactory-<version>-setup.exe` | No, it installs for one user | `%LOCALAPPDATA%\SystemFactory\data`, or a folder you choose |
| Portable | `SystemFactory-<version>-portable.zip` | No | `data` inside the unpacked folder |

You need 64-bit Windows 10 (1809) or later and Git. Docker is [your choice](#protection). The WebView2 Runtime is part of Windows 11; if it is missing, the window says so and offers your browser instead.

The first start asks for the data folder and the protection, and shows what the computer still lacks. With Docker chosen, "Build sandbox image" is the only button there that uses the network: it runs `docker build`. Models and cloud providers are chosen on the Configuration page. API keys go into Windows Credential Manager, never into a file.

**The files are not signed.** Windows SmartScreen will warn: choose More info, Run anyway. You can compare the file with `SHA256SUMS.txt`, or [build](#build) the same program from the source.

## Protection

Code written by a model runs on your computer when it is tested. Something has to lock it in. You choose what in File, Setup; the choice counts for workflows started afterwards. After a change to Docker, waiting workflows that began with the other protection stop and have to be started again.

| | Built into Windows | Docker |
|---|---|---|
| Needs | Nothing | Docker Desktop running, and the sandbox image |
| Use it for | Your own projects, and models you chose yourself | Projects or models you do not trust, and projects that need packages of their own |
| The code cannot reach | Your files, the network, other programs, the clipboard | The same, and nothing of Windows |
| The code can reach | Its copy of the project (read only), an empty temporary folder, Windows' own files and the names of installed programs | Its copy of the project (read only) and an empty temporary folder inside a small Linux system |
| Limits | 512 MB of memory, 128 processes, about one processor, 64 MB of temporary files and at most 20,000 of them | The same, without the number of files |
| Main risk | It shares Windows with everything else. Code that uses an unknown security hole in Windows could get out | It would have to break out of Linux and then out of Docker's virtual machine. Much harder, not impossible |

- Neither replaces your decision. Read a change before you approve it: once you run it yourself, nothing locks it in.
- New installations suggest the one built into Windows. A setup that used Docker stays with Docker until you change it.
- If the chosen protection does not work, the workflow stops and says so. It never switches to the other one or runs without any.
- A hidden check runs apart from the code it checks, under another identity.
- Code that leaves files which cannot be removed ends the run, and nothing else runs until they are deleted. The message names the folder.
- Every test run records which one was used. The page shows it with the workflow.
- A web request cannot choose or change it. Evaluations, and System Factory run from its source, always use Docker.
- The one built into Windows needs a data folder on a drive formatted with NTFS. It keeps a small Python of its own in `sandbox` in the data folder and tries the lock out before the first use after each start.

Technically it is an [AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) without any capability, in a job object with limits: [appcontainer.py](../../systemfactory/appcontainer.py), [winlock.py](../../systemfactory/winlock.py), and [the attacks it is tested with](../../tests/v2/test_appcontainer.py).

## Your own projects

**Add project**, below the task text or in the File menu, copies a folder of yours into the data folder and runs its tests, locked in by the chosen protection. [The guide](USER_GUIDE.md#7-use-your-own-project) says what it needs and what is left out. The folder can only be chosen in this window: a web page or a model can ask for the window to open and nothing more. In a browser the button is disabled.

## Local models

In File, Setup you can choose `basalt.exe` and its configuration file. The program then starts Basalt when its window opens and stops it when the window closes. Leave both empty to start it yourself.

- Basalt gets the address from the Configuration page, whatever its own file says. Only an address on this computer is used.
- If Basalt already answers there, it is used and keeps running afterwards. If another program answers there, nothing is started.
- The right end of the menu bar shows the state. Click it for the reason. Basalt's output is in `logs\basalt.log` in the data folder.
- Basalt is not restarted when it ends by itself. Click the state in the menu bar to try again.
- Two windows with different data folders share one Basalt. It stops with the window that started it.
- Basalt and the models are not part of the program: [download links](../../models/README.md). Run Basalt once by hand after installing it, because the program does not let it download anything.

## What happens when it closes

The window tells the backend to stop. A running step may finish for up to 30 seconds; its workflow returns to the queue and continues at the next start. Basalt stops last. After 45 seconds the window ends the backend and removes its containers. If the window itself crashes, Windows ends the backend and everything it started, and the next start removes containers that were left.

A model server that you started yourself keeps running, and may keep a model loaded for its idle time.

## Update, go back, uninstall

- **Update.** Close the window and run the new installer. It replaces the program folder and leaves the data alone. The program never looks for updates by itself; Help, New versions opens the release page. For the portable form, unpack the new zip and move `data` and `desktop.json` into it.
- **Before a change of the database** the new version writes a checked copy into `backups` in the data folder: `systemfactory.v<number>.pre-migration.<time>-….db`.
- **Go back.** Version 2.0.0b1 knows only Docker: choose Docker in Setup first. Then install the older version over the newer one. If the database had been changed, the older version refuses to open it and leaves it as it is. Close the window and restore the copy, in PowerShell:

  ```powershell
  cd "$env:LOCALAPPDATA\Programs\System Factory\app"
  $env:SF_DATA_DIR = "$env:LOCALAPPDATA\SystemFactory\data"
  ..\runtime\python.exe -B -m systemfactory db restore --from "$env:SF_DATA_DIR\backups\<copy>.db" --yes
  ```

  Work done after the update is not in the copy. The database being replaced is kept beside it.
- **Uninstall.** The data folder, `%LOCALAPPDATA%\SystemFactory` and the keys in Credential Manager stay. Remove keys on the Configuration page first if you no longer want them.

## Build

On Windows, with Python 3.11 or later, Node.js and Git:

```powershell
python desktop/build.py --rehearsal
python desktop/rehearse.py --installer
```

The build downloads Python, WebView2 and Inno Setup from NuGet into `build/cache` and checks them against hashes in [build.py](../../desktop/build.py). The Python packages are pinned by hash in [requirements.lock](../../desktop/requirements.lock). The window is compiled with the C# compiler that is part of Windows. Nothing is installed on the building computer.

The rehearsal opens the real program and checks the start, a simulated workflow, a workflow locked in by Windows without Docker, a data folder that keeps its Docker choice, adding a project and running a task in it, closing, a crash of the backend, a killed window, a portable copy that moves, and install, update and uninstall. It loads no model and asks no provider.

A release is built from a clean, pushed commit; `app/BUILD.json` names it, and so does the evidence of every workflow.

## Signing

The owner decided on 2026-12-24 not to sign: the source is public and anyone can build the program. The options below are kept in case that changes. The build is ready for it: `SF_SIGN` holds a command with `{file}`, which is used for the program, the installer and the uninstaller.

| Option | Key custody | Remarks |
|---|---|---|
| SignPath Foundation | With SignPath, released by an approved build | Free for open-source projects that are accepted. Windows shows SignPath Foundation as the publisher. It asks for an automated build from the public source, two-factor sign-in, a published signing policy and an approval of each release ([terms](https://signpath.org/terms)) |
| Azure Artifact Signing | With Microsoft, access by account | Listed at $9.99 a month ([product page](https://azure.microsoft.com/en-us/products/artifact-signing)). Individuals are accepted from a few countries only, if at all: ask before relying on it |
| Certificate on a hardware token | With the owner | Yearly fee; signing needs the token |

If signing is wanted later, SignPath Foundation is the first choice. The key never lies on a developer's computer and never in this repository. A lost or misused key is revoked by its issuer; files with a timestamp from before stay valid.
