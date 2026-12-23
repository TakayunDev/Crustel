<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel

[日本語](README.md) · [English](README.en.md)

Crustel is a Windows app for organizing screenshots and photos. Start with a favorite image to find similar shots, or browse by event or outfit.

**[Download for Windows](https://github.com/TakayunDev/Crustel/releases)**

## Get started

Crustel runs on 64-bit Windows. If you’re unsure which download to choose, start with the **CPU version**.

1. Under **Assets** on the download page, choose the file ending in `-windows-x64-cpu.zip`.
2. Right-click the ZIP file and choose **Extract All**.
3. Open the extracted folder and double-click **Crustel.exe**. If you move the app later, move the entire folder with it.

<details>
<summary>Use an NVIDIA graphics card to analyze images</summary>

The GPU version requires an NVIDIA driver compatible with CUDA 13.2.

Under **Assets**, download `CrustelSetup-…-gpu.exe` and all matching `-gpu-*.bin` files for the same version. Save them in one folder and run the installer.

</details>

## Open your images

In the first-launch tutorial, click **Set screenshot folder**, choose the folder containing your images and save. Crustel includes images in subfolders.

To change folders later, open **File → Settings**. Press **F1** to reopen the tutorial.

For faster CPU tagging, select **WD ViT v3 · CPU Lite (INT8)** under **File → Settings → Tagging model**. It reuses the standard WD ViT v3 download. Tag predictions can differ, so Crustel stores results separately.

If you just want to browse, you can skip classification for now.

## Find similar images

1. Click **Run Classifier**. Connect to the internet for the first run so Crustel can download what it needs.
2. Once classification finishes, right-click an image and choose **Find Similar Images**.
3. Double-click a match to see it at a larger size.

The first search may take a while as Crustel checks the colors and shapes in your images.

## Narrow your search and view details

- **Filter by tag** — Click a tag above the image. Hold Ctrl and click another tag to find images that match both.
- **Check when a photo was taken** — Select an image and click **Metadata** to see the date and camera name if recorded.
- **Visit a VRChat world page** — Right-click a screenshot and choose **Open VRChat world page**. This option appears when the screenshot contains world information.
- **Find images from the same world** — Right-click an image with VRChat world information and choose **Show Images from the Same World**. Results include images in other subfolders.

## Common controls

| Action | Control |
| --- | --- |
| Open a folder or image | Double-click or press Space twice on the selected item |
| Click the selected item | Space |
| Go back or up one level | Backspace |
| Resize thumbnails | Click − or + beside the percentage, use Ctrl + mouse wheel, or press Ctrl + `+` / `-` |
| View the previous or next image in single-image view | ← / → |
| Return to the grid from single-image view | Esc |

## Restore the default layout

Crustel remembers window positions, sizes and panel proportions when you exit. Search and classification panels that you detached reopen in separate windows.

Crustel also remembers thumbnail sizes separately for the viewer and similar image results.

Choose **File → Reset Layout** to dock all panels and restore the default layout and thumbnail sizes. Your image folder and theme stay the same.

## Related links

[Development guide](docs/development.en.md) · [Apache License 2.0](LICENSE)

Open **Help → Licenses** to see the licenses for the libraries Crustel uses.
