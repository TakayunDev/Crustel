<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Installation and setup

**[Download for Windows](https://github.com/TakayunDev/Crustel/releases)**

## Get started

Crustel uses one installer for CPU and GPU on 64-bit Windows.

1. Run `CrustelSetup-…exe` from **Assets**. For portable use, extract `-windows-x64.zip` and open `Crustel.exe`.
2. Choose CPU or NVIDIA GPU on first launch. GPU requires an NVIDIA driver supporting CUDA 13.2.
3. Stay online while Crustel downloads the libraries. Choose the same option to resume an interrupted download. Crustel downloads directly from PyTorch and PyPI and verifies SHA-256 hashes.

Use **File → Analysis libraries** to switch, repair, or remove an unused runtime. Restart Crustel after switching so translation uses the new runtime too.

## Open your images

On the first tutorial page, click **Add**, select your image folder and click **Save**. The second page lets you try analyzing sample images. Crustel includes images in subfolders.

Change folders under **File → Settings**. Press **F1** or click **?** for quick help and a link to the relevant online manual. Press **Esc** to close quick help or **Shift + F1** for the tutorial.

## Try analysis

[![Try analysis above the sample images](images/try-en.png)](images/try-en.png)

Use **Contents** to jump to a page or resume from your last visit. Check marks indicate completed exercises. **Show hint** highlights the next control. Try filtering by tag or date, searching by sentence, naming faces, and rotating photos. The similarity exercise compares color and layout. Practice names and rotations do not change your library.

Each time you open the tutorial, it displays up to four random photos from your library. Keep this in mind when sharing your screen. On page 2, click **Try analysis** to compute missing tags and face detections for the samples. Full library analysis is optional at the final step. Required models download on first use. Preview results are discarded on close and do not change library classifications.

[![Tag scores and face boxes after analysis](images/results-en.png)](images/results-en.png)

Crustel analyzes images on your PC and does not upload them to the internet or external servers. Initial library and model downloads require an internet connection.

If you just want to browse, you can skip classification for now.

[Image analysis and categories](analysis.en.md) · [Models, translation and performance](settings.en.md)
