<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Third-party licenses

## Desktop application

Crustel's own code uses the [Apache License 2.0](https://github.com/TakayunDev/Crustel/blob/main/LICENSE). For third-party terms, open **Help → Licenses** in the Windows app. The packaged catalog is in `_internal/licenses.json`.

- **Qt, PySide6 and Shiboken6** use [LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html). See `licenses/Qt-LGPL.txt` for replacement instructions and `licenses/sources/` for the corresponding upstream archives. [Build instructions](development.en.md).
- **PyTorch and TorchVision** are downloaded for the selected runtime. Keep the notices and licenses shipped with the wheels. GPU libraries have separate [NVIDIA terms](https://docs.nvidia.com/cuda/eula/).
- **tqdm** includes MIT and MPL 2.0 code. See [upstream source distributions](https://pypi.org/project/tqdm/#history) for the version listed in the app.

## Downloaded models

The application retrieves weights from the publishers. The table covers the built-in choices. Check the exact revision before redistribution, including any custom models.

| Purpose | Publisher and model card | Declared license |
| --- | --- | --- |
| Tags and face features | [SmilingWolf/wd-vit-tagger-v3](https://huggingface.co/SmilingWolf/wd-vit-tagger-v3) | Apache-2.0 |
| Tags and face features | [SmilingWolf/wd-swinv2-tagger-v3](https://huggingface.co/SmilingWolf/wd-swinv2-tagger-v3) | Apache-2.0 |
| Tags and face features | [SmilingWolf/wd-convnext-tagger-v3](https://huggingface.co/SmilingWolf/wd-convnext-tagger-v3) | Apache-2.0 |
| Face detection (S / N) | [deepghs/anime_face_detection](https://huggingface.co/deepghs/anime_face_detection) | MIT |
| Natural language search | [google/siglip2-base-patch16-224](https://huggingface.co/google/siglip2-base-patch16-224) | Apache-2.0 |
| Natural language search | [google/siglip2-base-patch16-384](https://huggingface.co/google/siglip2-base-patch16-384) | Apache-2.0 |
| Translation | [Mitsua/elan-mt-tiny-en-ja](https://huggingface.co/Mitsua/elan-mt-tiny-en-ja) | CC BY-SA 4.0 |
| Translation | [Qwen/Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) | Apache-2.0 |

CPU INT8 uses the same WD ViT v3 weights. For [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) redistribution, include the license, retain applicable notices and identify changed files. Keep the copyright and permission notices with copies of MIT software.

**ElanMT Tiny** is by ELAN MITSUA Project / Abstract Engine. [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) permits commercial use. When sharing the material, credit the creators, link to the license and indicate changes. When sharing adaptations, apply the same or a compatible license. This applies to the model and its adaptations, not automatically to the application or every translation.

## Documentation

The site uses [Material for MkDocs](https://github.com/squidfunk/mkdocs-material). [Copyright and full MIT license](material-license.txt).
