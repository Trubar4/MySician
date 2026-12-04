# Tag System Implementation for MySician

## Overview

A complete tag/folder management system has been implemented for MySician that allows users to organize songs into collections. Each song can belong to multiple tags, making it ideal for organizing by genre, difficulty, or practice purpose.

## What Has Been Completed

### 1. Core Data Model ✅

**File:** [`pickhero/tags/tag_index.py`](pickhero/tags/tag_index.py)

- **TagIndex** class: Thread-safe management of tags and song-to-tag mappings
- **Data Storage**: Persists to `~/.pickhero/tags_index.json`
- **Features:**
  - Create/delete/rename tags
  - Add/remove songs from tags
  - Support for songs in multiple tags
  - Thread-safe operations with locking
  - Automatic path normalization
  - Lazy loading and efficient queries

**Key Methods:**
```python
index = TagIndex()
index.create_tag("Rock")
index.add_song_to_tag("Rock", "C:\\music\\song.gp5")
songs = index.get_songs_in_tag("Rock")
tags = index.get_tags_for_song("C:\\music\\song.gp5")
index.delete_tag("Rock")  # Moves songs to untagged
index.save()  # Persist to disk
```

### 2. UI Management Layer ✅

**File:** [`pickhero/ui/tag_manager.py`](pickhero/ui/tag_manager.py)

- **TagManager** class: High-level UI helper for tag operations
- **Features:**
  - Current tag navigation (None = "All" mode)
  - Song visibility filtering based on selected tag
  - Tag creation input handling
  - Integration-ready for MenuScreen

**Key Methods:**
```python
manager = TagManager()
manager.set_current_tag("Rock")  # Switch tag
songs = manager.get_visible_songs(all_songs)  # Filter for display
manager.start_creating_tag()
manager.finish_creating_tag()
```

### 3. Comprehensive Tests ✅

**File:** [`tests/test_tags.py`](tests/test_tags.py)

- 15 unit tests covering all core functionality
- Tests for thread safety, persistence, edge cases
- All tests passing ✅

```bash
python -m pytest tests/test_tags.py -v
# Result: 15 passed in 2.48s
```

### 4. Documentation ✅

#### Main Documentation
- [`pickhero/tags/TAG_SYSTEM.md`](pickhero/tags/TAG_SYSTEM.md) - System architecture and design
- [`pickhero/tags/INTEGRATION_GUIDE.md`](pickhero/tags/INTEGRATION_GUIDE.md) - How to integrate with MenuScreen

#### Demo Scripts
- [`tools/demo_tags_simple.py`](tools/demo_tags_simple.py) - Working demonstration of all features

## Data Structure

Tags are stored in `~/.pickhero/tags_index.json`:

```json
{
  "version": 1,
  "tags": {
    "Rock": {
      "created": 1234567890.0,
      "songs": [
        "C:\\Users\\...\\song1.gp5",
        "C:\\Users\\...\\song2.gp5"
      ]
    },
    "Metal": {
      "created": 1234567900.0,
      "songs": [
        "C:\\Users\\...\\song3.gp5"
      ]
    }
  },
  "untagged": ["C:\\Users\\...\\song4.gp5"]
}
```

## Usage Examples

### Create a Tag
```python
manager = TagManager()
manager.start_creating_tag()
for char in "Rock":
    manager.add_text_to_tag_name(char)
manager.finish_creating_tag()  # Creates "Rock"
manager.save()
```

### Add Song to Tag
```python
manager.add_song_to_tag(Path("C:\\music\\song.gp5"), "Rock")
manager.save()
```

### View Songs in a Tag
```python
manager.set_current_tag("Rock")
visible_songs = manager.get_visible_songs(all_songs)
```

### View All Songs
```python
manager.set_current_tag(None)  # None = "All"
visible_songs = manager.get_visible_songs(all_songs)
```

### Delete a Tag
```python
manager.delete_tag("Rock")  # Moves songs to untagged
manager.save()
```

## Next Steps: MenuScreen Integration

To integrate with the UI, the following changes are needed in `pickhero/ui/menu.py`:

### 1. Add Tag Manager
```python
# In MenuScreen.__init__
self._tag_manager = TagManager()
```

