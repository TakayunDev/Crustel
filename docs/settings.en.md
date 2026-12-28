<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Models, translation and performance

## Choose models

Settings lets you choose models for tagging, face detection, face embeddings and natural language search. Face detection offers DeepGHS v1.4 S (default) and the lighter N. Face embeddings follow the tagging model by default or use a separate WD model. Run face analysis after changing face models. Groups and names are stored per embedding model. Natural language search offers SigLIP 2 Base at 224px (default) or [384px](https://huggingface.co/google/siglip2-base-patch16-384), with separate cached embeddings.

[![Model selectors in Settings](images/settings-en.png)](images/settings-en.png)

For faster CPU tagging, select **WD ViT v3 · CPU Lite (INT8)** under **File → Settings → Tagging model**. It reuses the standard WD ViT v3 download. Tag predictions can differ, so Crustel stores results separately.


## Japanese category titles

Choose **Category and tag translation model** in Settings.

| Model | Download | Use |
| --- | --- | --- |
| [ElanMT Tiny](https://huggingface.co/Mitsua/elan-mt-tiny-en-ja) | 34 MB | Translate distinctive tags in batches (default) |
| [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) | 1.5 GB | Generate descriptive titles |

Confirm the model size and destination before downloading. To retry, open **⋯** beside the category list. Images and tags stay on your PC. Original IDs appear while titles are unavailable.

Crustel stores titles per model in `category_names.sqlite3`. It regenerates titles only when the tag profile changes substantially. This does not change the groups or image files.

## Japanese tag translations

In the Japanese interface, select **翻訳** above the tags. Crustel translates visible tags first and retains the original English names. Cached translations can be removed separately under **File → Clear cache → Translation results**.

## Viewer performance

Choose **File → Settings → Viewer loading** to switch between Eco, Standard (auto), Fast and Custom. Standard uses available CPU threads and free memory at startup and when switching modes. Fast raises the limits, but Standard may perform better depending on storage and image size.

Open **Details** to see the effective settings. Custom lets you change thumbnail and metadata worker counts, prefetch distance in each direction, the prefetch memory budget and thumbnail cache size. Set either prefetch value to zero to disable prefetching. Metadata worker changes apply on the next folder scan.

[Cache and moving to another PC](cache.en.md)
