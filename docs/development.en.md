<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel development guide

[Manual](index.en.md)

## Prerequisites

**To run and test the CPU version**, start with Windows x64 and [uv](https://docs.astral.sh/uv/). The `uv sync --locked` command sets up Python 3.15 and the required packages.

| Task | Additional requirements |
| --- | --- |
| Run the NVIDIA GPU version | An NVIDIA GPU, a CUDA 13.2-compatible driver and GNU Make |
| Build the EXE | GNU Make (uv installs PyInstaller during setup) |
| Create an installer | The build environment and Inno Setup 7 |

If you prefer pip over uv, install 64-bit Python 3.15 and pip.

You’ll need an internet connection for the initial setup and the first image analysis.

## Install the development tools

Run `winget --version` in PowerShell. If the command is missing, install or update [App Installer](https://learn.microsoft.com/en-us/windows/package-manager/winget/) through the Microsoft Store and reopen PowerShell.

### Install uv first

```powershell
winget install --id astral-sh.uv -e
```

Reopen PowerShell and run `uv --version`. If it prints a version number, you’re ready. **To try the CPU version, skip to [Run from source](#run-from-source).**

### Optional tools

| Tool | How to install | How to check |
| --- | --- | --- |
| [GNU Make](https://github.com/microsoft/winget-pkgs/tree/master/manifests/e/ezwinports/make) | `winget install --id ezwinports.make -e` | Reopen PowerShell and run `make --version` |
| [NVIDIA driver](https://www.nvidia.com/en-us/drivers/) | Select your GPU and Windows version, then run the downloaded installer | Run `nvidia-smi` and check the GPU name and CUDA Version (13.2 or later) |
| [Inno Setup 7](https://jrsoftware.org/isdl.php) | `winget install --id JRSoftware.InnoSetup.7 -e -s winget -i` | Open Inno Setup Compiler from the Start menu |

## Run from source

Run the commands below in PowerShell from the folder containing `pyproject.toml`.

### CPU

```powershell
uv sync --locked
uv run --locked python crustel_launcher_gui.py
```

You can also sync with `make setup`. Run tests with `uv run --locked python -m unittest discover -s tests`.

### NVIDIA GPU

The GPU version uses a separate environment in `.venv-gpu`.

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".venv-gpu"
uv sync --locked --no-group cpu --extra gpu
Remove-Item Env:UV_PROJECT_ENVIRONMENT
.\.venv-gpu\Scripts\python.exe crustel_launcher_gui.py
```

### Using pip

Download and run the Windows installer (64-bit) for Python 3.15 from [Python.org](https://www.python.org/downloads/windows/). Enable pip and the Python launcher, then reopen PowerShell and create a virtual environment.

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip --version
```

In the [PyTorch installer selector](https://pytorch.org/get-started/locally/), choose Windows, Pip and either CPU or CUDA. Run the suggested command, then continue in the same PowerShell session.

```powershell
python -m pip install -r packaging/requirements-build.txt
python crustel_launcher_gui.py
```

## Classify and search from the command line

Use the environment you set up above. With uv, replace `python` with `uv run --locked python`.

1. Classify the images and save their tags and categories. The first run downloads the model.

```powershell
$images = Join-Path ([Environment]::GetFolderPath('MyPictures')) 'Images'
$db = "$images\Cache\image_features.npz"
python -m crustel.analysis.cluster_2tier --input $images --db $db
```

2. In the same PowerShell session, find up to 20 matches for a reference image. The first search computes visual features and saves them to `--vis-db`.

```powershell
python -m crustel.analysis.find_similar_images "$images\sample.png" --db $db --vis-db "$images\Cache\visual_features.npz" --top 20
```

- Add `--no-cache` to the classification command to reanalyze all images.
- To choose a model, add `--tag-model SmilingWolf/wd-swinv2-tagger-v3`. Use a separate `--db` path for each model.

## Configuration

The Windows downloads include Python and the analysis libraries. Keep the CPU version’s `_internal` folder beside `Crustel.exe`.

The first analysis downloads the model and tag list into `models` in the cache folder.

### Categories and tagging models

Crustel first separates characters from scenery and other images. It then checks for events such as Christmas before grouping images by outfit or other details.

- **Switch models** — Choose **Settings → Tagging model**, save and click **Run Classifier**. Crustel stores results separately for each model.
- **Download a model again** — Click **Redownload** to fetch the model into the displayed cache folder, even before saving your settings.
- **Refresh existing results** — Save your settings and click **Reanalyze all**. When analysis finishes, Crustel replaces only the selected model’s results.

### File locations

- **Personal settings** live in `config/crustel_launcher_settings.json`, which Git ignores. If this file is missing, Crustel reads the old settings from the project root and writes to the new location on the next save.
- **Tagging models** are listed in [config/tag_models.json](https://github.com/TakayunDev/Crustel/blob/main/config/tag_models.json). In the Windows bundle, edit `tag_models.json` beside `Crustel.exe`. Add a Hugging Face repository ID for a WD-compatible timm model with a `selected_tags.csv` matching its output order. Restart Crustel. It uses the saved model if available, otherwise the first entry.

## Build for Windows

Run `make setup` once to prepare the CPU build environment. The commands below default to `.venv` even when `.venv-gpu` is active. If the dependency check detects a CUDA build of PyTorch, remove any `PYTHON` override, run `make setup`, and rebuild.

| Command | Result |
| --- | --- |
| `make build` | Build the shared app in `dist/` |
| `make installer` | Build the shared app and create one installer in `Output/` |

The build reads Windows wheel URLs and SHA-256 hashes from `uv.lock`. First launch downloads the selected libraries from PyTorch and PyPI. Run `python scripts/package_windows.py` to test CPU downloads. Set `CRUSTEL_TEST_GPU=1` to also test GPU downloads.

Install Inno Setup 7 to create installers. For a custom compiler path, use `make installer ISCC="C:\Tools\Inno Setup 7\ISCC.exe"`.

Rebuild after changing the app or its dependencies to refresh the bundled license list before creating the installer. Source runs list installed packages declared in `packaging/requirements-build.txt`.

### Replacing and distributing Qt libraries

The Windows folder build uses Qt, PySide6 and Shiboken6 under LGPLv3. The Python modules, DLLs and plugins remain external to the executable. See the [replacement guide](https://github.com/TakayunDev/Crustel/blob/main/licenses/Qt-LGPL.txt) and the bundled `licenses/Qt-runtime.json`. Close the app, back up the folder and replace `_internal/PySide6` and `_internal/shiboken6` with compatible builds in the same layout. Crustel does not need recompilation.

Build distributable packages in a CPU environment (`uv sync --locked`). The GPU runtime is downloaded separately. GitHub Actions and `make installer` download five matching upstream archives into `licenses/sources`. For a manual build, run `python scripts/qt_sources.py` after PyInstaller and before creating the ZIP or installer.

Packaging stops on missing license text, incomplete Qt sources, checksum mismatches or NVIDIA DLLs. When a dependency changes, review its license and notices before updating any fallback in `crustel/core/license_catalog.py`. If Qt was modified, provide the matching source, patches and build instructions. Automated checks do not establish license compliance.

See [third-party licenses](licenses.en.md) for model cards and terms.

## Project files

```text
Crustel/
├── crustel_launcher_gui.py  # Start the GUI
├── crustel/
│   ├── ui/                  # Main window, viewer, themes and Qt controls
│   ├── analysis/            # Classification, similarity search and worker
│   ├── core/                # Settings, translations, image metadata and subprocesses
│   └── collection/          # Collections and discoveries
├── image_actions/           # Image actions
├── config/                  # User settings and tag models
├── packaging/               # PyInstaller, Inno Setup and build dependencies
├── build/                   # Generated version and installer files
├── docs/                    # Development guides
├── scripts/                 # Build and distribution scripts
├── tests/                   # Automated tests
├── assets/                  # App icons
├── locales/                 # UI text in seven languages
├── README.md
├── README.en.md
└── LICENSE
```

The tutorial samples up to four library photos. To customize fallback images while photos are unavailable, use the [step filenames](https://github.com/TakayunDev/Crustel/blob/main/assets/tutorial/README.md) in `assets/tutorial/` or a language folder such as `assets/tutorial/en/`.

## Preview the manual

Run these commands from the project root in a separate Python 3.13 environment.

```powershell
uv venv --python 3.13 tmp/docs-env
uv pip install --python tmp/docs-env/Scripts/python.exe -r packaging/requirements-docs.txt
tmp/docs-env/Scripts/python.exe -m mkdocs serve
```

Open http://127.0.0.1:8000/Crustel/ and edit matching pairs such as `docs/viewer.md` and `docs/viewer.en.md`.

Set **Settings → Pages → Build and deployment → Source** to **GitHub Actions** once. Documentation changes on main publish automatically. Pull requests only build the site.
