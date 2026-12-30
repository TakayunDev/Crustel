<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Image analysis and categories

With automatic analysis enabled, Crustel checks registered folders periodically while running. New photos are analyzed once their file sizes stabilize and the current analysis finishes.

Use the gear in **Image analysis** to select one or both options. Both are enabled by default.

- **Categories** tags images and groups similar ones.
- **Faces** detects faces and groups photos by person.

[![Analysis options on the last tutorial page](images/analysis-en.png)](images/analysis-en.png)

Choose **Start analysis** to process all registered folders. Choose **Done** on the last tutorial page to save your choices without running analysis.

Crustel analyzes images on your PC and does not upload them to the internet or external servers. Initial library and model downloads require an internet connection.


## Change how categories are grouped

Open **⋯** beside the category list to select a view. Crustel remembers the selection on restart. Use the magnifying glass to filter by name or original ID. Matches in subcategories also show their parent.

- **Standard** uses saved categories based on event, outfit and scenery tags. Run category analysis to update them using cached features.
- **People & framing** estimates the number of people from tags, then groups by composition. The estimate can differ from the number of detected faces.
- **Place & time** groups by setting, then by time of day.
- **Outfit** groups by clothing style, then by garment.

The three additional views use saved tags scoring at least 35%. No new inference is needed. Photos without enough evidence remain under **Unclassified**.

[Face groups, names and merges](faces.en.md) · [Models, translation and performance](settings.en.md)
