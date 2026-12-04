# Tag System Click Testing Guide

## What to Test

1. **Start the app**: `python -m pickhero`
2. **Don't just close it immediately** - let it fully load
3. **Click on a song's "#Tags" button** (the clickable text next to the song name)
4. **A modal should open** showing all available tags
5. **Try clicking on a tag** (any of them) to toggle it
6. **Watch the console for debug output**

## Expected Debug Output

### When you click on a tag successfully:
```
✓ Clicked tag 'Blues' - toggling
```

### If the click doesn't hit the tag rects:
```
✗ Click at (847, 626) didn't hit any tag rects. Rects: [('Blues', 130, 166), ('Favorites', 170, 206), ...]
```

## The Issue

The OK button IS clickable (we confirmed this in previous testing), but the tags themselves don't respond to clicks. This tells us one of:

1. **The click position is wrong** - maybe the mouse coordinates are offset
2. **The rects are wrong** - maybe they're calculated at the wrong location
3. **The click isn't reaching the handler** - maybe another part of the code is consuming it

By seeing the debug output, we'll know which one it is.

## Steps to Get Debug Output

1. Run: `python -m pickhero`
2. Click on a song to select it
3. Click the "#Tags" button next to the song
4. Modal opens - try clicking on the first tag "Blues"
5. Copy the console output and share it

Please share the EXACT output from the console!
