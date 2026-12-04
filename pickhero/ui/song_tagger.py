"""Song tagging UI component."""

import pygame
from pathlib import Path
from pickhero.tags.tag_index import TagIndex
from pickhero.ui.colors import get_theme


class SongTaggerState:
    """State for song tagging modal."""
    
    def __init__(self, song_path: Path, tag_index: TagIndex):
        self.song_path = song_path
        self.tag_index = tag_index
        self.all_tags = sorted(tag_index.get_all_tags())
        self.selected_tags = set(tag_index.get_tags_for_song(song_path))
        self.scroll_offset = 0
        self._has_changed = False
    
    def toggle_tag(self, tag_name: str) -> None:
        """Toggle tag selection."""
        if tag_name in self.selected_tags:
            self.selected_tags.discard(tag_name)
        else:
            self.selected_tags.add(tag_name)
        self._has_changed = True
    
    def save(self) -> bool:
        """Save changes and return True if changes were made."""
        if not self._has_changed:
            return False
        
        # Clear old tags
        old_tags = set(self.tag_index.get_tags_for_song(self.song_path))
        for tag in old_tags:
            self.tag_index.remove_song_from_tag(self.song_path, tag)
        
        # Add new tags
        for tag in self.selected_tags:
            self.tag_index.add_song_to_tag(self.song_path, tag)
        
        self.tag_index.save()
        return True


_song_tagger_state = None


def show_song_tagger_modal(
    surface: pygame.Surface,
    song_path: Path,
    tag_index: TagIndex,
    event: pygame.event.Event = None
) -> bool:
    """
    Show song tagging modal.
    Returns True if modal should close.
    """
    global _song_tagger_state
    
    if _song_tagger_state is None:
        _song_tagger_state = SongTaggerState(song_path, tag_index)
    
    state = _song_tagger_state
    
    t = get_theme()
    w, h = surface.get_size()
    
    # Dialog dimensions
    dialog_w = min(500, int(w * 0.85))
    dialog_h = min(600, int(h * 0.85))
    dialog_x = (w - dialog_w) // 2
    dialog_y = (h - dialog_h) // 2
    
    font_title = pygame.font.Font(None, 28)
    font_item = pygame.font.Font(None, 20)
    font_small = pygame.font.Font(None, 16)
    
    # Layout
    list_start_y = dialog_y + 70
    item_height = 40
    max_visible = (dialog_h - 150) // item_height
    
    # Handle event
    if event:
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                state.save()
                _song_tagger_state = None
                return True
            elif event.key == pygame.K_RETURN:
                state.save()
                _song_tagger_state = None
                return True
        
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            mx, my = event.pos
            
            # Click OK button
            ok_rect = pygame.Rect(dialog_x + dialog_w - 100, dialog_y + dialog_h - 50, 80, 40)
            if ok_rect.collidepoint(event.pos):
                state.save()
                _song_tagger_state = None
                return True
            
            # Click tag items
            for i, tag_name in enumerate(state.all_tags[state.scroll_offset:state.scroll_offset + max_visible]):
                y = list_start_y + (i * item_height)
                tag_rect = pygame.Rect(dialog_x + 20, y, dialog_w - 40, item_height - 4)
                
                if tag_rect.collidepoint(event.pos):
                    state.toggle_tag(tag_name)
                    return False
    
    # Draw overlay
    overlay = pygame.Surface((w, h))
    overlay.set_alpha(200)
    overlay.fill((0, 0, 0))
    surface.blit(overlay, (0, 0))
    
    # Draw dialog
    pygame.draw.rect(surface, t.menu_bg, (dialog_x, dialog_y, dialog_w, dialog_h), border_radius=8)
    pygame.draw.rect(surface, t.hud_text, (dialog_x, dialog_y, dialog_w, dialog_h), width=2, border_radius=8)
    
    # Title
    title = font_title.render("Tag Song", True, t.hud_text)
    song_name = song_path.stem
    if len(song_name) > 40:
        song_name = song_name[:37] + "..."
    title_line = font_small.render(song_name, True, t.hud_accent)
    surface.blit(title, (dialog_x + 20, dialog_y + 20))
    surface.blit(title_line, (dialog_x + 20, dialog_y + 45))
    
    # Tags list
    for i, tag_name in enumerate(state.all_tags[state.scroll_offset:state.scroll_offset + max_visible]):
        y = list_start_y + (i * item_height)
        is_selected = tag_name in state.selected_tags
        
        # Background
        if is_selected:
            pygame.draw.rect(surface, t.hud_accent, (dialog_x + 20, y, dialog_w - 40, item_height - 4), border_radius=4)
            tag_text = font_item.render(tag_name, True, t.menu_bg)
        else:
            pygame.draw.rect(surface, t.menu_bg, (dialog_x + 20, y, dialog_w - 40, item_height - 4), border_radius=4)
            pygame.draw.rect(surface, t.hud_text, (dialog_x + 20, y, dialog_w - 40, item_height - 4), width=1, border_radius=4)
            tag_text = font_item.render(tag_name, True, t.hud_text)
        
        surface.blit(tag_text, (dialog_x + 30, y + 8))
    
    # OK button
    ok_rect = pygame.Rect(dialog_x + dialog_w - 100, dialog_y + dialog_h - 50, 80, 40)
    pygame.draw.rect(surface, t.hud_accent, ok_rect, border_radius=4)
    ok_text = font_small.render("OK", True, t.menu_bg)
    ok_text_rect = ok_text.get_rect(center=ok_rect.center)
    surface.blit(ok_text, ok_text_rect)
    
    # Hint
    hint = font_small.render("Click tags to select/deselect", True, t.hud_text)
    surface.blit(hint, (dialog_x + 20, dialog_y + dialog_h - 60))
    
    return False


def get_song_tags_display(song_path: Path, tag_index: TagIndex) -> str:
    """Get a string representation of song tags for display."""
    tags = sorted(tag_index.get_tags_for_song(song_path))
    if not tags:
        return "#Tags"
    return "#" + " #".join(tags[:3])  # Show max 3 tags
