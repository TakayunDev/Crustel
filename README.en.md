<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel

[日本語](README.md) | [English](README.en.md)

Crustel is a Windows app for browsing images, finding similar images, and automatically categorizing them.

**[Download for Windows x64 from GitHub Releases](https://github.com/TakayunDev/Crustel/releases)**

Under Assets, download `Crustel-v…-windows-x64-cpu.zip`. Extract the whole archive and run `Crustel/Crustel.exe`. Keep the `_internal` folder beside the executable. Python is included.

The first-launch tutorial opens in a separate window. It walks you through selecting your game's screenshot folder, analyzing images, finding similar images, filtering by tag, inspecting metadata and opening VRChat world pages. Reopen it with **Help → Tutorial** or **F1**. To replace a diagram, put a screenshot named `folder.png`, `analysis.png`, `similar.png`, `tags.png`, `metadata.png` or `world.png` in `assets/tutorial/` or a language subfolder such as `assets/tutorial/en/`.

## Features

- Browse images as tiles or one at a time
- Find similar images from a reference image
- Categorize images automatically and view the results as a tree
- Japanese, English, Simplified and Traditional Chinese, Korean, German, and French interface
- Windows light and dark theme support

Categorization uses the selected WD tagging model to predict tags and scores, then applies built-in rules. The first level separates characters from scenery or other images. The second level prioritizes seasonal events such as Christmas, Halloween, New Year, summer, and cherry blossoms. If no event rule matches, it sorts by outfit, such as kimono, maid, swimsuit, or school uniform. Similar search combines the tag features with visual features, which it calculates and caches on the first search.

## Requirements

- 64-bit Windows
- The packaged app includes Python and the inference libraries. On first use, Crustel downloads the model and tag list to the `models` subfolder of the configured cache folder.
- Running from source requires 64-bit Python 3.11 or later and PySide6 Essentials.

## Install and run

### Set up with uv (Windows x64, CPU)

Install [uv](https://docs.astral.sh/uv/) and run these commands from the project root. The sync step includes Python 3.15 and the build dependencies. You can also run `make setup` to sync.

```powershell
uv sync --locked
uv run --locked python crustel_launcher_gui.py
```

### NVIDIA GPU build (CUDA 13.2)

Download `CrustelSetup-<version>-gpu.exe` and all matching `-gpu-*.bin` files to the same folder and run the EXE. Use an NVIDIA driver compatible with CUDA 13.2.

The GPU environment is separate from the CPU environment.

```powershell
make setup-gpu
.\.venv-gpu\Scripts\python.exe crustel_launcher_gui.py
```

Run `make build-gpu` to build into `dist-gpu/Crustel`, or `make installer-gpu` to build the application and create the multi-part installer.

### Set up with pip

Run these commands from the project folder, using the same Python installation for package installation and app startup:

```powershell
python -m pip install --upgrade "PySide6-Essentials>=6.8,<7" Pillow numpy pandas timm torchvision huggingface_hub tqdm
# Choose Windows and CPU or CUDA on the official PyTorch selector and run its command
python crustel_launcher_gui.py
```

When running from source, PyTorch is required for similar search and categorization. Choose Windows and CPU or CUDA on the [official PyTorch installer selector](https://pytorch.org/get-started/locally/).

Keep the project files and folders in their original layout. On first launch, set the image folder and feature database location in Settings.

Source runs save personal settings in `config/crustel_launcher_settings.json`, which Git ignores. If this file is missing, Crustel reads the old settings file from the project root and writes to the new location the next time you save.

## Build the executable

Install the build dependencies and PyTorch into the same Python environment, then run `make` from the project root. Choose Windows and CPU or CUDA on the [official PyTorch installer selector](https://pytorch.org/get-started/locally/) and use its command. The build bundles the installed PyTorch and inference libraries.

```powershell
python -m pip install -r packaging/requirements-build.txt
# Run the command from the official PyTorch selector
make
```

With Inno Setup 7 installed, run `make installer` to regenerate `Output/CrustelSetup-<version>.exe` from the existing `dist/Crustel` folder. Run `make build` first if the app has changed. For a custom compiler location, use `make installer ISCC="C:\Tools\Inno Setup 7\ISCC.exe"`.

### Replacing and distributing Qt libraries

The Windows folder build uses Qt, PySide6 and Shiboken6 under LGPLv3. The Python modules, DLLs and plugins remain external to the executable. See the [replacement guide](licenses/Qt-LGPL.txt) and the bundled `licenses/Qt-runtime.json`. Close the app, back up the folder and replace `_internal/PySide6` and `_internal/shiboken6` with compatible builds in the same layout. Crustel does not need recompilation.

GitHub Actions includes upstream Qt and Qt for Python archives in `licenses/sources` in the release ZIP. With unmodified official PySide6 Essentials wheels, run `python scripts/qt_sources.py` after building to prepare those archives locally. For customized libraries, verify that you supply matching sources, modifications and build instructions.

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
├── scripts/                 # Build and distribution scripts
├── tests/                   # Automated tests
├── assets/                  # App icons
├── locales/                 # UI text in seven languages
├── README.md
├── README.en.md
└── LICENSE
```

The GUI runs these scripts for its categorization and search features. You can also run either script directly from PowerShell. Run the commands from the project folder.

### Categorization (`cluster_2tier.py`)

`cluster_2tier.py` uses the selected WD model to predict tags, applies the built-in category rules, and saves the tag features and category labels to a database. The first run downloads the model and requires an internet connection.

Choose a tagging model in Settings, save, then run classification. The GUI keeps a separate database for each model. For CLI use, pass an option such as `--tag-model SmilingWolf/wd-swinv2-tagger-v3` and a distinct `--db` path per model.

Edit [tag_models.json](config/tag_models.json) beside Crustel.exe in the Windows bundle, then restart. Add Hugging Face repository IDs for WD-compatible timm models with a `selected_tags.csv` matching the model output order. The first entry is the default. A saved selection takes precedence while it remains in the list.

```powershell
python -m crustel.analysis.cluster_2tier --input "D:\Pictures\Images" --db "D:\Pictures\Images\Cache\image_features.npz"
```

### Similar pickup (`find_similar_images.py`)

`find_similar_images.py` searches for images similar to the specified image. Run `cluster_2tier.py` first to create the tag feature database. Visual features are calculated on first use and saved to the path given by `--vis-db`.

```powershell
python -m crustel.analysis.find_similar_images "D:\Pictures\Images\sample.png" --db "D:\Pictures\Images\Cache\image_features.npz" --vis-db "D:\Pictures\Images\Cache\visual_features.npz" --top 20
```

## License

Crustel is licensed under the [Apache License 2.0](LICENSE).

Open **Help → Licenses** to view bundled licenses. Each build matches the files collected by PyInstaller to installed package records. Run `make build` after adding or removing libraries to refresh the list. When running from source, Crustel lists installed packages declared in `packaging/requirements-build.txt`.
