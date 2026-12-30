<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Cache and moving to another PC

## Face thumbnails

The cache stores up to 4,096 displayed or prefetched crops in `face_thumbnails.sqlite3`. Old crops may remain after an original changes or is deleted. Clearing analysis results or face group data removes the thumbnail database.

## Clear cache

[![Cache deletion options](images/cache-en.png)](images/cache-en.png)

Choose **File → Clear cache** and review the folder, item count and size before confirming. Wait for active analysis and searches to finish.

- **Downloaded models** keeps analysis results. Models download again when needed.
- **Analysis results** removes tags, categories, search embeddings and cached image metadata across models. Downloaded models stay on disk. Start analysis again to rebuild tags and categories.
- **Face group data** permanently deletes face boxes, IDs, group names, manual assignments and merges for all models.
- **Translation results** can be cleared for category names only, tags only, or all. The translation model and analysis results stay, so names and tags can be retranslated right away.

All options keep original photos, achievements and favorites. Clearing models, analysis results or translation results also keeps face groups and names.


## Move achievements and favorites to another PC

[![Export and import in the File menu](images/file-en.png)](images/file-en.png)

1. Choose **File → Export achievements and favorites…** and save the JSON file.
2. Copy the JSON and images to the new PC. Keep filenames and subfolders intact. Configure the same number of image folders in the same order.
3. Choose **File → Import achievements and favorites…** and check the folder mapping. Crustel pairs folders in the configured order. If records refer to folders removed from settings, select their new locations when prompted.

Import replaces achievement history, trophies, XP, favorites, viewing and exploration history, and cover choices. To undo it, import the automatic backup shown in the confirmation dialog.
The JSON stores folder names and relative image paths, so the drive and user name can change. Copy the images separately and run classification on the new PC as needed to rebuild the analysis database.

[Models, translation and performance](settings.en.md)
