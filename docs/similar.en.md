<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Similarity Picker

1. Click **Start analysis**. Connect to the internet for the first run so Crustel can download what it needs.
2. Hover over a thumbnail and click the magnifying glass at the top right. Click the same icon on a match to search from that image.
3. Double-click a match to see it at a larger size. Use the history thumbnails or arrows to revisit results and their settings.

[![Reference image and results ranked by similarity](images/similar-en.png)](images/similar-en.png)

Open **Balanced** to choose a preset. Color emphasizes color distribution, Composition emphasizes brightness patterns and edges, Outfit emphasizes clothing tags, and Mood emphasizes lighting, weather and scenery tags. Choosing a preset adjusts the tag weight and reruns the current search. You can combine presets with the existing filters.


## Avatar preset

**Avatar** detects up to eight faces per image with an anime face-detection model (DeepGHS `deepghs/anime_face_detection`, MIT; downloaded on first use) and compares the closest pair of head crops with the WD model. It compares cropped features and hair and eye tags with a default tag weight of 20%. Small or occluded faces can still be missed or duplicated. Searches fall back to tags when the query has no detectable face. Clearing the cache removes the saved features in `avatar_features.sqlite3`.

The picker reuses facial features already computed by face analysis with the same model.

## History and search settings

Use the stack icon at the right of the history strip to switch between one and two rows. Searching from a result shows the chain length beside the thumbnails.

Use the gear to adjust the tag weight and result count, then click the magnifying glass beside the search field to run the search again. Hover over the exploration mode to see its filters. The buttons below the results open the viewer, copy selected files to the output folder, and toggle the log.

The first search may take a while as Crustel checks the colors and shapes in your images.

[Face groups, names and merges](faces.en.md)