### 2. Modify _apply_filter()
```python
def _apply_filter(self):
    # Filter by tag first
    if self._tag_manager.current_tag is None:
        self._filtered_files = list(self._files)
    else:
        self._filtered_files = self._tag_manager.get_visible_songs(self._files)
    
    # Then apply existing filters...
    # (search, tuning, favorites, etc)
```

### 3. Add Keyboard Shortcuts
- **Shift+Right** — Next tag
- **Shift+Left** — Previous tag
- **Ctrl+T** — Create new tag
- **Ctrl+M** — Move selected song to tag
- **Ctrl+D** — Remove song from tag

### 4. Render Tag Chips
Display tags at the top of the song list as clickable chips for quick navigation.

### 5. Handle Song Deletion
When a song file is deleted, remove it from all tags:
```python
# In _delete_selected()
self._tag_manager.tag_index.remove_song(song_path)
```

**See [`pickhero/tags/INTEGRATION_GUIDE.md`](pickhero/tags/INTEGRATION_GUIDE.md) for complete implementation details.**

## Architecture Highlights

### Thread Safety
- All operations use locks to ensure thread-safe concurrent access
- Safe to call from multiple threads simultaneously

### Path Normalization
- Paths are automatically normalized using `Path(path)` to ensure consistency
- Same file never appears twice, even with different path formats

### Efficiency
- Tags loaded on demand from disk
- Minimal memory footprint for large tag collections
- Efficient path-based lookups using sets where appropriate

### Design Philosophy
- **Many-to-many relationships**: Songs can be in multiple tags
- **Soft deletion**: Deleting a tag doesn't delete songs, moves them to "untagged"
- **Flexible queries**: Rich API for all common tag operations

## Testing

All 15 unit tests pass:

```bash
$ python -m pytest tests/test_tags.py -v

test_create_tag PASSED
test_delete_tag PASSED
test_add_song_to_tag PASSED
test_remove_song_from_tag PASSED
test_multiple_tags_per_song PASSED
test_get_all_songs PASSED
test_rename_tag PASSED
test_save_and_load PASSED
test_path_normalization PASSED
test_thread_safety PASSED
test_remove_song_not_in_tag PASSED
test_add_song_to_nonexistent_tag PASSED
test_empty_tag_operations PASSED
test_corrupt_file_handling PASSED
test_missing_file_handling PASSED

======================== 15 passed in 2.48s ========================
```

## Demo

Run the demo to see all features in action:

```bash
python tools/demo_tags_simple.py
```

This demonstrates:
- Creating and managing tags
- Adding/removing songs
- Multiple tags per song
- Persistence and loading
- Filtering and queries

## Configuration

The system is fully configurable through the TagIndex API. Future enhancements could include:

1. **Tag Colors** — Assign colors for visual grouping
2. **Tag Sorting** — Sort by creation date, usage count, etc.
3. **Smart Tags** — Auto-populate based on metadata
4. **Tag Hierarchies** — Nested tags (e.g., "Rock/Metal/Death Metal")
5. **Tag Sharing** — Export/import tag sets
6. **Persistence Options** — Alternative storage backends

## Files Created

```
pickhero/tags/
├── __init__.py
├── tag_index.py           # Core data model (354 lines)
├── TAG_SYSTEM.md          # Architecture documentation
└── INTEGRATION_GUIDE.md   # MenuScreen integration guide

pickhero/ui/
└── tag_manager.py         # UI helper layer (137 lines)

tests/
└── test_tags.py           # 15 comprehensive unit tests (358 lines)

tools/
└── demo_tags_simple.py    # Working demonstration (264 lines)
```

## Status

✅ **Phase 1 - Core Data Model**: COMPLETE
- TagIndex with full CRUD operations
- Thread-safe implementation
- Persistence to disk
- Comprehensive test coverage

⏳ **Phase 2 - MenuScreen Integration**: READY FOR IMPLEMENTATION
- Complete integration guide provided
- API is finalized and stable
- Ready for UI layer integration

## Questions?

Refer to:
- **Architecture** → [`TAG_SYSTEM.md`](pickhero/tags/TAG_SYSTEM.md)
- **Implementation** → [`INTEGRATION_GUIDE.md`](pickhero/tags/INTEGRATION_GUIDE.md)
- **Working Example** → Run `python tools/demo_tags_simple.py`
- **Tests** → [`tests/test_tags.py`](tests/test_tags.py)
