<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Face groups, names and merges

In **Image analysis**, open the gear menu, select **Faces** and click **Start analysis**. Select both options to analyze categories first and then faces. You can also run either option on its own. Right-click a face and choose **Rename**, or select it and press **F2**. Edit the label directly and press Enter to save or Esc to cancel. Save a blank name to restore the number. Repeat after analyzing new images. Groups and names are stored per model in `face_groups.sqlite3` in the cache directory until you explicitly delete **Face group data**.

Run **Faces** once to upgrade existing albums. Face positions are re-detected with the new model, and names and merged groups are inherited from the nearest previous face in each photo. Each image has an ID and a detection count. Each detection has its own face ID, bounding box, face-detection confidence score and group ID. The same avatar in different photos has distinct face IDs.

## Browse and filter groups

Use the magnifying glass to search by name or ID. Open **⋯** to filter by naming status or low photo count. Click the current sort label in the header to order by photo count, name, capture date, date added or group ID. ↑ means ascending and ↓ means descending. Capture dates use VRChat filenames when available and modification times otherwise. Face cards wrap by default. Use **⋯ → Grid** to toggle wrapping and Ctrl + wheel to resize them.

[![Named face groups](images/faces-en.png)](images/faces-en.png)

Right-click **Choose cover** to pin a face or restore automatic selection. In **Organize**, the reference stays visible above the list. Check similar groups and confirm the merge. A yellow ! marks groups below the configured photo threshold.

Choose **Similarity** to rank groups by the similarity of their average face features to the selected group. With no selection, the largest group with cached features is used. Percentages indicate similarity, not classification accuracy. Click again to restore the previous order.

Use **⋯** in the face list to set the merge warning threshold (default: fewer than three distinct photos per group). You can also hide groups below the threshold from the strip. Both settings persist across restarts.


## Multiple avatars for one person

1. Name the first avatar with **F2**.
2. Hover over another avatar in the face list and press **F3**.
3. Select the named group and click **Save as another avatar of this person**. Only the name is copied. Both groups keep their IDs, covers and separate classifications. Enter and **Merge faces** merge the groups instead.

This enables **⋯ → Include photos of avatars with the same name**. Select either avatar to see photos from both groups without duplicates. Ctrl-click another person to find photos of them together. Disable this option to view a single avatar. The name comparison ignores case and character width. Give different people distinct names. Renaming one group leaves the other names unchanged.

## Name groups and remove detections

Right-click a face box in single-image view to rename its group inline or choose **Add to existing face group** to move just that detection. The same command in the face strip merges the entire group. Search by name or `#groupID`, use the arrow keys to select a destination, and press Enter to confirm or Esc to cancel.

[![Face markers in single-image view](images/face-view-en.png)](images/face-view-en.png)

Press **F3** to choose an existing group. Hover over a face box to move just that face, or hover over a thumbnail in the face list to merge the entire group. F3 also works on the current keyboard item. Renaming preserves the scroll position.

Hover over a face box or a face thumbnail and press **F2** to rename the group. Press Enter to save or Esc to cancel.

Right-click a face box to **Delete this face detection**, or a thumbnail in the face strip to **Delete face group**. Photos stay intact. The next face analysis rechecks affected photos even without a full rebuild. Faces you kept retain their IDs and assignments. Deleted faces are eligible for detection again and receive new face IDs if detected.


## Review faces in sequence

Open **⋯ → Review faces in sequence**. Compare the unnamed group on the left with the fixed reference on the right. Press **1–4** or **5–8** to view the original photos. **Esc** returns to the comparison.

- **Right** merges the entire left group into the right group immediately.
- **Left** records a different person and hides that pair from future suggestions. Use **⋯ → Manage different people** to remove one or more decisions.
- **Down** defers the pair until after the other candidates for that person next time.
- **Enter** resumes when the reference person changes.
- **Ctrl+Z** reverses one decision at a time until you close the review window.

## Organize unnamed faces

Open **⋯ → Organize unnamed faces** to compare unnamed groups with named groups using cached features. Sort by source or destination and use Space to toggle a row. Select all, clear all or select only automatic candidates. Review candidates require confirmation. The undo button reverses the last batch together.

## Merge and filter groups

If an avatar appears in several groups, Ctrl-click those groups and choose **Merge faces** from the filter bar or context menu. Select the group whose name and ID you want to keep. The merge includes filtered-out photos. Use **↶** to undo the latest merge before reloading or rerunning analysis. Photos and individual face IDs stay intact.

Scroll horizontally to browse faces or collapse the strip using its heading. The selected analysis options and collapsed state are saved on exit. Select faces and a category to combine them. Click a filter to remove it or **Clear** to remove all filters. Ctrl-click groups to find photos containing all of them. Shift-click selects a range. Use the count field to filter by detected faces, clearing group selection to find zero-face photos. In single-photo view, toggle **Faces** to show subtle corner marks. Hover over a face to see its outline, name and face ID. This preference persists across restarts. Click inside a face box to clear filters and see all photos in that group. Detection counts can differ from actual headcounts.

[Similarity Picker](similar.en.md)
