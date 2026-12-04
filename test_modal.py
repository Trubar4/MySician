import pygame
from pickhero.ui.menu import MenuScreen
from pathlib import Path

pygame.init()
pygame.display.set_mode((100, 100))

# Test: Check if modal blocking code works
screen = MenuScreen(Path.cwd() / 'songs')

# Simulate opening song tagger modal
screen._show_song_tagger_modal = True
screen._tagging_song_path = Path('test.gp5')

# Create a test key event - C key should be blocked
event = pygame.event.Event(pygame.KEYDOWN, {'key': pygame.K_c})

result = screen.handle_event(event)
print(f'Modal flag: {screen._show_song_tagger_modal}')
print(f'Key C event returned: {result}')
print(f'Expected: None (key blocked)')
print()

# Test normal operation (no modal)
screen._show_song_tagger_modal = False
result = screen.handle_event(event)
print(f'Without modal, C key returned: {result}')
print('(Should NOT be None - key should propagate)')
