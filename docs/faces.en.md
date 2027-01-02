<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Face groups, names and merges

In **Image analysis**, open the gear menu, select **Faces** and click **Start analysis**. Select both options to analyze categories first and then faces. You can also run either option on its own. Right-click a face in the people list and choose **Rename person**, or select it and press **F2**. Edit the label directly and press Enter to save or Esc to cancel. Save a blank name to restore the number. Repeat after analyzing new images. Groups and names are stored per model in `face_groups.sqlite3` in the cache directory until you explicitly delete **Face group data**.

Run **Faces** once to upgrade existing albums. Face positions are re-detected with the new model, and names and merged groups are inherited from the nearest previous face in each photo. Each image has an ID and a detection count. Each detection has its own face ID, bounding box, face-detection confidence score and group ID. The same avatar in different photos has distinct face IDs.

## Browse and filter groups

With the face list focused, use **Alt+Left** and **Alt+Right** to revisit selections. The mouse back and forward buttons work over the list. **Backspace** returns directly from avatars to people. Reloading face data clears the history of up to 40 steps.

Use the magnifying glass to search by name or ID. Open **⋯** to filter by naming status or low photo count. Click the current sort label in the header to order by photo count, name, capture date, date added or group ID. ↑ means ascending and ↓ means descending. Capture dates use VRChat filenames when available and modification times otherwise. Face cards wrap by default. Use **⋯ → Grid** to toggle wrapping and Ctrl + wheel to resize them.

[![Named face groups](images/faces-en.png)](images/faces-en.png)

Right-click **Choose cover** to pin a face or restore automatic selection. In **Organize**, the reference stays visible above the list. Check similar groups and confirm the merge. A yellow ! marks groups below the configured photo threshold.

Choose **Similarity** to rank groups by the similarity of their average face features to the selected group. With no selection, the largest group with cached features is used. Percentages indicate similarity, not classification accuracy. Click again to restore the previous order.

Use **⋯** in the face list to set the merge warning threshold (default: fewer than three distinct photos per group). You can also hide groups below the threshold from the strip. Both settings persist across restarts.


## Multiple avatars for one person

**Person and avatar names** are stored separately. For example, the person “Raf” can have avatars called “Sky” and “Snow”. In **Organize avatars**, select a group and click **Edit avatar name**, or right-click an individual avatar card. Save an empty value to remove only the avatar name. Press **F2** in either avatar view to edit the avatar name.

The face list groups by person name and also supports searches by avatar name. New groups created by splitting start with a blank avatar name. Merging keeps the destination avatar name. Undoing a merge restores the original names.

Select one person or avatar and click **Organize avatars** at the top of the viewer. You can also open it from the face context menu. Click **Photos** to return. Switch groups by clicking an avatar in the face list in Image Analysis. Each confirmed edit is saved immediately. Use **Ctrl+Z** to undo splits, moves and merges and **Ctrl+Y** to redo them before closing the workspace. A new edit clears the redo history.

