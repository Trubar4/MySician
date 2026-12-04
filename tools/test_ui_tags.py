#!/usr/bin/env python3
"""Quick test of tag UI features."""

from pathlib import Path
from pickhero.tags.tag_index import TagIndex
from pickhero.ui.menu import MenuScreen
from pickhero.config import Config

def test_tag_ui_features():
    """Test that tag UI features initialize correctly."""
    
    # Initialize
    songs_dir = Path.home() / '.pickhero' / 'songs'
    config = Config()
    menu = MenuScreen(songs_dir, config=config)
    
    print("[OK] MenuScreen initialized")
    
    # Test tag index integration
    tag_index = menu._tag_index
    all_tags = tag_index.get_all_tags()
    print(f"[OK] Tag index loaded: {len(all_tags)} tags")
    
    # Test tag manager
    tag_manager = menu._tag_manager
    current = tag_manager.current_tag
    print(f"[OK] Tag manager initialized, current: {current}")
    
    # Create a test tag
    tag_index.create_tag("test_ui_tag")
    print("[OK] Created test tag")
    
    # Tag a song
    if menu._display_files:
        test_song = menu._display_files[0]
        tag_index.add_song_to_tag("test_ui_tag", str(test_song))
        print(f"[OK] Tagged song: {test_song.stem}")
        
        # Verify
        song_tags = tag_index.get_tags_for_song(str(test_song))
        assert "test_ui_tag" in song_tags, "Tag not found on song!"
        print(f"[OK] Song tags verified: {song_tags}")
    
    # Cleanup
    tag_index.delete_tag("test_ui_tag")
    tag_index.save()
    print("[OK] Cleaned up test tag")
    
    print("\n[SUCCESS] All UI tag features working!")

if __name__ == '__main__':
    test_tag_ui_features()
