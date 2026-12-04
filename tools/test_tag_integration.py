#!/usr/bin/env python3
"""Quick test of tag system integration in MenuScreen."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pickhero.tags.tag_index import TagIndex
from pickhero.tags.tag_manager import TagManager

def test_tag_system():
    """Test tag system without needing pygame display."""
    print("Testing Tag System Integration...")

    # Create a TagIndex (will auto-load from ~/.pickhero/tags_index.json)
    index = TagIndex()

    # Clean up any test tags from previous runs
    for tag_name in ["Rock", "Blues", "Metal"]:
        try:
            index.delete_tag(tag_name)
        except KeyError:
            pass

    # Create TagManager
    manager = TagManager(index)

    # Test 1: Display tags with "Alles"
    print("\n1. Initial tags display:")
    tags = manager.get_all_tags_display()
    print(f"   Tags: {tags}")
    # Should have at least "Alles"
    assert "Alles" in tags, f"Expected 'Alles' in tags, got {tags}"

    # Test 2: Create tags
    print("\n2. Create tags:")
    index.create_tag("Rock")
    index.create_tag("Blues")
    index.create_tag("Metal")
    tags = manager.get_all_tags_display()
    print(f"   Tags after creation: {tags}")
    assert "Rock" in tags and "Blues" in tags and "Metal" in tags

    # Test 3: Add songs to tags
    print("\n3. Add songs to tags:")
    song1 = str(Path.home() / "test_song1.gp5")
    song2 = str(Path.home() / "test_song2.gp5")
    song3 = str(Path.home() / "test_song3.gp5")

    index.add_song_to_tag("Rock", song1)
    index.add_song_to_tag("Rock", song2)
    index.add_song_to_tag("Blues", song2)  # Same song in multiple tags
    index.add_song_to_tag("Metal", song3)

    # Test 4: Filter by tag
    print("\n4. Filter songs by tag:")
    all_songs = [song1, song2, song3]

    manager.switch_to_tag(None)  # Alles
    visible = manager.get_visible_songs(all_songs)
    print(f"   Alles (all songs): {len(visible)} songs")
    assert len(visible) == 3, f"Expected 3 songs in 'Alles', got {len(visible)}"

    manager.switch_to_tag("Rock")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Rock: {len(visible)} songs")
    assert len(visible) == 2, f"Expected 2 songs in Rock, got {len(visible)}"

    manager.switch_to_tag("Blues")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Blues: {len(visible)} songs")
    assert len(visible) == 1, f"Expected 1 song in Blues, got {len(visible)}"

    # Test 5: Navigate tags
    print("\n5. Navigate tags:")
    manager.switch_to_tag(None)
    print(f"   Current: {manager.current_tag or 'Alles'}")

    next_tag = manager.next_tag()
    print(f"   After next: {manager.current_tag or 'Alles'}")

    next_tag = manager.next_tag()
    print(f"   After next: {manager.current_tag or 'Alles'}")

    prev_tag = manager.prev_tag()
    print(f"   After prev: {manager.current_tag or 'Alles'}")

    # Test 6: Add/remove songs
    print("\n6. Add/remove songs from tag:")
    manager.switch_to_tag("Rock")
    success = manager.add_song_to_current_tag(song3)
    print(f"   Added song3 to Rock: {success}")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Rock now has: {len(visible)} songs")
    assert len(visible) == 3, f"Expected 3 songs in Rock after add, got {len(visible)}"

    success = manager.remove_song_from_current_tag(song1)
    print(f"   Removed song1 from Rock: {success}")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Rock now has: {len(visible)} songs")
    assert len(visible) == 2, f"Expected 2 songs in Rock after remove, got {len(visible)}"

    # Test 7: Persistence
    print("\n7. Persistence test:")
    # Save the current index
    index.save()
    index_path = Path.home() / ".pickhero" / "tags_index.json"
    print(f"   Tags saved to: {index_path}")
    assert index_path.exists(), "Tags file should be created"
    print(f"   File size: {index_path.stat().st_size} bytes")

    # Reload and verify
    index2 = TagIndex()
    manager2 = TagManager(index2)
    tags2 = manager2.get_all_tags_display()
    print(f"   Reloaded tags: {tags2}")
    assert "Rock" in tags2, "Rock tag should persist"
    assert "Blues" in tags2, "Blues tag should persist"
    assert "Metal" in tags2, "Metal tag should persist"

    # Cleanup test tags
    print("\n8. Cleanup test tags:")
    for tag_name in ["Rock", "Blues", "Metal"]:
        index.delete_tag(tag_name)
        print(f"   Deleted {tag_name}")

    print("\n[OK] All tests passed!")
    print(f"\nTags file: {index_path}")

if __name__ == "__main__":
    try:
        test_tag_system()
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
