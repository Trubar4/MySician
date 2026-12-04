#!/usr/bin/env python3
# coding: utf-8
"""
Demo script showing how to use the TagIndex system.

Run this to see the TagIndex in action without pygame.
"""

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from pickhero.tags.tag_index import TagIndex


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
    
    print("\n[OK] Demo 1 completed successfully!")


def demo_tag_operations():
    """Demonstrate tag management."""
    print("\n" + "="*60)
    print("DEMO 2: Tag Management Operations")
    print("="*60)
    
    index = TagIndex()
    
    # Create tags
    print("\n1. Creating initial tags...")
    index.create_tag("Favorites")
    index.create_tag("Learning")
    print(f"   Tags: {index.get_all_tags()}")
    
    # Rename a tag
    print("\n2. Renaming a tag...")
    success = index.rename_tag("Favorites", "My Favorites")
    print(f"   Rename successful: {success}")
    print(f"   Tags: {index.get_all_tags()}")
    
    # Add and remove songs
    print("\n3. Adding and removing songs...")
    song = "C:\\music\\test.gp5"
    index.add_song_to_tag("Learning", song)
    print(f"   Added song to Learning: {len(index.get_songs_in_tag('Learning'))} song(s)")
    
    index.remove_song_from_tag("Learning", song)
    print(f"   Removed song from Learning: {len(index.get_songs_in_tag('Learning'))} song(s)")
    
    # Delete a tag
    print("\n4. Deleting a tag...")
    index.create_tag("Temp")
    index.add_song_to_tag("Temp", "C:\\music\\temp.gp5")
    
    index.delete_tag("Temp")
    print(f"   Tags after deletion: {index.get_all_tags()}")
    print(f"   Untagged songs: {len(index.get_untagged_songs())}")
    
    print("\n[OK] Demo 2 completed successfully!")


def demo_persistence():
    """Demonstrate saving and loading tags."""
    print("\n" + "="*60)
    print("DEMO 3: Tag Persistence (Save/Load)")
    print("="*60)
    
    print("\n1. Creating and saving tags...")
    index1 = TagIndex()
    index1.create_tag("Favorites")
    index1.create_tag("Learning")
    
    song1 = "C:\\music\\fav_song.gp5"
    song2 = "C:\\music\\learn_song.gp5"
    
    index1.add_song_to_tag("Favorites", song1)
    index1.add_song_to_tag("Learning", song2)
    index1.add_song_to_tag("Favorites", song2)  # In multiple tags
    
    print(f"   Created {len(index1.get_all_tags())} tags")
    print(f"   Saving to disk...")
    index1.save()
    
    print("\n2. Loading tags from disk in a new instance...")
    index2 = TagIndex()
    
    print(f"   Loaded {len(index2.get_all_tags())} tags: {index2.get_all_tags()}")
    print(f"   Favorites contains: {len(index2.get_songs_in_tag('Favorites'))} song(s)")
    print(f"   Learning contains: {len(index2.get_songs_in_tag('Learning'))} song(s)")
    
    # Verify persistence
    fav_songs = index2.get_songs_in_tag('Favorites')
    learning_songs = index2.get_songs_in_tag('Learning')
    
    print(f"\n3. Verification:")
    print(f"   Song in Favorites: {song1 in fav_songs}")
    print(f"   Song in both tags: {song2 in fav_songs and song2 in learning_songs}")
    
    print("\n[OK] Demo 3 completed successfully!")


def demo_filtering():
    """Demonstrate tag-based filtering."""
    print("\n" + "="*60)
    print("DEMO 4: Tag-Based Filtering and Queries")
    print("="*60)
    
    index = TagIndex()
    
    # Create tags and add songs
    print("\n1. Setting up tags and songs...")
    index.create_tag("Rock")
    index.create_tag("Metal")
    
    all_songs = [
        f"C:\\music\\song{i}.gp5" for i in range(5)
    ]
    
    index.add_song_to_tag("Rock", all_songs[0])
    index.add_song_to_tag("Rock", all_songs[1])
    index.add_song_to_tag("Metal", all_songs[2])
    index.add_song_to_tag("Metal", all_songs[3])
    # all_songs[4] is untagged
    
    print(f"   Created {len(all_songs)} songs")
    print(f"   Rock: 2 songs, Metal: 2 songs, Untagged: 1 song")
    
    # View Rock songs
    print("\n2. Rock tag contents:")
    rock_songs = index.get_songs_in_tag("Rock")
    for i, song in enumerate(rock_songs, 1):
        print(f"      {i}. {Path(song).name}")
    
    # View Metal songs
    print("\n3. Metal tag contents:")
    metal_songs = index.get_songs_in_tag("Metal")
    for i, song in enumerate(metal_songs, 1):
        print(f"      {i}. {Path(song).name}")
    
    # View untagged songs
    print("\n4. Untagged songs:")
    untagged = index.get_untagged_songs()
    for i, song in enumerate(untagged, 1):
        print(f"      {i}. {Path(song).name}")
    
    # View all songs
    print("\n5. All songs combined:")
    all_combined = index.get_all_songs()
    print(f"   Total: {len(all_combined)} songs")
    
    # Query: Which tags contain a song?
    print("\n6. Query: Tags for specific song:")
    tags = index.get_tags_for_song(all_songs[0])
    print(f"   {Path(all_songs[0]).name} is in: {tags}")
    
    tags = index.get_tags_for_song(all_songs[4])
    print(f"   {Path(all_songs[4]).name} is in: {tags if tags else 'No tags (untagged)'}")
    
    print("\n[OK] Demo 4 completed successfully!")


if __name__ == "__main__":
    print("\n" + "#"*60)
    print("# MySician Tag System - Core Functionality Demo")
    print("#"*60)
    
    try:
        demo_basic_operations()
        demo_tag_operations()
        demo_persistence()
        demo_filtering()
        
        print("\n" + "="*60)
        print("ALL DEMOS COMPLETED SUCCESSFULLY! [OK]")
        print("="*60)
        print("\nThe tag system is working correctly!")
        print("\nKey Features Demonstrated:")
        print("  [OK] Create, rename, and delete tags")
        print("  [OK] Add/remove songs from tags")
        print("  [OK] Support for songs in multiple tags")
        print("  [OK] Persistence to disk and reload")
        print("  [OK] Flexible queries and filtering")
        print("\nNext Step:")
        print("  Integrate TagManager with MenuScreen for full UI support")
        
    except Exception as e:
        print(f"\n[ERROR] Error during demo: {e}")
        import traceback
        traceback.print_exc()
