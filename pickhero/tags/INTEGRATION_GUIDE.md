"""
# MenuScreen Integration Guide - Tag System Implementation

This document describes how to integrate the TagManager into the existing
MenuScreen class to provide full tag functionality.

## Overview

The tag system is now ready to integrate into the UI. The core TagIndex and
TagManager classes are complete and tested. This guide walks through the
necessary modifications to MenuScreen.

## Files to Modify

### 1. `pickhero/ui/menu.py` (MAIN CHANGES)

#### Add TagManager Import

```python
# Add to imports section
from pickhero.ui.tag_manager import TagManager
```

#### Add Tag Manager in __init__

```python
def __init__(self, songs_dir: Path, config: Config | None = None,
             progress: ProgressTracker | None = None):
    # ... existing code ...
    
    # Add after existing initializations
    self._tag_manager = TagManager()
    self._tag_chips: list[chips.Chip] = []
    self._tag_input_active = False
    self._tag_input_text = ""
    self._tag_input_caret = 0
```

#### Modify _apply_filter() to Include Tags

The key change is to filter by current tag BEFORE other filters:

```python
def _apply_filter(self) -> None:
    """Filter _files by tag, then search text and tuning, sort, reset selection."""
    # First, filter by tag
    if self._tag_manager.current_tag is None:
        # "All" - show all songs
        self._filtered_files = list(self._files)
    else:
        # Show only songs in current tag
        self._filtered_files = self._tag_manager.get_visible_songs(self._files)
    
    # Then apply existing filters (search, tuning, favorites, etc)
    if self._search_text:
        query = self._search_text.lower()
        self._filtered_files = [
            p for p in self._filtered_files if query in p.stem.lower()
        ]
    if self._favourites_only and self._config is not None:
        self._filtered_files = [
            p for p in self._filtered_files
            if self._config.is_favourite(p.stem)
        ]
    if self._new_only and self._config is not None:
        self._filtered_files = [
            p for p in self._filtered_files if self._is_new(p)
        ]
    if self._tuning_filter:
        self._filtered_files = [
            p for p in self._filtered_files
            if self._index.has(p, self._tuning_filter)
        ]
    
    self._sort_files()
    self._selected = 0
    self._scroll_offset = 0
```

#### Add Tag Navigation Methods

```python
def _switch_to_tag(self, tag_name: str | None) -> None:
    """Switch to a different tag. None = show all songs."""
    self._tag_manager.set_current_tag(tag_name)
    self._apply_filter()
    self._selected = 0
    self._scroll_offset = 0

def _next_tag(self) -> None:
    """Move to the next tag in the list."""
    all_tags = self._tag_manager.get_all_tags_display()
    current_idx = all_tags.index(self._tag_manager.current_tag or "Alles")
    next_idx = (current_idx + 1) % len(all_tags)
    next_tag = all_tags[next_idx]
    self._switch_to_tag(None if next_tag == "Alles" else next_tag)

def _prev_tag(self) -> None:
    """Move to the previous tag in the list."""
    all_tags = self._tag_manager.get_all_tags_display()
    current_idx = all_tags.index(self._tag_manager.current_tag or "Alles")
    prev_idx = (current_idx - 1) % len(all_tags)
    prev_tag = all_tags[prev_idx]
    self._switch_to_tag(None if prev_tag == "Alles" else prev_tag)

def _start_creating_tag(self) -> None:
    """Enter tag creation mode."""
    self._tag_manager.start_creating_tag()
    self._tag_input_active = True
    self._tag_input_text = ""
    self._tag_input_caret = 0

def _cancel_creating_tag(self) -> None:
    """Exit tag creation without saving."""
    self._tag_manager.cancel_creating_tag()
    self._tag_input_active = False
    self._tag_input_text = ""

def _finish_creating_tag(self) -> bool:
    """Finish tag creation."""
    if self._tag_manager.finish_creating_tag():
        self._tag_input_active = False
        self._apply_filter()
        return True
    return False

def _add_song_to_current_tag(self, song_path: Path) -> bool:
    """Add a song to the current tag."""
    if self._tag_manager.current_tag is None:
        # Cannot add to "All"
        return False
    return self._tag_manager.add_song_to_tag(song_path, self._tag_manager.current_tag)

def _remove_song_from_current_tag(self, song_path: Path) -> bool:
    """Remove a song from the current tag."""
    if self._tag_manager.current_tag is None:
        # Cannot remove from "All"
        return False
    return self._tag_manager.remove_song_from_current_tag(song_path, self._tag_manager.current_tag)
```

#### Handle Tag Input in process_events()

Add this to the keyboard handling section:

```python
# In process_events(), add to the key handling section:

if self._tag_input_active:
    # Handle tag name input
    if key == pygame.K_RETURN:
        self._finish_creating_tag()
    elif key == pygame.K_ESCAPE:
        self._cancel_creating_tag()
    elif key == pygame.K_BACKSPACE:
        self._tag_manager.remove_char_from_tag_name()
    elif key in MAY_REPEAT:
        # Handle other keys as before
        pass
    return  # Don't process other commands while typing tag

# Tag navigation
if key == pygame.K_LEFT and shift_held():
    self._prev_tag()
elif key == pygame.K_RIGHT and shift_held():
    self._next_tag()

# Tag operations on selected song
if key == pygame.K_t:  # T = toggle tag panel / navigate tags
    # This could show/hide a tag picker, or just navigate
    self._next_tag()

elif key == pygame.K_t and ctrl_held():  # Ctrl+T = new tag
    self._start_creating_tag()

elif key == pygame.K_m and ctrl_held():  # Ctrl+M = move song to tag
    if self._selected < len(self._display_files):
        song_path = self._display_files[self._selected]
        self._add_song_to_current_tag(song_path)
        # Could show feedback message

elif key == pygame.K_d and ctrl_held():  # Ctrl+D = remove from tag
    if self._selected < len(self._display_files):
        song_path = self._display_files[self._selected]
        self._remove_song_from_current_tag(song_path)
        self._apply_filter()

# Character input while in tag creation
if self._tag_input_active and event.key < 256:
    char = chr(event.key)
    if char.isalnum() or char in ' -_':
        self._tag_manager.add_text_to_tag_name(char)
```

#### Update _delete_selected() to Remove from Tags

When a song is deleted, remove it from all tags:

```python
def _delete_selected(self) -> None:
    """Delete the selected song file(s)."""
    # ... existing delete logic ...
    
    # After deleting the file, also remove from tags
    if song_deleted:
        self._tag_manager.tag_index.remove_song(song_path)
        self._apply_filter()
```

#### Rendering Tag Chips

Modify the render() method to show tag chips:

```python
def render(self, surface: pygame.Surface) -> None:
    """Draw the menu screen."""
    # ... existing rendering code ...
    
    # Render tag chips near the top
    self._render_tag_chips(surface, x=w - 150, y=10)
    
    # Render tag input box if active
    if self._tag_input_active:
        self._render_tag_input_box(surface, x=10, y=100)
    
    # ... rest of rendering ...

def _render_tag_chips(self, surface: pygame.Surface, x: int, y: int) -> None:
    """Render tag selection chips."""
    all_tags = self._tag_manager.get_all_tags_display()
    current_tag = self._tag_manager.current_tag
    current_display = current_tag or "Alles"
    
    self._tag_chips.clear()
    chip_x = x
    
    for tag_name in all_tags[:5]:  # Show first 5 tags to save space
        is_active = (tag_name == current_display)
        chip = chips.Chip(
            text=tag_name,
            x=chip_x, y=y,
            active=is_active,
            on_click=lambda tn=tag_name: 
                self._switch_to_tag(None if tn == "Alles" else tn)
        )
        self._tag_chips.append(chip)
        chip.draw(surface)
        chip_x += chip.width + 5

def _render_tag_input_box(self, surface: pygame.Surface, x: int, y: int) -> None:
    """Render the tag creation input box."""
    font = _get_font("Courier New", 14)
    
    # Draw input field
    text_surface = font.render(self._tag_manager._create_tag_text, True, (255, 255, 255))
    input_rect = pygame.Rect(x, y, 200, 30)
    pygame.draw.rect(surface, (100, 100, 100), input_rect, border_radius=5)
    pygame.draw.rect(surface, (200, 200, 200), input_rect, 2, border_radius=5)
    
    surface.blit(text_surface, (x + 5, y + 7))
    
    # Draw cursor
    caret_x = x + 5 + font.size(self._tag_manager._create_tag_text[:self._tag_manager._create_tag_caret])[0]
    pygame.draw.line(surface, (200, 200, 200), (caret_x, y + 7), (caret_x, y + 23), 2)
    
    # Draw instructions
    hint = "Enter Tag Name  [Enter=Save, Esc=Cancel]"
    hint_surface = font.render(hint, True, (150, 150, 150))
    surface.blit(hint_surface, (x, y + 35))
```

## Keyboard Shortcuts Summary

| Key | Action |
|-----|--------|
| **Shift+Right** | Next tag |
| **Shift+Left** | Previous tag |
| **T** | Toggle/cycle through tags |
| **Ctrl+T** | Create new tag |
| **Ctrl+M** | Add selected song to current tag |
| **Ctrl+D** | Remove selected song from current tag |
| **Enter** | Confirm tag creation |
| **Esc** | Cancel tag creation |

## Testing

After making changes, test:

1. **Tag Creation**
   - Press Ctrl+T
   - Type tag name
   - Press Enter
   - Verify tag appears in list

2. **Tag Navigation**
   - Use Shift+Right/Left to navigate
   - Verify song list updates for each tag

3. **Song Management**
   - Select a song
   - Press Ctrl+M to add to current tag
   - Switch tags and verify song appears
   - Press Ctrl+D to remove
   - Verify song is removed

4. **Filtering with Tags**
   - Create multiple tags
   - Navigate to a tag
   - Use existing filters (search, tuning)
   - Verify filters apply only to current tag

5. **Song Deletion**
   - Add song to multiple tags
   - Delete the song file
   - Verify it's removed from all tags

## Notes

- Tags persist in `~/.pickhero/tags_index.json`
- The tag system is thread-safe and can handle concurrent access
- Path normalization ensures the same file isn't listed twice
- Current tag is not persisted (resets to "All" on app restart)
  - Could add this to Config if desired
"""
