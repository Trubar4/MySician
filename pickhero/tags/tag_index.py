"""Tag/Folder management for song organization.

Tags allow songs to be organized into collections. Each song can belong to
multiple tags, and tags persist across sessions in ~/.pickhero/tags_index.json.

Structure:
{
  "tags": {
    "tag_name": {
      "created": timestamp,
      "songs": ["path/to/song1.gp5", "path/to/song2.gp5"]
    }
  },
  "untagged": ["path/to/song3.gp5"],  # Songs not in any tag
  "version": 1
}
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pickhero import config as config_module


def index_file() -> Path:
    """Where the tags index lives."""
    return config_module.CONFIG_DIR / "tags_index.json"


@dataclass
class TagInfo:
    """Information about a single tag."""
    name: str
    created: float  # timestamp
    songs: list[str] = field(default_factory=list)  # file paths


class TagIndex:
    """Manages tags and song-to-tag mappings."""

    def __init__(self):
        self._tags: dict[str, TagInfo] = {}
        self._untagged: set[str] = set()
        self._lock = threading.Lock()
        self._dirty = False
        self.load()

    def load(self) -> None:
        """Load tags from disk."""
        path = index_file()
        with self._lock:
            self._tags.clear()
            self._untagged.clear()
            
            if not path.exists():
                self._dirty = False
                return
            
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                for tag_name, tag_data in data.get("tags", {}).items():
                    self._tags[tag_name] = TagInfo(
                        name=tag_name,
                        created=tag_data.get("created", 0),
                        songs=tag_data.get("songs", [])
                    )
                
                self._untagged = set(data.get("untagged", []))
                self._dirty = False
            except (json.JSONDecodeError, OSError):
                # Corrupt or missing file, start fresh
                self._dirty = False

    def _find_tag_key(self, name: str) -> Optional[str]:
        """Find the actual tag key (case-insensitive). Returns None if not found.
        
        Tags are stored with their original casing, but lookups should be
        case-insensitive. This finds the actual key for a given name.
        """
        name_lower = name.lower()
        for tag_key in self._tags:
            if tag_key.lower() == name_lower:
                return tag_key
        return None

    def save(self) -> None:
        """Save tags to disk."""
        path = index_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        
        with self._lock:
            data = {
                "version": 1,
                "tags": {
                    name: {
                        "created": tag.created,
                        "songs": tag.songs
                    }
                    for name, tag in self._tags.items()
                },
                "untagged": list(self._untagged),
            }
            
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                self._dirty = False
            except OSError:
                pass

    def create_tag(self, name: str) -> bool:
        """Create a new tag. Returns False if it already exists (case-insensitive).
        
        Tags are stored with their original casing, but duplicate checking is
        case-insensitive (so "Rock" and "rock" can't both exist).
        """
        with self._lock:
            # Case-insensitive duplicate check
            if self._find_tag_key(name) is not None:
                return False
            
            import time
            self._tags[name] = TagInfo(
                name=name,
                created=time.time(),
                songs=[]
            )
            self._dirty = True
            return True

    def delete_tag(self, name: str) -> None:
        """Delete a tag and move its songs to untagged."""
        with self._lock:
            # Case-insensitive tag lookup
            actual_tag_name = self._find_tag_key(name)
            if actual_tag_name is not None:
                # Move songs back to untagged
                songs = self._tags[actual_tag_name].songs
                self._untagged.update(songs)
                del self._tags[actual_tag_name]
                self._dirty = True

    def add_song_to_tag(self, tag_name: str, song_path: str) -> bool:
        """Add a song to a tag. Returns False if tag doesn't exist."""
        with self._lock:
            # Case-insensitive tag lookup
            actual_tag_name = self._find_tag_key(tag_name)
            if actual_tag_name is None:
                return False
            
            # Normalize path
            song_path = str(Path(song_path))
            
            tag = self._tags[actual_tag_name]
            if song_path not in tag.songs:
                tag.songs.append(song_path)
                # Remove from untagged if it was there
                self._untagged.discard(song_path)
                self._dirty = True
            return True

    def remove_song_from_tag(self, tag_name: str, song_path: str) -> bool:
        """Remove a song from a tag."""
        with self._lock:
            # Case-insensitive tag lookup
            actual_tag_name = self._find_tag_key(tag_name)
            if actual_tag_name is None:
                return False
            
            song_path = str(Path(song_path))
            tag = self._tags[actual_tag_name]
            
            if song_path in tag.songs:
                tag.songs.remove(song_path)
                # Only add to untagged if it's not in any other tag
                if not any(song_path in t.songs for t in self._tags.values()):
                    self._untagged.add(song_path)
                self._dirty = True
                return True
            return False

    def get_all_tags(self) -> list[str]:
        """Get all tag names, sorted alphabetically."""
        with self._lock:
            return sorted(self._tags.keys())

    def get_tag_info(self, name: str) -> Optional[TagInfo]:
        """Get information about a specific tag."""
        with self._lock:
            # Case-insensitive tag lookup
            actual_name = self._find_tag_key(name)
            if actual_name is None:
                return None
            
            tag = self._tags[actual_name]
            # Return a copy to avoid external modifications
            return TagInfo(
                name=tag.name,
                created=tag.created,
                songs=tag.songs.copy()
            )

    def get_songs_in_tag(self, tag_name: str) -> list[str]:
        """Get all songs in a specific tag."""
        with self._lock:
            # Case-insensitive tag lookup
            actual_tag_name = self._find_tag_key(tag_name)
            if actual_tag_name is not None:
                return self._tags[actual_tag_name].songs.copy()
            return []

    def get_untagged_songs(self) -> list[str]:
        """Get all songs not in any tag."""
        with self._lock:
            return list(self._untagged)

    def get_all_songs(self) -> list[str]:
        """Get all songs from all tags and untagged."""
        with self._lock:
            all_songs = set(self._untagged)
            for tag in self._tags.values():
                all_songs.update(tag.songs)
            return list(all_songs)

    def get_tags_for_song(self, song_path: str) -> list[str]:
        """Get all tags that contain this song."""
        song_path = str(Path(song_path))
        with self._lock:
            tags = []
            for name, tag in self._tags.items():
                if song_path in tag.songs:
                    tags.append(name)
            return sorted(tags)

    def remove_song(self, song_path: str) -> None:
        """Remove a song from all tags and untagged."""
        song_path = str(Path(song_path))
        with self._lock:
            self._untagged.discard(song_path)
            for tag in self._tags.values():
                if song_path in tag.songs:
                    tag.songs.remove(song_path)
            self._dirty = True

    def rename_tag(self, old_name: str, new_name: str) -> bool:
        """Rename a tag. Returns False if the new name already exists (case-insensitive)."""
        with self._lock:
            # Case-insensitive lookup for old tag
            actual_old_name = self._find_tag_key(old_name)
            if actual_old_name is None:
                return False
            
            # Case-insensitive check for new name (can't have duplicate)
            if self._find_tag_key(new_name) is not None:
                return False
            
            tag = self._tags.pop(actual_old_name)
            tag.name = new_name
            self._tags[new_name] = tag
            self._dirty = True
            return True

    def mark_songs_untagged(self, song_paths: list[str]) -> None:
        """Add songs to the untagged set."""
        with self._lock:
            for path in song_paths:
                self._untagged.add(str(Path(path)))
            self._dirty = True
