#!/usr/bin/env python3
"""
Demo script showing how to use the Tag system.

Run this to see the TagIndex and TagManager in action.
"""

from pathlib import Path
from pickhero.tags.tag_index import TagIndex
from pickhero.ui.tag_manager import TagManager

def demo_basic_operations():
    """Demonstrate basic tag operations."""
    print("\n" + "="*60)
    print("DEMO 1: Basic Tag Operations")
    print("="*60)
    
    # Create a tag index
    index = TagIndex()
    
    # Create some tags
    print("\n1. Creating tags...")
    index.create_tag("Rock")
    index.create_tag("Metal")
    index.create_tag("Practice")
    print(f"   Created tags: {index.get_all_tags()}")
    
    # Add songs to tags
    print("\n2. Adding songs to tags...")
    songs = [
        Path("C:\\music\\song1.gp5"),
        Path("C:\\music\\song2.gp5"),
        Path("C:\\music\\song3.gp5"),
    ]
    
    index.add_song_to_tag("Rock", str(songs[0]))
    index.add_song_to_tag("Rock", str(songs[1]))
    index.add_song_to_tag("Metal", str(songs[2]))
    
    print(f"   Rock tag songs: {len(index.get_songs_in_tag('Rock'))}")
    print(f"   Metal tag songs: {len(index.get_songs_in_tag('Metal'))}")
    
    # Add a song to multiple tags
    print("\n3. Adding song to multiple tags...")
    index.add_song_to_tag("Practice", str(songs[1]))
    tags_for_song = index.get_tags_for_song(str(songs[1]))
    print(f"   Song1 is in tags: {tags_for_song}")
    
    # Get all songs
    print("\n4. Getting all songs...")
    all_songs = index.get_all_songs()
    print(f"   Total songs across all tags: {len(all_songs)}")
    
    print("\n✓ Demo 1 completed successfully!")


def demo_tag_manager():
    """Demonstrate the TagManager UI helper."""
    print("\n" + "="*60)
    print("DEMO 2: Tag Manager (UI Helper)")
    print("="*60)
    
    manager = TagManager()
    
    # Create tags
    print("\n1. Creating tags via TagManager...")
    manager.start_creating_tag()
    manager.add_text_to_tag_name("R")
    manager.add_text_to_tag_name("o")
    manager.add_text_to_tag_name("c")
    manager.add_text_to_tag_name("k")
    result = manager.finish_creating_tag()
    print(f"   Tag created: {result}")
    print(f"   Available tags: {manager.get_all_tags_display()}")
    
    # Create another tag
    manager.start_creating_tag()
    for char in "Metal":
        manager.add_text_to_tag_name(char)
    manager.finish_creating_tag()
    print(f"   Updated tags: {manager.get_all_tags_display()}")
    
    # Navigate tags
    print("\n2. Navigating tags...")
    print(f"   Current tag: {manager.current_tag} (None = 'All')")
    manager.set_current_tag("Rock")
    print(f"   After switching: {manager.current_tag}")
    manager.set_current_tag(None)
    print(f"   Back to 'All': {manager.current_tag}")
    
    # Add song to tag
    print("\n3. Managing songs in tags...")
    song = Path("C:\\music\\practice.gp5")
    manager.set_current_tag("Rock")
    result = manager.add_song_to_tag(song, "Rock")
    print(f"   Added song to Rock: {result}")
    
    # Get tags for song
    tags = manager.get_song_tags(song)
    print(f"   Song is in tags: {tags}")
    
    print("\n✓ Demo 2 completed successfully!")


def demo_tag_persistence():
    """Demonstrate saving and loading tags."""
    print("\n" + "="*60)
    print("DEMO 3: Tag Persistence")
    print("="*60)
    
    print("\n1. Creating and saving tags...")
    index1 = TagIndex()
    index1.create_tag("Favorites")
    index1.create_tag("Learning")
    
    song1 = "C:\\music\\fav_song.gp5"
    song2 = "C:\\music\\learn_song.gp5"
    
    index1.add_song_to_tag("Favorites", song1)
    index1.add_song_to_tag("Learning", song2)
    
    print(f"   Created {len(index1.get_all_tags())} tags")
    print(f"   Saving to disk...")
    index1.save()
    
    print("\n2. Loading tags from disk...")
    index2 = TagIndex()
    
    print(f"   Loaded {len(index2.get_all_tags())} tags: {index2.get_all_tags()}")
    print(f"   Favorites contains: {len(index2.get_songs_in_tag('Favorites'))} song(s)")
    print(f"   Learning contains: {len(index2.get_songs_in_tag('Learning'))} song(s)")
    
    print("\n✓ Demo 3 completed successfully!")


def demo_filtering():
    """Demonstrate tag-based filtering."""
    print("\n" + "="*60)
    print("DEMO 4: Tag-Based Filtering")
    print("="*60)
    
    manager = TagManager()
    
    # Create tags and add songs
    print("\n1. Setting up tags and songs...")
    manager.tag_index.create_tag("Rock")
    manager.tag_index.create_tag("Metal")
    
    all_songs = [
        Path(f"C:\\music\\song{i}.gp5") for i in range(5)
    ]
    
    manager.tag_index.add_song_to_tag("Rock", str(all_songs[0]))
    manager.tag_index.add_song_to_tag("Rock", str(all_songs[1]))
    manager.tag_index.add_song_to_tag("Metal", str(all_songs[2]))
    manager.tag_index.add_song_to_tag("Metal", str(all_songs[3]))
    # all_songs[4] is untagged
    
    print(f"   Created {len(all_songs)} songs")
    print(f"   Rock: 2 songs, Metal: 2 songs, Untagged: 1 song")
    
    # View all songs
    print("\n2. Viewing all songs (All mode)...")
    manager.set_current_tag(None)
    visible = manager.get_visible_songs(all_songs)
    print(f"   Visible songs: {len(visible)}")
    
    # View Rock songs
    print("\n3. Viewing Rock songs...")
    manager.set_current_tag("Rock")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Visible songs: {len(visible)}")
    print(f"   Songs: {[s.name for s in visible]}")
    
    # View Metal songs
    print("\n4. Viewing Metal songs...")
    manager.set_current_tag("Metal")
    visible = manager.get_visible_songs(all_songs)
    print(f"   Visible songs: {len(visible)}")
    print(f"   Songs: {[s.name for s in visible]}")
    
    print("\n✓ Demo 4 completed successfully!")


if __name__ == "__main__":
    print("\n" + "#"*60)
    print("# MySician Tag System - Demo")
    print("#"*60)
    
    try:
        demo_basic_operations()
        demo_tag_manager()
        demo_tag_persistence()
        demo_filtering()
        
        print("\n" + "="*60)
        print("ALL DEMOS COMPLETED SUCCESSFULLY! ✓")
        print("="*60)
        print("\nThe tag system is working correctly.")
        print("Next step: Integrate with MenuScreen for full UI support.")
        
    except Exception as e:
        print(f"\n❌ Error during demo: {e}")
        import traceback
        traceback.print_exc()