- **Select similar**. Click a reference face to select matches at 86% similarity or higher. Use **Minimum similarity** to change the cutoff. Moving the slider replaces the selection. Adjust with Ctrl-click, Shift-click or Space. Leave at least one face behind and click or drop onto **+ Split into another avatar**.
- Drop onto another avatar of the same person in the face list or in the bottom panel that appears while dragging. The panel ranks destinations by average similarity to the selected faces and keeps the order fixed during the drag. Hover near either edge of the panel to scroll. You can also use **Move to…**. Moving all faces merges the whole group, including hidden photos. Linking or merging matching names skips the name warning.
- **Auto split** uses cached features. Move **Split detail** to the right for stricter matching. Changing the slider rebuilds the preview and replaces manual adjustments. Click a candidate thumbnail, adjust the selection and click **Update candidate**. Removed faces go to group 1, or group 2 if editing group 1. The confirmation button shows how many groups the current avatar will become. For example, splitting one of 19 avatars into four changes the person total from 19 to 22. Nothing is saved until you click **Split into 4 avatars**. Group 1 keeps the original ID and each remaining group becomes a new avatar with the same name.
- **Merge avatars**. In the new layout, switch between Select similar, Auto split and Merge avatars using the menu at the top of avatar management. Choose the avatar you want to keep from the destination selector. The highlighted destination card updates its portrait, name and ID. Select one or more source avatars below, review the resulting photo count and click **Merge into this avatar** beside the destination, or press Ctrl+Enter. Hidden photos are included.
- **Clear avatar assignment**. In the new layout, select incorrectly merged faces in Select similar and move them into the same person's Unclassified avatar, creating it if needed. The person name and photos are preserved. Undo and redo work with Ctrl+Z/Ctrl+Y.
- **Remove from person**. Select one or more avatars in the management list to clear their person assignments. Avatar names, details, face detections and photos remain intact. Reassign them from the list of unnamed people.
- **Avatar details**. Click to select an avatar in the management list, Ctrl or Shift-click to select multiple, and double-click to open Select similar. Edit the avatar name, original avatar name and features in the right-hand panel. Unnamed avatars can save group-specific details. In batch editing, only fields marked Apply change; other existing values are preserved. Save or switch selection to save changes. Opening Merge avatars with multiple avatars selected carries them into the merge screen.
- **Full photos** switches the thumbnails. Photos containing multiple faces retain individual crops. Double-click to view the original with the selected face marked.

### Sort unclassified faces

New faces are compared with individual examples, first to identify a person and then an avatar. Uncertain people remain unnamed. If the person is clear but the avatar is ambiguous, the face goes into that person's **Unclassified** group. This label excludes the group from reference examples. Manual moves, splits and merges receive more weight than new automatic assignments.

1. Open **Organize avatars** and click **Sort unclassified**. This appears when the person has both an Unclassified group and another avatar. To review an existing group, set its avatar name to **Unclassified**.
2. Select a row to compare the source and destination. Double-click a thumbnail to see the original. Suggestions are checked by default. Check additional review rows as needed. Unmatched faces stay in the source group.
3. Click **Move checked faces**. Use **Ctrl+Z** before closing the editor to undo the batch.

To review one destination, select it in **Organize avatars** and click **Candidates for this avatar**. If there is no unclassified group and exactly one group has no avatar name, candidates come from that group. Only faces whose best match is this avatar appear. Compare the thumbnails with the reference photos, click the faces you want and choose **Move checked faces**. **Include review items** shows less certain matches. Hiding them also removes them from the selection.

Suggestions require an adjusted similarity of at least 85% and a lead of at least four percentage points. Person identification on new photos requires 88% and the same lead over the next person. These scores measure similarity, not accuracy.

New scans record color and contrast around the neckline, shoulders and chest when the upper body is visible. Clothing helps distinguish avatars of the same person only when both photos have usable clothing features. Existing photos still work with face features alone. Run a full face analysis to add clothing features to older photos.

### Add an avatar to a person

1. Name the first avatar with **F2**.
2. Hover over another avatar in the face list and press **F3**.
3. Select the named group and click **Save as another avatar of this person**. Only the name is copied. Both groups keep their IDs, covers and separate classifications. Enter and **Merge faces** merge the groups instead.

Groups with the same name share one person card. The count excludes duplicate photos. Unnamed groups remain separate. Click a card for all photos, or click its number badge to choose avatars. Ctrl-click to select several. Choose **All** to reset the filter.

Double-click a card or right-click **Manage avatars** to work with individual groups. Press **Backspace** or use the back button to return to people. **F2** edits the person name in the people list and the avatar name in the avatar view. To change the person for one avatar, right-click it and choose **Rename person**. The comparison ignores case and character width. Give different people distinct names in the avatar view.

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

## People and original avatar names in the new layout

- Co-photographed people wrap to multiple rows. Checkmarks and the selected names indicate the active filters. Right-click, Ctrl-click or middle-click a person to open their profile in another tab.
- After naming an avatar, right-click its portrait on the person's photo page and choose Avatar details to enter the original avatar name and features. Avatars with the same name share this association.
- Person merging can search names, avatar names, original names, features, IDs and image tags. Multiple words, such as furry maid, are supported. Image tags describe the whole photo; verify the person before merging.
- Sort the people list by photo count, name or most recent capture date. The selected order is saved.
