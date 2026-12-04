"""High-level UI helper for tag management in MenuScreen."""

from pathlib import Path
from typing import Optional

from pickhero.tags.tag_index import TagIndex


class TagManager:
    """UI-layer wrapper for tag operations in MenuScreen."""

    def __init__(self, index: TagIndex):
        """Initialize with a TagIndex instance.

        Args:
            index: The core TagIndex for persistent storage and operations
        """
        self.index = index
        self.current_tag: Optional[str] = None  # None means "Alles" (all songs)

    def get_all_tags_display(self) -> list[str]:
        """Get list of tags for chip display, with "Alles" first.

        Returns:
            List like ["Alles", "Rock", "Blues", ...] ready for chip rendering
        """
        all_tags = ["Alles"]  # Always show "Alles" as first option
        all_tags.extend(sorted(self.index.get_all_tags()))
        return all_tags

    def get_visible_songs(self, all_songs: list[str]) -> list[str]:
        """Filter songs based on current tag selection.

        Args:
            all_songs: Complete list of song file paths

        Returns:
            Filtered list of song paths. If current_tag is None, returns all_songs.
            Otherwise returns only songs in current_tag.
        """
        if self.current_tag is None:
            # "Alles" mode - show all songs
            return all_songs

        # Filter to only songs in current_tag
        try:
            tagged_songs = self.index.get_songs_in_tag(self.current_tag)
            # Normalize paths for comparison (the index already normalizes)
            tagged_set = set(str(Path(p)) for p in tagged_songs)
            return [
                song
                for song in all_songs
                if str(Path(song)) in tagged_set
            ]
        except KeyError:
            # Tag was deleted externally
            self.current_tag = None
            return all_songs

    def add_song_to_current_tag(self, song_path: str) -> bool:
        """Add song to current tag (if one is selected).

        Args:
            song_path: Path to the song file

        Returns:
            True if added, False if no tag is currently selected or if already tagged
        """
        if self.current_tag is None:
            return False

        try:
            self.index.add_song_to_tag(self.current_tag, song_path)
            return True
        except (KeyError, ValueError):
            return False

    def remove_song_from_current_tag(self, song_path: str) -> bool:
        """Remove song from current tag (if one is selected).

        Args:
            song_path: Path to the song file

        Returns:
            True if removed, False if no tag is selected or song not in tag
        """
        if self.current_tag is None:
            return False

        try:
            self.index.remove_song_from_tag(self.current_tag, song_path)
            return True
        except (KeyError, ValueError):
            return False

    def switch_to_tag(self, tag_name: Optional[str]) -> None:
        """Switch the current active tag for filtering.

        Args:
            tag_name: Tag name to switch to, or None for "Alles" (all songs)
        """
        self.current_tag = tag_name

    def next_tag(self) -> Optional[str]:
        """Navigate to the next tag in sorted order.

        Returns:
            New current_tag, or None if cycling back to "Alles"
        """
        all_tags = self.get_all_tags_display()
        try:
            current_idx = all_tags.index(self.current_tag or "Alles")
        except ValueError:
            current_idx = 0

        next_idx = (current_idx + 1) % len(all_tags)
        new_tag = all_tags[next_idx]
        self.current_tag = None if new_tag == "Alles" else new_tag
        return self.current_tag

    def prev_tag(self) -> Optional[str]:
        """Navigate to the previous tag in sorted order.

        Returns:
            New current_tag, or None if cycling back to "Alles"
        """
        all_tags = self.get_all_tags_display()
        try:
            current_idx = all_tags.index(self.current_tag or "Alles")
        except ValueError:
            current_idx = 0

        prev_idx = (current_idx - 1) % len(all_tags)
        new_tag = all_tags[prev_idx]
        self.current_tag = None if new_tag == "Alles" else new_tag
        return self.current_tag

    def remove_song(self, song_path: str) -> None:
        """Remove a song from all tags (called when song is deleted).

        Args:
            song_path: Path to the song file
        """
        self.index.remove_song(song_path)
