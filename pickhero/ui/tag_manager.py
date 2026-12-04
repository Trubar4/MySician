"""UI components and logic for tag management in the song menu."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pygame

from pickhero.tags.tag_index import TagIndex
from pickhero.ui import chips


class TagManager:
    """Manages tag display and interaction in the menu."""

    def __init__(self):
        self._tag_index = TagIndex()
        self._current_tag: Optional[str] = None  # None = "All" (all songs)
        self._tag_chips: list[chips.Chip] = []
        self._create_tag_mode = False
        self._create_tag_text = ""
        self._create_tag_caret = 0

    @property
    def tag_index(self) -> TagIndex:
        """Access the underlying tag index."""
        return self._tag_index

    @property
    def current_tag(self) -> Optional[str]:
        """Currently selected tag, or None if showing all songs."""
        return self._current_tag

    @property
    def is_in_create_mode(self) -> bool:
        """True if the user is creating a new tag."""
        return self._create_tag_mode

    def get_visible_songs(self, all_songs: list[Path]) -> list[Path]:
        """Filter songs based on current tag selection."""
        if self._current_tag is None:
            # "Alles" - show all songs
            return all_songs

        # Show only songs in the current tag
        tag_songs = self._tag_index.get_songs_in_tag(self._current_tag)
        tag_songs_normalized = {str(Path(p)) for p in tag_songs}
        return [s for s in all_songs if str(s) in tag_songs_normalized]

    def set_current_tag(self, tag_name: Optional[str]) -> None:
        """Switch to a specific tag (None = show all)."""
        if tag_name is not None and tag_name not in self._tag_index.get_all_tags():
            return
        self._current_tag = tag_name

    def get_all_tags_display(self) -> list[str]:
        """Get all tags for display, including "Alles" at the beginning."""
        return ["Alles"] + self._tag_index.get_all_tags()

    def start_creating_tag(self) -> None:
        """Enter tag creation mode."""
        self._create_tag_mode = True
        self._create_tag_text = ""
        self._create_tag_caret = 0

    def cancel_creating_tag(self) -> None:
        """Exit tag creation mode without saving."""
        self._create_tag_mode = False
        self._create_tag_text = ""
        self._create_tag_caret = 0

    def finish_creating_tag(self) -> bool:
        """Create the tag. Returns True if successful."""
        if not self._create_tag_text.strip():
            return False

        name = self._create_tag_text.strip()
        if self._tag_index.create_tag(name):
            self._tag_index.save()
            self._create_tag_mode = False
            self._create_tag_text = ""
            self._create_tag_caret = 0
            return True
        return False

    def add_text_to_tag_name(self, char: str) -> None:
        """Add a character to the tag name being created."""
        if not self._create_tag_mode:
            return
        self._create_tag_text = (
            self._create_tag_text[:self._create_tag_caret]
            + char
            + self._create_tag_text[self._create_tag_caret:]
        )
        self._create_tag_caret += 1

    def remove_char_from_tag_name(self) -> None:
        """Remove the last character from the tag name."""
        if not self._create_tag_mode or self._create_tag_caret == 0:
            return
        self._create_tag_text = (
            self._create_tag_text[:self._create_tag_caret - 1]
            + self._create_tag_text[self._create_tag_caret:]
        )
        self._create_tag_caret -= 1

    def delete_tag(self, name: str) -> None:
        """Delete a tag and move its songs to untagged."""
        if name in self._tag_index.get_all_tags():
            self._tag_index.delete_tag(name)
            self._tag_index.save()
            # If we were viewing that tag, switch to "All"
            if self._current_tag == name:
                self._current_tag = None

    def add_song_to_tag(self, song_path: Path, tag_name: str) -> bool:
        """Add a song to a tag."""
        if self._tag_index.add_song_to_tag(tag_name, str(song_path)):
            self._tag_index.save()
            return True
        return False

    def remove_song_from_tag(self, song_path: Path, tag_name: str) -> bool:
        """Remove a song from a tag."""
        if self._tag_index.remove_song_from_tag(tag_name, str(song_path)):
            self._tag_index.save()
            return True
        return False

    def get_song_tags(self, song_path: Path) -> list[str]:
        """Get all tags that contain this song."""
        return self._tag_index.get_tags_for_song(str(song_path))

    def save(self) -> None:
        """Persist tag changes to disk."""
        self._tag_index.save()
