# System Factory for Windows

A window around the same dashboard and backend. It adds no functions of its own and changes none of the rules: model code still runs only in Docker, and a person still approves every result.

## Install

| Form | File | Needs administrator rights | Data |
|---|---|---|---|
| Installer | `SystemFactory-<version>-setup.exe` | No, it installs for one user | `%LOCALAPPDATA%\SystemFactory\data`, or a folder you choose |
| Portable | `SystemFactory-<version>-portable.zip` | No | `data` inside the unpacked folder |

You need 64-bit Windows 10 (1809) or later and Git. Docker is needed as soon as a real model writes code. The WebView2 Runtime is part of Windows 11; if it is missing, the window says so and offers your browser instead.

The first start asks for the data folder and shows what the computer still lacks. "Build sandbox image" is the only button there that uses the network: it runs `docker build`. Models and cloud providers are chosen on the Configuration page. API keys go into Windows Credential Manager, never into a file.

**The files are not signed.** Windows SmartScreen will warn: choose More info, Run anyway. You can compare the file with `SHA256SUMS.txt`, or [build](#build) the same program from the source.

## What happens when it closes

The window tells the backend to stop. A running step may finish for up to 30 seconds; its workflow returns to the queue and continues at the next start. After 45 seconds the window ends the backend and removes its containers. If the window itself crashes, Windows ends the backend and everything it started, and the next start removes containers that were left.

A model server that you started yourself keeps running, and may keep a model loaded for its idle time.

## Update, go back, uninstall

- **Update.** Close the window and run the new installer. It replaces the program folder and leaves the data alone. The program never looks for updates by itself; Help, New versions opens the release page. For the portable form, unpack the new zip and move `data` and `desktop.json` into it.
- **Before a change of the database** the new version writes a checked copy into `backups` in the data folder: `systemfactory.v<number>.pre-migration.<time>-….db`.
- **Go back.** Install the older version over the newer one. If the database had been changed, the older version refuses to open it and leaves it as it is. Close the window and restore the copy, in PowerShell:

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

The rehearsal opens the real program and checks the start, a simulated workflow, closing, a crash of the backend, a killed window, a portable copy that moves, and install, update and uninstall. It loads no model and asks no provider.

A release is built from a clean, pushed commit; `app/BUILD.json` names it, and so does the evidence of every workflow.

## Signing

The owner decided on 2026-12-24 not to sign: the source is public and anyone can build the program. The options below are kept in case that changes. The build is ready for it: `SF_SIGN` holds a command with `{file}`, which is used for the program, the installer and the uninstaller.

| Option | Key custody | Remarks |
|---|---|---|
| SignPath Foundation | With SignPath, released by an approved build | Free for open-source projects that are accepted. Windows shows SignPath Foundation as the publisher. It asks for an automated build from the public source, two-factor sign-in, a published signing policy and an approval of each release ([terms](https://signpath.org/terms)) |
| Azure Artifact Signing | With Microsoft, access by account | Listed at $9.99 a month ([product page](https://azure.microsoft.com/en-us/products/artifact-signing)). Individuals are accepted from a few countries only, if at all: ask before relying on it |
| Certificate on a hardware token | With the owner | Yearly fee; signing needs the token |

If signing is wanted later, SignPath Foundation is the first choice. The key never lies on a developer's computer and never in this repository. A lost or misused key is revoked by its issuer; files with a timestamp from before stay valid.
