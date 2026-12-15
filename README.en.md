# Crustel — Image Library and Similarity Search Launcher

[日本語](README.md) | [English](README.en.md)

Crustel is a desktop launcher for browsing and organizing image collections. It provides a folder and tile viewer, similar image search, and two-level image classification in one window. The interface supports Japanese and English and follows the Windows light or dark theme.

## Features

- **Image viewer:** Browse folders and subfolders, switch between a tile grid and a single-image view, and move through image history. The viewer can display images using paths loaded from the database.
- **Similar image search:** Search from a selected image or a text prompt, tune the `alpha` and `top` parameters, and browse the results as tiles. Results can be opened in the viewer, and selected images can be copied or saved.
- **Image classification:** Run the two-level classifier and browse its output as a folder tree. Select a result folder to open it in the viewer.
- **Navigation and context menu:** Use the navigation bar to jump between folders, search results, and the currently displayed file. Right-click images and tiles for related actions, including similar-image search and opening folders.
- **Japanese and English UI:** Switch languages from the top bar. The selected language is saved in the user settings.
- **Windows theme support:** Detect the Windows light or dark theme and adjust the interface colors.

## Requirements

- Windows
- Python 3.10 or later
- `tkinter` (included with most standard Windows Python installations)
- `Pillow` for the launcher interface
- For similar image search and classification: `torch`, `timm`, `huggingface_hub`, `numpy`, `pandas`, `Pillow`, and `tqdm`

Install the Python packages with:

```powershell
pip install --upgrade Pillow
pip install --upgrade torch
pip install --upgrade timm huggingface_hub numpy pandas pillow tqdm
```

Choose a `torch` build that matches your hardware and Python environment. The external search and classification scripts need these additional packages; basic browsing does not require running those scripts.

## Setup

Keep the launcher files together in a working directory. To use similar image search or classification, also place `find_similar_images.py` and `cluster_2tier.py` in that directory. The launcher expects the classifier script to be named `cluster_2tier.py`.

Check Python and Tkinter, then start the app:

```powershell
python --version
python -m tkinter
python crustel_launcher_gui.py
```

On first launch, open **Settings** and configure the image folder, cache location, and database name, then save.

## Usage

1. Configure the image folder and database in Settings.
2. In the **Image Viewer** pane on the left, select a folder and double-click a tile to view an image. Use the navigation links to move between folders and subfolders.
3. Right-click an image or tile, or use the **Similar Search** controls, to find related images.
4. In the **Classification** pane on the right, run the classifier. Select an output folder in the tree to view its contents.

## Troubleshooting

- **The window closes immediately on startup:** Start the app from PowerShell with `python crustel_launcher_gui.py` and check the console for a traceback. Make sure the launcher files are from the same version.
- **A language change does not take effect:** Check that `locales\ja.json` and `locales\en.json` are present and saved as UTF-8.
- **`ModuleNotFoundError` when running search or classification:** Install the required external packages in the Python environment used by the launcher.

## License

Crustel is licensed under the [Apache License 2.0](LICENSE). Third-party components and model files may have their own licenses; see their respective sources for details.
