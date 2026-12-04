"""
# Tag System Implementation for MySician

## Overview

The tag system allows users to organize songs into collections. Each song can belong to:
- **Multiple tags** — a song can be in several tags simultaneously
- **No tags** — untagged songs (shown as "nicht zugeordnet")
- **All songs** — viewing all songs from all tags together

## Architecture

### 1. Tag Index (`pickhero/tags/tag_index.py`)

Thread-safe storage for tag definitions and song-to-tag mappings.

**Data Structure:**
```json
{
  "version": 1,
  "tags": {
    "Rock": {
      "created": 1234567890.0,
      "songs": ["C:\\path\\to\\song1.gp5", "C:\\path\\to\\song2.gp5"]
    },
    "Practice": {
      "created": 1234567900.0,
      "songs": ["C:\\path\\to\\song1.gp5"]  // Can appear in multiple tags
    }
  },
  "untagged": ["C:\\path\\to\\song3.gp5"]  // Songs not in any tag
}
```

**Key Methods:**
- `create_tag(name)` — Create a new tag
- `delete_tag(name)` — Delete a tag, move songs back to untagged
- `add_song_to_tag(tag_name, song_path)` — Add song to tag
- `remove_song_from_tag(tag_name, song_path)` — Remove from tag
- `get_songs_in_tag(tag_name)` — Get all songs in a tag
- `get_tags_for_song(song_path)` — Get all tags containing a song
- `save()` / `load()` — Persist to disk

### 2. Tag Manager (`pickhero/ui/tag_manager.py`)

High-level UI logic for tag navigation and manipulation.

**Key Features:**
- Tracks current active tag (or None for "All" mode)
- Manages tag creation input
- Filters song list by selected tag
- Provides display lists for tag chips

### 3. Integration with MenuScreen

Modifications to `pickhero/ui/menu.py`:

**New Attributes:**
```python
self._tag_manager = TagManager()  # Initialize in __init__
self._tag_chips: list[chips.Chip] = []  # Visual chip display
self._tag_input_active = False  # True when creating a tag
```

**Modified Methods:**
- `_apply_filter()` — Filter by current tag + existing filters
- `_get_visible_files()` — Use tag manager to get songs
- `_handle_key_input()` — Add keys for tag operations
- `_render()` — Draw tag chips and creation box

## Usage in Menu

### Display Modes

1. **"Alles" (All Songs)**
   - Shows all songs from all tags + untagged
   - Sort and filter apply to all songs

2. **Specific Tag**
   - Shows only songs in that tag
   - Sort and filter apply to songs in that tag

3. **Untagged/Nicht zugeordnet**
   - Shows songs not in any tag
   - Useful for organizing new imports

### Keyboard Shortcuts (Proposed)

- **`T`** — Toggle tag panel (show/hide tags)
- **`Ctrl+T`** — Create new tag
- **`Ctrl+M`** — Move selected song to tag (opens tag picker)
- **`Ctrl+D`** — Remove song from current tag
- **`Arrow Keys`** — Navigate between tags
- **`Enter`** — Confirm tag creation
- **`Esc`** — Cancel tag creation

### Visual Layout

```
┌─ MySician ──────────────────────────────────────────┐
│                                                     │
│ Tags:  [All]  [Rock]  [Practice]  [Metal]  [+ New] │
│                                                     │
│ Song List:                                          │
│  Song 1 - "Best %" "Name A-Z" "Added"              │
│  Song 2 - Tuning: E A D G B E (1 track)            │
│  Song 3                                             │
│                                                     │
│ Shortcuts: T=toggle tags  Ctrl+T=new tag           │
│            Ctrl+M=move   Ctrl+D=remove             │
└─────────────────────────────────────────────────────┘
```

## Examples

### Create a Tag

```python
manager = TagManager()
manager.start_creating_tag()
manager.add_text_to_tag_name("R")
manager.add_text_to_tag_name("o")
manager.add_text_to_tag_name("c")
manager.add_text_to_tag_name("k")
manager.finish_creating_tag()  # Creates "Rock" tag
manager.save()
```

### Add Song to Tag

```python
manager = TagManager()
song_path = Path("C:\\music\\song.gp5")
manager.add_song_to_tag(song_path, "Rock")
manager.save()
```

### View Songs in a Tag

```python
manager = TagManager()
manager.set_current_tag("Rock")
songs = manager.get_visible_songs(all_songs)
```

### View All Songs

```python
manager = TagManager()
manager.set_current_tag(None)  # None = "All"
songs = manager.get_visible_songs(all_songs)
```

## Implementation Steps

### Phase 1: Core Data Model (DONE)
✓ Create `pickhero/tags/tag_index.py` with thread-safe storage
✓ Create `pickhero/tags/tag_manager.py` for UI logic

### Phase 2: MenuScreen Integration (TODO)
- Add `_tag_manager` to MenuScreen.__init__
- Modify `_apply_filter()` to include tag filtering
- Modify `_display_files` property to use tag filtering
- Add tag chip rendering to `render()`
- Add keyboard shortcuts for tag operations

### Phase 3: Tag Creation UI (TODO)
- Add visual input box for new tag creation
- Handle keyboard input while in creation mode
- Display feedback (success/error messages)

### Phase 4: Song Management UI (TODO)
- Show current tags for selected song
- Add UI to move song between tags
- Add UI to remove song from tags
- Add UI to bulk-assign tags to multiple songs

### Phase 5: Testing & Polish (TODO)
- Write unit tests for TagIndex
- Write tests for tag filtering
- Handle edge cases (empty tags, special characters)
- Performance optimization if needed

## Edge Cases

1. **Song Deletion**
   - When a song file is deleted, remove it from all tags and untagged
   - `MenuScreen._delete_selected()` should call `tag_manager.remove_song()`

2. **Song File Moved**
   - Path changes are detected via size + mtime in song_index
   - For now: removed from tag, added back to untagged
   - Later: auto-link same size+mtime to new path

3. **Multiple Songs Same Tag**
   - Supported — many-to-many relationship

4. **Empty Tags**
   - Can exist and be shown in tag list
   - Deleting a tag removes it from display and untagged its songs

5. **Special Characters in Tag Names**
   - Allowed in JSON, but UI should warn about backslashes
   - Recommend alphanumeric + spaces, dashes, underscores

## Persistence

- Saved to `~/.pickhero/tags_index.json`
- Loaded automatically at startup
- Saved when:
  - Tag created/deleted
  - Song added/removed from tag
  - Song file deleted
  - App closes

## Future Enhancements

1. **Tag Colors** — Assign colors to tags for visual grouping
2. **Tag Sorting** — Sort by creation date, song count, usage
3. **Tag Search** — Find tags by name
4. **Bulk Operations** — Assign tag to multiple songs at once
5. **Smart Tags** — Auto-populate tags based on:
   - Genre metadata
   - Difficulty rating
   - Practice frequency
   - Accuracy level
6. **Tag Hierarchies** — Nested tags (e.g., "Rock/Metal/Death Metal")
7. **Tag Sharing** — Export/import tag sets between computers
8. **Tag History** — Track when songs were added/removed
"""
