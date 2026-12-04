"""Tests for tag index functionality."""

import json
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from pickhero.tags.tag_index import TagIndex, index_file


@pytest.fixture
def temp_config_dir(monkeypatch):
    """Redirect config dir to a temp location for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Mock the config module's CONFIG_DIR
        tmpdir_path = Path(tmpdir)
        
        # Need to patch before importing tag_index
        import pickhero.config as config_module
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmpdir_path)
        
        # Also patch where tag_index imported it
        import pickhero.tags.tag_index as tag_module
        monkeypatch.setattr(tag_module.config_module, "CONFIG_DIR", tmpdir_path)
        
        yield tmpdir_path


class TestTagIndex:
    """Test TagIndex core functionality."""

    def test_create_tag(self, temp_config_dir):
        """Create a new tag."""
        index = TagIndex()
        assert index.create_tag("Rock") is True
        assert "Rock" in index.get_all_tags()
        assert index.create_tag("Rock") is False  # Already exists

    def test_delete_tag(self, temp_config_dir):
        """Delete a tag and untagged its songs."""
        index = TagIndex()
        index.create_tag("Rock")
        song = "C:\\music\\song1.gp5"
        index.add_song_to_tag("Rock", song)
        
        assert song in index.get_songs_in_tag("Rock")
        
        index.delete_tag("Rock")
        assert "Rock" not in index.get_all_tags()
        assert song in index.get_untagged_songs()

    def test_add_song_to_tag(self, temp_config_dir):
        """Add a song to a tag."""
        index = TagIndex()
        index.create_tag("Metal")
        song = "C:\\music\\metal_song.gp5"
        
        assert index.add_song_to_tag("Metal", song) is True
        assert song in index.get_songs_in_tag("Metal")
        
        # Adding same song again should work but not duplicate
        assert index.add_song_to_tag("Metal", song) is True
        assert index.get_songs_in_tag("Metal").count(song) == 1

    def test_remove_song_from_tag(self, temp_config_dir):
        """Remove a song from a tag."""
        index = TagIndex()
        index.create_tag("Practice")
        song = "C:\\music\\practice.gp5"
        index.add_song_to_tag("Practice", song)
        
        assert index.remove_song_from_tag("Practice", song) is True
        assert song not in index.get_songs_in_tag("Practice")
        assert song in index.get_untagged_songs()

    def test_multiple_tags_per_song(self, temp_config_dir):
        """A song can be in multiple tags."""
        index = TagIndex()
        index.create_tag("Rock")
        index.create_tag("Practice")
        song = "C:\\music\\song.gp5"
        
        index.add_song_to_tag("Rock", song)
        index.add_song_to_tag("Practice", song)
        
        tags = index.get_tags_for_song(song)
        assert set(tags) == {"Practice", "Rock"}  # Sorted
        
        # Song should not be in untagged
        assert song not in index.get_untagged_songs()
        
        # Removing from one tag should keep it in the other
        index.remove_song_from_tag("Rock", song)
        assert song in index.get_songs_in_tag("Practice")
        assert song not in index.get_untagged_songs()
        
        # Removing from last tag should move to untagged
        index.remove_song_from_tag("Practice", song)
        assert song in index.get_untagged_songs()

    def test_get_all_songs(self, temp_config_dir):
        """Get all songs from all tags and untagged."""
        index = TagIndex()
        index.create_tag("Rock")
        
        songs = ["song1.gp5", "song2.gp5", "song3.gp5"]
        index.add_song_to_tag("Rock", songs[0])
        index.add_song_to_tag("Rock", songs[1])
        index.mark_songs_untagged([songs[2]])
        
        all_songs = index.get_all_songs()
        assert set(all_songs) == set(songs)

    def test_rename_tag(self, temp_config_dir):
        """Rename a tag."""
        index = TagIndex()
        index.create_tag("OldName")
        song = "C:\\music\\song.gp5"
        index.add_song_to_tag("OldName", song)
        
        assert index.rename_tag("OldName", "NewName") is True
        assert "OldName" not in index.get_all_tags()
        assert "NewName" in index.get_all_tags()
        assert song in index.get_songs_in_tag("NewName")
        
        # Try to rename to existing name
        index.create_tag("Other")
        assert index.rename_tag("NewName", "Other") is False

    def test_save_and_load(self, temp_config_dir):
        """Save tags to disk and load them back."""
        # Create and save
        index1 = TagIndex()
        index1.create_tag("Rock")
        index1.create_tag("Metal")
        song1 = "C:\\music\\song1.gp5"
        song2 = "C:\\music\\song2.gp5"
        index1.add_song_to_tag("Rock", song1)
        index1.add_song_to_tag("Metal", song2)
        index1.save()
        
        # Load fresh index
        index2 = TagIndex()
        
        assert set(index2.get_all_tags()) == {"Rock", "Metal"}
        assert song1 in index2.get_songs_in_tag("Rock")
        assert song2 in index2.get_songs_in_tag("Metal")

    def test_path_normalization(self, temp_config_dir):
        """Paths should be normalized consistently."""
        index = TagIndex()
        index.create_tag("Test")
        
        # Different path formats
        path1 = "C:\\music\\song.gp5"
        path2 = Path("C:\\music\\song.gp5")
        
        index.add_song_to_tag("Test", path1)
        
        # Both should refer to the same song
        songs = index.get_songs_in_tag("Test")
        assert len(songs) == 1
        
        # Adding via Path object should not duplicate
        index.add_song_to_tag("Test", path2)
        assert len(index.get_songs_in_tag("Test")) == 1

    def test_thread_safety(self, temp_config_dir):
        """Tag operations should be thread-safe."""
        index = TagIndex()
        index.create_tag("ThreadTest")
        
        results = []
        
        def add_songs(song_id):
            for i in range(10):
                song = f"C:\\music\\song_{song_id}_{i}.gp5"
                index.add_song_to_tag("ThreadTest", song)
                results.append(song)
        
        # Run multiple threads adding songs
        threads = [threading.Thread(target=add_songs, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        
        # All songs should be in the tag with no duplicates
        songs = index.get_songs_in_tag("ThreadTest")
        assert len(songs) == 30
        assert len(set(songs)) == 30  # All unique


class TestTagIndexEdgeCases:
    """Test edge cases and error handling."""

    def test_remove_song_not_in_tag(self, temp_config_dir):
        """Removing a song not in a tag should return False."""
        index = TagIndex()
        index.create_tag("Test")
        
        result = index.remove_song_from_tag("Test", "C:\\music\\noexist.gp5")
        assert result is False

    def test_add_song_to_nonexistent_tag(self, temp_config_dir):
        """Adding to non-existent tag should return False."""
        index = TagIndex()
        
        result = index.add_song_to_tag("NoExist", "C:\\music\\song.gp5")
        assert result is False

    def test_empty_tag_operations(self, temp_config_dir):
        """Operations on empty tags."""
        index = TagIndex()
        index.create_tag("Empty")
        
        assert index.get_songs_in_tag("Empty") == []
        assert index.get_tag_info("Empty") is not None
        assert index.get_tag_info("Empty").songs == []

    def test_corrupt_file_handling(self, temp_config_dir):
        """Loading corrupt file should start fresh."""
        # Create a corrupt file
        (temp_config_dir / "tags_index.json").write_text("{invalid json")
        
        index = TagIndex()
        assert index.get_all_tags() == []

    def test_missing_file_handling(self, temp_config_dir):
        """Loading when file doesn't exist should start fresh."""
        index = TagIndex()
        assert index.get_all_tags() == []
        
        index.create_tag("New")
        assert "New" in index.get_all_tags()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
