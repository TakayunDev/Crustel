# Crustel

[日本語](README.md) | [English](README.en.md)

Crustel is a Windows app for browsing images, finding similar images, and automatically categorizing them.

## Features

- Browse images as tiles or one at a time
- Find similar images from a reference image
- Categorize images automatically and view the results as a tree
- Japanese, English, Simplified and Traditional Chinese, Korean, German, and French interface
- Windows light and dark theme support

Categorization uses the pretrained WD-ViT Tagger v3 to predict tags and scores, then applies built-in rules. The first level separates characters from scenery or other images. The second level prioritizes seasonal events such as Christmas, Halloween, New Year, summer, and cherry blossoms. If no event rule matches, it sorts by outfit, such as kimono, maid, swimsuit, or school uniform. Similar search combines the tag features with visual features, which it calculates and caches on the first search.

## Requirements

- 64-bit Windows
- 64-bit Python 3.11 or later with Tkinter
- `Pillow` and `numpy` for the app
- For similar search and categorization: `torch`, `timm`, `huggingface_hub`, `pandas`, and `tqdm`

## Install and run

Run these commands from the project folder, using the same Python installation for package installation and app startup:

```powershell
python -m pip install --upgrade Pillow numpy
python crustel_launcher_gui.py
```

To use similar search or categorization, install PyTorch using the [official Windows installer selector](https://pytorch.org/get-started/locally/) for your CPU or CUDA setup, then install the remaining packages:

```powershell
python -m pip install --upgrade timm huggingface_hub pandas tqdm
```

Keep the project files and folders in their original layout. On first launch, set the image folder and feature database location in Settings.

## Build the executable

Install the build dependencies, then run `make` from the project root:

```powershell
python -m pip install -r requirements-build.txt
make
```

## Project files

```text
Crustel/
├── crustel_launcher_gui.py  # Start the GUI
├── ui_panes.py              # Viewer, similar search, and classifier panes
├── app_logic.py             # Image processing and subprocesses
├── config_manager.py        # Settings and paths
├── i18n_manager.py          # Language switching
├── theme_manager.py         # Windows theme support
├── cluster_2tier.py         # Tag prediction and two-level categorization
├── find_similar_images.py   # Similar image search
├── assets/                  # App icons
├── locales/                 # UI text in seven languages
├── README.md
├── README.en.md
└── LICENSE
```

The GUI runs these scripts for its categorization and search features. You can also run either script directly from PowerShell. Run the commands from the project folder.

### Categorization (`cluster_2tier.py`)

`cluster_2tier.py` uses WD-ViT Tagger v3 to predict tags, applies the built-in category rules, and saves the tag features and category labels to a database. The first run downloads the model and requires an internet connection.

```powershell
python cluster_2tier.py --input "D:\Pictures\Images" --db "D:\Pictures\Images\Cache\image_features.npz"
```

### Similar pickup (`find_similar_images.py`)

`find_similar_images.py` searches for images similar to the specified image. Run `cluster_2tier.py` first to create the tag feature database. Visual features are calculated on first use and saved to the path given by `--vis-db`.

```powershell
python find_similar_images.py "D:\Pictures\Images\sample.png" --db "D:\Pictures\Images\Cache\image_features.npz" --vis-db "D:\Pictures\Images\Cache\visual_features.npz" --top 20
```

## License

Crustel is licensed under the [Apache License 2.0](LICENSE).
