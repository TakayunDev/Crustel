<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel

[日本語](README.md) · [English](README.en.md)

Crustel is a Windows app for organizing screenshots and photos. Start with a favorite image to find similar shots, or browse by event or outfit.

**[Download for Windows](https://github.com/TakayunDev/Crustel/releases)**

## Get started

Crustel uses one installer for CPU and GPU on 64-bit Windows.

1. Run `CrustelSetup-…exe` from **Assets**. For portable use, extract `-windows-x64.zip` and open `Crustel.exe`.
2. Choose CPU or NVIDIA GPU on first launch. GPU requires an NVIDIA driver supporting CUDA 13.2.
3. Stay online while Crustel downloads the libraries. Choose the same option to resume an interrupted download. Crustel downloads directly from PyTorch and PyPI and verifies SHA-256 hashes.

Use **File → Analysis libraries** to switch, repair, or remove an unused runtime. Changes apply to the next analysis.

## Open your images

On the first tutorial page, click **Add**, select your image folder and click **Save**. The second page lets you try analyzing sample images. Crustel includes images in subfolders.

To change folders later, open **File → Settings**. Press **F1** to reopen the tutorial.

Use **Contents** to jump to a page or resume from your last visit. Check marks indicate completed exercises. **Show hint** highlights the next control. Try filtering by tag or date, searching by sentence, naming faces, and rotating photos. The similarity exercise compares color and layout. Practice names and rotations do not change your library.

Each time you open the tutorial, it displays up to four random photos from your library. Keep this in mind when sharing your screen. Click **Analyze tutorial images only** to compute missing tags and face detections for the samples. Full library analysis is optional at the final step. Required models download on first use. Preview results are discarded on close and do not change library classifications.

For faster CPU tagging, select **WD ViT v3 · CPU Lite (INT8)** under **File → Settings → Tagging model**. It reuses the standard WD ViT v3 download. Tag predictions can differ, so Crustel stores results separately.

If you just want to browse, you can skip classification for now.

Choose **File → Settings → Viewer loading** to switch between Eco, Standard (auto), Fast and Custom. Standard uses available CPU threads and free memory at startup and when switching modes. Fast raises the limits, but Standard may perform better depending on storage and image size.

Open **Details** to see the effective settings. Custom lets you change thumbnail and metadata worker counts, prefetch distance in each direction, the prefetch memory budget and thumbnail cache size. Set either prefetch value to zero to disable prefetching. Metadata worker changes apply on the next folder scan.

## Change how categories are grouped

Open **⋯** beside the category list to select a view. Crustel remembers the selection on restart. Use the magnifying glass to filter by name or original ID. Matches in subcategories also show their parent.

- **Standard** uses saved categories. In Japanese, choose **Category and tag translation model** in Settings. [ElanMT Tiny](https://huggingface.co/Mitsua/elan-mt-tiny-en-ja) (default, about 34 MB) translates distinctive tags in batches. [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) (about 1.5 GB) generates photo titles. Both run locally. The app asks before downloading missing models. Retry from **⋯** beside the category list. In the Japanese UI, **翻訳** beside Tags adds searchable Japanese names alongside the original tags. Existing aliases are reused and the selected model translates remaining tags. Titles are cached per model in `category_names.sqlite3` until the tag profile changes substantially. Clear them separately for category names or tags under **File → Clear cache → Translation results**, keeping the translation model and analysis results for retranslation. Original IDs remain visible if generation is unavailable. Analysis compares the main event and clothing tags and groups scenery by setting. Run ordinary category analysis to update existing labels using cached features.
- **People & framing** estimates the number of people from tags, then groups by composition. The estimate can differ from the number of detected faces.
- **Place & time** groups by setting, then by time of day.
- **Outfit** groups by clothing style, then by garment.

The three additional views use saved tags scoring at least 35%. No new inference is needed. Photos without enough evidence remain under **Unclassified**.

## Find similar images

1. Click **Run Classifier**. Connect to the internet for the first run so Crustel can download what it needs.
2. Hover over a thumbnail and click the magnifying glass at the top right. Click the same icon on a match to search from that image.
3. Double-click a match to see it at a larger size. Use the history thumbnails or arrows to revisit results and their settings.

Open **Balanced** to choose a preset. Color emphasizes color distribution, Composition emphasizes brightness patterns and edges, Outfit emphasizes clothing tags, and Mood emphasizes lighting, weather and scenery tags. Choosing a preset adjusts the tag weight and reruns the current search. You can combine presets with the existing filters.

Settings lets you choose models for tagging, face detection, face embeddings and natural language search. Face detection offers DeepGHS v1.4 S (default) and the lighter N. Face embeddings follow the tagging model by default or use a separate WD model. Run face analysis after changing face models. Groups and names are stored per embedding model. Natural language search offers SigLIP 2 Base at 224px (default) or [384px](https://huggingface.co/google/siglip2-base-patch16-384), with separate cached embeddings.

**Avatar** detects up to eight faces per image with an anime face-detection model (DeepGHS `deepghs/anime_face_detection`, MIT; downloaded on first use) and compares the closest pair of head crops with the WD model. It compares cropped features and hair and eye tags with a default tag weight of 20%. Small or occluded faces can still be missed or duplicated. Searches fall back to tags when the query has no detectable face. Clearing the cache removes the saved features in `avatar_features.sqlite3`.

In **Image analysis**, open the gear menu, select **Faces** and click **Start analysis**. Select both options to analyze categories first and then faces. You can also run either option on its own. Right-click a face and choose **Rename**, or select it and press **F2**. Edit the label directly and press Enter to save or Esc to cancel. Save a blank name to restore the number. Repeat after analyzing new images. Groups and names are stored per model in `face_groups.sqlite3` in the cache directory until you explicitly delete **Face group data**.

Run **Faces** once to upgrade existing albums. Face positions are re-detected with the new model, and names and merged groups are inherited from the nearest previous face in each photo. Each image has an ID and a detection count. Each detection has its own face ID, bounding box, face-detection confidence score and group ID. The same avatar in different photos has distinct face IDs.

Use the magnifying glass to search by name or ID. Open **⋯** to filter by naming status or low photo count, and sort by count, name, capture date or the order images entered the face database. Capture dates use VRChat filenames when available and modification times otherwise. Use **Grid** to wrap cards and Ctrl + wheel to resize them.

Right-click **Choose cover** to pin a face or restore automatic selection. In **Organize**, the reference stays visible above the list. Check similar groups and confirm the merge. A yellow ! marks groups below the configured photo threshold.

Choose **Similarity** to rank groups by the similarity of their average face features to the selected group. With no selection, the largest group with cached features is used. Percentages indicate similarity, not classification accuracy. Click again to restore the previous order.

Use the gear in the face list to set the merge warning threshold (default: fewer than three distinct photos per group). You can also hide groups below the threshold from the strip. Both settings persist across restarts.

Right-click a face box in single-image view to rename its group inline or choose **Add to existing face group** to move just that detection. The same command in the face strip merges the entire group. Search by name or `#groupID`, use the arrow keys to select a destination, and press Enter to confirm or Esc to cancel.

Hover over a face box or a face thumbnail and press **F2** to rename the group. Press Enter to save or Esc to cancel.

Right-click a face box to **Delete this face detection**, or a thumbnail in the face strip to **Delete face group**. Photos stay intact. The next face analysis rechecks affected photos even without a full rebuild. Faces you kept retain their IDs and assignments. Deleted faces are eligible for detection again and receive new face IDs if detected.

If an avatar appears in several groups, Ctrl-click those groups and choose **Merge faces** from the filter bar or context menu. Select the group whose name and ID you want to keep. This permanent change includes filtered-out photos. Photos and individual face IDs stay intact.

Scroll horizontally to browse faces or collapse the strip using its heading. The selected analysis options and collapsed state are saved on exit. Select faces and a category to combine them. Click a filter to remove it or **Clear** to remove all filters. Ctrl-click groups to find photos containing all of them. Use the count field to filter by detected faces, clearing group selection to find zero-face photos. In single-photo view, toggle **Faces** to show subtle corner marks. Hover over a face to see its outline, name and face ID. This preference persists across restarts. Click inside a face box to clear filters and see all photos in that group. Detection counts can differ from actual headcounts.

Use the stack icon at the right of the history strip to switch between one and two rows. Searching from a result shows the chain length beside the thumbnails.

Use the gear to adjust the tag weight and result count, then click the magnifying glass beside the search field to run the search again. Hover over the exploration mode to see its filters. The buttons below the results open the viewer, copy selected files to the output folder, and toggle the log.

The first search may take a while as Crustel checks the colors and shapes in your images.

## Narrow your search and view details

Click the calendar icon beside tag search and choose a day to see its photos. Dots mark days with photos. Enable **Date range** and select two dates to include both endpoints. Choose **Today** for today’s photos. Select **All** to see the entire library. Dates come from VRChat filenames or, if unavailable, file modification dates.

- Enable **Natural language search**, describe a scene in Japanese or English and press Enter. The viewer ranks up to 200 images from all folders by similarity, including potentially weak matches. The first search downloads [Google SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) (~1.1 GB) and computes embeddings locally. Expand **Log** at the bottom to see the device, cached image count, throughput and estimated time remaining. Click the progress bar to stop. Subsequent searches reuse `semantic.sqlite3` and process only new, changed or unfinished images.
- **Search by face name** — In natural language search, type a face group name to show all its photos, or enter multiple names separated by spaces to find photos containing everyone. Try `Mina at the beach` to rank only Mina’s photos by scene. Groups with the same name are combined. Use `#12` to specify a group ID or `@A beach` for a single-character name in a sentence. Name-only searches do not load the search model.
- **Search by tag** — Type an English tag or a Japanese term such as 桜, 猫耳 or 青髪. The suggestions show Japanese aliases for tags in the built-in dictionary.
- **Filter by tag** — Click a tag above the image. Hold Ctrl and click another tag to find images that match both.
- **Check when a photo was taken** — Select an image and click the info icon (ⓘ) above the grid to see the date and camera name if recorded.
- **Copy image** — Right-click to copy the full-resolution image to the clipboard.
- **Open in default app** — Right-click and select **Open → Open in default app**.
- **Visit a VRChat world page** — Right-click a screenshot and choose **Open → Open VRChat world page**. This option appears when the screenshot contains world information.
- **Find images from the same world** — Right-click an image with VRChat world information and choose **Related images → Show Images from the Same World**. Results include images in other subfolders.

## Common controls

| Action | Control |
| --- | --- |
| Open a folder or image | Double-click or press Space twice on the selected item |
| Click the selected item | Space |
| Go back or up one level | Backspace |
| Resize thumbnails | Click − or + beside the percentage, use Ctrl + mouse wheel, or press Ctrl + `+` / `-` |
| View the previous or next image in single-image view | ← / → |
| Rotate the single-image view by 90° without changing the file | Use the rotation buttons, R for clockwise or Shift + R for counterclockwise |
| Return to the grid from single-image view | Esc |

## Clear cache

Choose **File → Clear cache** and review the folder, item count and size before confirming. Wait for active analysis and searches to finish.

- **Downloaded models** keeps analysis results. Models download again when needed.
- **Analysis results** removes tags, categories, search embeddings and cached image metadata across models. Downloaded models stay on disk. Start analysis again to rebuild tags and categories.
- **Face group data** permanently deletes face boxes, IDs, group names, manual assignments and merges for all models.
- **Translation results** can be cleared for category names only, tags only, or all. The translation model and analysis results stay, so names and tags can be retranslated right away.

All options keep original photos, achievements and favorites. Clearing models, analysis results or translation results also keeps face groups and names.

## Move achievements and favorites to another PC

1. Choose **File → Export achievements and favorites…** and save the JSON file.
2. Copy the JSON and images to the new PC. Keep filenames and subfolders intact. Configure the same number of image folders in the same order.
3. Choose **File → Import achievements and favorites…** and check the folder mapping. Crustel pairs folders in the configured order. If records refer to folders removed from settings, select their new locations when prompted.

Import replaces achievement history, trophies, XP, favorites, viewing and exploration history, and cover choices. To undo it, import the automatic backup shown in the confirmation dialog.
The JSON stores folder names and relative image paths, so the drive and user name can change. Copy the images separately and run classification on the new PC as needed to rebuild the analysis database.

## Restore the default layout

Crustel remembers window positions, sizes and panel proportions when you exit. Search and classification panels that you detached reopen in separate windows.

Crustel also remembers thumbnail sizes separately for the viewer and similar image results.

Choose **File → Reset Layout** to dock all panels and restore the default layout and thumbnail sizes. Your image folder and theme stay the same.

## Related links

[Development guide](docs/development.en.md) · [Apache License 2.0](LICENSE)

Open **Help → Licenses** to see the licenses for the libraries Crustel uses.
