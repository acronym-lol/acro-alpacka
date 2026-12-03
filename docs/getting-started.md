# Getting Started

## Install

### From source (dev)

```bash
git clone https://github.com/acronym-lol/acro-alpacka.git
cd acro-alpacka
python -m venv .venv
.venv/Scripts/activate         # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -e .
python -m alpacka
```

### From a built release

Grab the latest release from **[github.com/acronym-lol/acro-alpacka/releases/latest](https://github.com/acronym-lol/acro-alpacka/releases/latest)**:

- **Windows (most users)** — `ALPACKA-<version>-windows-x64-setup.exe`. Runs a per-user install, adds a Start Menu entry, and registers an uninstaller in Add/Remove Programs.
- **Windows (portable)** — `ALPACKA-<version>-windows-x64-portable.zip`. Extract anywhere, run `ALPACKA.exe`. No install, no registry entries.
- **macOS** — `ALPACKA-<version>-macos-arm64.dmg`, for Apple silicon Macs (M1 or later). Mount it, drag `ALPACKA.app` into the Applications alias.

Config lands in the per-user location by default — see [Configuration](configuration.md) for paths.

#### First-run warnings

ALPACKA isn't code-signed yet (paid certs aren't in scope for v1). Both OSes show a one-time security prompt on first launch:

- **Windows**: "Windows protected your PC" (SmartScreen). Click **More info** → **Run anyway**.
- **macOS 15 or later**: the first time you open `ALPACKA.app`, macOS says it could not verify it. Click **Done**, then go to **System Settings → Privacy & Security** and click **Open Anyway** next to the ALPACKA message.
- **Older macOS**: **Right-click** (or `Ctrl`-click) the app → **Open** → **Open**.

Second launch onwards is normal.

### Updating

ALPACKA checks for a new release once a day. **Settings → Application Updates** turns this off, and **Check for Updates Now** checks straight away.

**Windows, installed with the setup:** choose **Update and restart**. ALPACKA downloads the new setup, checks it against the checksum published with the release, then closes. The setup installs the update and opens ALPACKA again. Your settings, library and projects stay as they are.

- **Projects running in their own window keep running:** TouchDesigner, console and silent output.
- **Projects whose output shows inside ALPACKA (inline) stop** when ALPACKA closes. ALPACKA lists them and asks first. Projects set to start automatically start again when it reopens.
- **If anything goes wrong before ALPACKA closes,** nothing changes and ALPACKA offers the release page instead. If the install itself fails, the next start says so and shows where the setup's log is.

**Portable zip and macOS:** **Download** opens the release page. Download the new version and replace the old one.

The first version with **Update and restart** is 0.9.2, so updating from 0.9.1 or earlier is still done by hand once.

### Portable mode

Drop an empty file named `portable.txt` next to the `ALPACKA` executable. Config + DB then live in `./data/` alongside the exe, so the whole install travels on a USB stick. Works with either the installer-based install or the portable zip.

## First run

On first launch ALPACKA:

1. Creates its config folder (`%APPDATA%/ALPACKA/` on Windows, `~/Library/Application Support/ALPACKA/` on macOS).
2. Initializes the SQLite database at `projects.db`.
3. Scans for installed TouchDesigner versions via the Windows registry (file-association entries) or `/Applications/TouchDesigner*.app` on macOS. Detected installs appear in Settings.
4. Seeds the built-in templates: `acro-td-core` (points at `$ACRO_TD_CORE/AcroCore.toe`), `blank` (TD's bundled `Samples/Setup/Base/NewProject.toe`), `example` (TD's `Samples/Setup/Example/NewProject.toe`).

If `ACRO_TD_CORE` is unset, the `acro-td-core` built-in shows a "source missing" warning — set the env var to your [acro-td-core](https://github.com/acronym-lol/acro-td-core) clone to enable it.

## Create your first project

1. Click **New Project** in the top bar.
2. Pick a kind (TouchDesigner, Python, NodeJS, Docker-Compose, Shell, Executable, Generic). Each kind exposes its own setup fields below.
3. Give it a name, choose where it goes (see [Start a project in a folder you already have](#start-a-project-in-a-folder-you-already-have)), and pick a template (TD only — other kinds skip straight to scaffolding).
4. For TD: pick a version (pre-filled with your default install). For Python/NodeJS: optionally toggle "Install dependencies after create" to run the kind's install steps (pip / npm) once the folder is scaffolded.
5. Optional fields: description, comma-separated tags, init git, README, remote URL, launch immediately.
6. Click **Create**.

ALPACKA creates the project folder, runs universal bootstrap (per-kind folder set + baseline `.gitignore`), copies the template (TD: a `.toe`; other kinds: any files declared in the template's `template.yml`), writes a fresh `alpacka.yml`, runs any scaffold + install steps the kind contributes, then optionally launches.

### Start a project in a folder you already have

A common flow is to create an empty repo on GitHub, clone it, then start the project inside the clone. Set **Location** to **Existing folder** and pick the clone. The name fills in from the folder name, and you can change it.

What ALPACKA does differently in an existing folder:

- **Nothing that was there is overwritten.** This covers the README, LICENSE and anything else the folder held, even when a template marks a file `overwrite: true`.
- **The `.gitignore` is merged, not replaced.** The folder's own lines stay as they are. The baseline and template patterns it lacks are added in one block at the end, under `# Added by ALPACKA`.
- **The git repo is left alone.** If the folder is already a repo, ALPACKA doesn't run `git init` or add a remote, and the form shows the repo's `origin` instead of those options. A folder with no repo gets the usual git options.
- **A failed create removes only what ALPACKA added.** The folder, its `.git` and your files stay, and the `.gitignore` is put back as it was.

ALPACKA refuses a folder that's already an ALPACKA project (it has an `alpacka.yml`) or that's already in the library. For TouchDesigner, it also refuses a folder that already holds a `<name>.toe`. If the folder holds more than repo boilerplate (`.git`, `.github`, `.gitignore`, `.gitattributes`, README, LICENSE), ALPACKA lists those files and asks before going ahead.

> [!NOTE]
> Templates that scaffold with an external tool (Next.js, Vite, Electron, SvelteKit) run it inside the folder. Each tool has its own rules about folders that aren't empty, so one may stop and ask, or refuse. If it fails, the create is undone as described above.

## Add an existing project

Click **Add Existing** → pick the folder. ALPACKA detects the project kind from on-disk signals (`pyproject.toml`/`requirements.txt` → python, `package.json` → nodejs, `docker-compose.yml` → docker-compose, `*.toe` → touchdesigner, …), writes or updates `alpacka.yml`, and registers the project in the library.

If the folder holds nothing but repo boilerplate (a fresh clone of an empty repo), there's nothing to import yet. The dialog shows **Start a New Project Here...**, which opens New Project with **Existing folder** and that folder already filled in.

## Customizing a project

Click the kebab on a card → **Edit Details** to open the full-page editor. From there you can change the name / description / tags, set per-project environment variables, edit the run command (or, for TD, toggle the curated set of `TOUCH_*` flags), choose an `output_mode` for non-TD kinds, and declare [launch dependencies](configuration.md#launch_dependencies) — companion commands ALPACKA spawns alongside the main launch (Redis sidecar, OSC bridge, `npm run dev`, etc.) with per-dep one-shot / keep-alive flags. Flag a project for `launch_on_startup` + `reopen_on_crash` from the autostart settings dialog (gear icon next to the kebab) and ALPACKA will auto-launch it on boot and respawn it after crashes or hung-window detection.
