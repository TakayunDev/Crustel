<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Search by tag, date or description

## Filter by date

Click the calendar icon beside tag search and choose a day to see its photos. Dots mark days with photos. Enable **Date range** and select two dates to include both endpoints. Choose **Today** for today’s photos. Select **All** to see the entire library. Dates come from VRChat filenames or, if unavailable, file modification dates.

[![Calendar for selecting dates](images/calendar-en.png)](images/calendar-en.png)


## Combine tags

- **Search by tag** — Type an English tag or a Japanese term such as 桜, 猫耳 or 青髪. The suggestions show Japanese aliases for tags in the built-in dictionary.
- **Filter by tag** — Click a tag above the image. Hold Ctrl and click another tag to find images that match both.
- **Exclude tags** — Shift-click a tag or prefix it with a minus sign. `sky -moon` requires sky and excludes moon. `-moon` alone finds analyzed photos without the moon tag.
- **Edit filters** — Press Enter or choose a suggestion to add a tag. Click a chip to switch between include (blue) and exclude (red). Use × to remove a chip, or the rightmost × to clear all. Backspace removes the last chip when the field is empty.

[![Filtering by solo and smile to find 12 pictures of a single smiling character](images/tags-en.png)](images/tags-en.png)


## Search by description or face name

- Enable **Natural language search**, describe a scene in Japanese or English and press Enter. The viewer ranks up to 200 images from all folders by similarity, including potentially weak matches. The first search downloads [Google SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) (~1.1 GB) and computes embeddings locally. Expand **Log** at the bottom to see the device, cached image count, throughput and estimated time remaining. Click the progress bar to stop. Subsequent searches reuse `semantic.sqlite3` and process only new, changed or unfinished images.
- **Search by face name** — In natural language search, type a face group name to show all its photos, or enter multiple names separated by spaces to find photos containing everyone. Try `Mina at the beach` to rank only Mina’s photos by scene. Groups with the same name are combined. Use `#12` to specify a group ID or `@A beach` for a single-character name in a sentence. Name-only searches do not load the search model.

[Face groups, names and merges](faces.en.md) · [Models, translation and performance](settings.en.md)

## Searching in the new layout

- Open the date range filter and select the beginning and end on the same calendar. The selected inclusive range is highlighted, and dates with photos are marked. Either boundary can be omitted or cleared individually.
- Hover over a photo in the gallery or use the Find similar photos button at the top of the single-photo viewer to start a similarity search directly.
- Choose a start page from the top-right menu for the Home button and new tabs.
- Drag quick-access items directly along the bar to reorder them. Pinned person pages display their representative portrait. Use the editor to reorder items that do not fit on the bar.

## Home slideshow

- Choose a theme from the photo panel: one year ago, on this day, favorites, memories, recent photos, person, world, search tags, song title, random, or For you.
- Settings include the 3–120 second interval, autoplay, shuffle, pause on hover, overlay information, fit mode, and monitor. Preferences are saved.
- □ fills the current window; ⛶ opens the OS full-screen mode. Press Esc to return. In fill-window mode, drag the photo area to move the window.
- The From a song title theme accepts a song title and matches it to local photo tags and world names using title words and related visual cues. If there is no strong match, the closest approximate candidates are shown using weaker text similarity and tag information.
- Follow current track title updates photo candidates when the media title changes. It neither analyzes audio nor synchronizes the slide interval with playback. When nothing is playing, ordinary memories are shown.
- Media sources: Windows media session (current session or application ID), local JSON/text file, or manual entry. JSON supports `title`, `artist`, `album`, `playing`, `artwork` (local image path); text uses title, artist, and album on separate lines. Windows access permissions and player support may prevent retrieval. Observe the source service terms.
