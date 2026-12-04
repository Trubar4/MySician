# PickHero Tag System - User Guide

## What Was Fixed

✅ **panel_bg error** - App no longer crashes when creating new tags
✅ **Hotkey blocking** - Hotkeys (C, S, etc.) are blocked while dialogs are open
✅ **Song tagging modal** - Full implementation of song tagging feature
✅ **Tag display** - Songs now show their associated tags as badges
✅ **Clickable #Tags button** - Each song has an underlined, clickable #Tags button

## How to Use (Step by Step)

### Starting the App
```bash
python -m pickhero
```

### Feature 1: Creating and Managing Tags

1. **Open Tag Management**
   - Look at the bottom of the screen
   - Click the word "Tags" (it's underlined and clickable)

2. **Create a New Tag**
   - Click the **+** button at the bottom of the modal
   - Type your tag name (e.g., "Rock", "Blues", "Learning")
   - Press ENTER to create
   - **Important**: 
     - Tags are case-insensitive (you can't have both "rock" and "Rock")
     - Whitespace is automatically trimmed
     - No duplicates allowed

3. **Rename a Tag**
   - Find the tag you want to rename
   - Click the **rename** button next to it
   - Type the new name
   - Use arrow keys and backspace to edit
   - Press ENTER to confirm

4. **Delete a Tag**
   - Find the tag you want to delete
   - Click the **-** button next to it
   - **Note**: Songs in that tag become untagged (songs are not deleted)

5. **Close Tag Management**
   - Click the **OK** button

### Feature 2: Tagging Songs

1. **Open Song Tagger**
   - In the song list, find the song you want to tag
   - Click the **#Tags** button next to the song name
   - Modal opens showing all available tags

2. **Toggle Tags for a Song**
   - Blue background = tag is active for this song
   - White background = tag is not active for this song
   - Click any tag to toggle it on/off

3. **Save Changes**
   - Click the **OK** button
   - Changes are automatically saved

4. **View Current Tags**
   - After tagging, the song shows colored badge for each tag
   - Tags appear after the song name in the list

### Feature 3: Seeing Tags on Songs

- Each song shows all its tags as colored badges
- Format: Song Name  #Tag1  #Tag2  #Tag3
- Tags are sorted alphabetically
- Updated in real-time as you tag songs

## Keyboard Shortcuts During Dialogs

- **ESC** - Close dialog without saving changes
- **ENTER** - Confirm input or close dialog with OK
- **BACKSPACE** - Delete character while typing
- **Arrow Keys** - Move cursor while editing (rename only)

## Important Notes

### During Tag Dialogs
- Other hotkeys (C for Calibration, S for Songsterr, etc.) are **blocked**
- This prevents accidents like accidentally starting calibration mid-typing
- Only ESC and ENTER work while a dialog is open

### Tag Names
- Automatically converted to lowercase for storage
- Duplicates are case-insensitive (can't have "Rock" and "rock")
- Whitespace trimmed: " Rock  " becomes "rock"
- Max length: unlimited, but keep it reasonable

### Song Tags
- A song can have multiple tags
- Deleting a tag doesn't delete the song
- Deleting a tag removes it from all songs
- Creating a song tag creates it immediately if it doesn't exist

## Troubleshooting

### #Tags button not appearing?
- Make sure the app is fully loaded
- Try scrolling through the song list
- Rects should appear on render

### App crashes when clicking +?
- This was a known bug (panel_bg error) - should be fixed now
- Try restarting the app if you see errors

### Tags not saving?
- Tags are auto-saved to `~/.pickhero/tags.json`
- Check file permissions if on network drive
- Restart app to reload from disk

### Hotkeys still work while dialog open?
- If hotkeys work during dialog (they shouldn't)
- Close and reopen the app
- File a bug report with the specific key that's not being blocked

## File Locations

- Tags are saved in: `~/.pickhero/tags.json`
- Settings in: `~/.pickhero/config.json`
- Song data in: `~/.pickhero/` directory

## Tips

1. **Use consistent tag names** - decide on your naming convention (e.g., always lowercase)
2. **Tag as you learn** - it's easier to organize than to do it all at once
3. **Combine tag navigation** - use Shift+Left/Right arrow to switch between tag filters at the top
4. **Backup your tags** - keep a copy of `~/.pickhero/tags.json` for safety

## What's Next?

Planned features (not yet implemented):
- Color-coded tags (each tag gets its own color)
- Tag auto-complete when typing
- Keyboard shortcuts for tag operations
- Export tags with song metadata

---

**Version**: 1.0 - Complete tag system with UI
**Status**: Ready to use
**Tests**: All 16 tests passing
