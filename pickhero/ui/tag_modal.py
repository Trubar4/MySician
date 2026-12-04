"""Tag management modal dialog - stateless rendering."""

import pygame
from typing import Optional
from pickhero.tags.tag_index import TagIndex
from pickhero.ui.colors import get_theme


class TagModalState:
    """Persistent state for tag modal."""
    
    def __init__(self, tag_index: TagIndex):
        self.tag_index = tag_index
        self.all_tags = sorted(tag_index.get_all_tags())
        self.new_tag_input = ""
        self.input_active = False
        self.scroll_offset = 0
        self.editing_tag: Optional[str] = None
        self.edit_text = ""
        self.show_rename = False
        self.rename_old_name = ""
        self.rename_input = ""


_state_cache = {}


def get_or_create_state(tag_index: TagIndex) -> TagModalState:
    """Get or create modal state."""
    state_id = id(tag_index)
    if state_id not in _state_cache:
        _state_cache[state_id] = TagModalState(tag_index)
    return _state_cache[state_id]


def render_tag_management_modal(
    surface: pygame.Surface,
    tag_index: TagIndex,
    mouse_pos: tuple[int, int],
    event: Optional[pygame.event.Event] = None
) -> bool:
    """
    Render tag management modal and handle events.
    Returns True if modal should close.
    """
    state = get_or_create_state(tag_index)
    
    # Refresh tag list
    state.all_tags = sorted(tag_index.get_all_tags())
    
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
    
    # Layout constants
    list_start_y = dialog_y + 70
    item_height = 35
    input_y = dialog_y + dialog_h - 80
    
    # Handle event
    if event:
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                return True
            elif event.key == pygame.K_RETURN:
                if state.input_active:
                    # Create new tag
                    new_tag = state.new_tag_input.strip().lower()
                    if new_tag and new_tag not in [t.lower() for t in state.all_tags]:
                        tag_index.create_tag(new_tag)
                        tag_index.save()
                        state.all_tags = sorted(tag_index.get_all_tags())
                    state.new_tag_input = ""
                    state.input_active = False
                else:
                    return True
            elif event.key == pygame.K_BACKSPACE:
                if state.input_active:
                    state.new_tag_input = state.new_tag_input[:-1]
                elif state.show_rename:
                    state.rename_input = state.rename_input[:-1]
            elif event.unicode.isprintable():
                if state.input_active:
                    state.new_tag_input += event.unicode
                elif state.show_rename:
                    state.rename_input += event.unicode
        
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            mx, my = event.pos
            
            # Check + button for new tag
            plus_rect = pygame.Rect(dialog_x + 20, input_y, 40, 30)
            if plus_rect.collidepoint(event.pos):
                state.input_active = True
                state.new_tag_input = ""
                return False
            
            # Check tag list items
            for i, tag_name in enumerate(state.all_tags[:10]):
                y = list_start_y + i * item_height
                
                # Delete button
                del_x = dialog_x + dialog_w - 50
                del_rect = pygame.Rect(del_x, y + 7, 30, 20)
                if del_rect.collidepoint(event.pos):
                    tag_index.delete_tag(tag_name)
                    tag_index.save()
                    state.all_tags = sorted(tag_index.get_all_tags())
                    return False
                
                # Rename button
                rename_x = dialog_x + dialog_w - 120
                rename_rect = pygame.Rect(rename_x, y + 7, 60, 20)
                if rename_rect.collidepoint(event.pos):
                    state.show_rename = True
                    state.rename_old_name = tag_name
                    state.rename_input = tag_name
                    state.input_active = False
                    return False
            
            # Input field focus
            input_rect = pygame.Rect(dialog_x + 70, input_y + 5, dialog_w - 100, 24)
            if input_rect.collidepoint(event.pos):
                state.input_active = True
            elif event.button == 1:
                state.input_active = False
    
    # Draw overlay
    overlay = pygame.Surface((w, h))
    overlay.set_alpha(200)
    overlay.fill((0, 0, 0))
    surface.blit(overlay, (0, 0))
    
    # Draw dialog
    pygame.draw.rect(surface, t.menu_bg, (dialog_x, dialog_y, dialog_w, dialog_h), border_radius=8)
    pygame.draw.rect(surface, t.hud_text, (dialog_x, dialog_y, dialog_w, dialog_h), width=2, border_radius=8)
    
    # Title
    title = font_title.render("Manage Tags", True, t.hud_text)
    surface.blit(title, (dialog_x + 20, dialog_y + 20))
    
    # Tags list
    for i, tag_name in enumerate(state.all_tags[:10]):
        y = list_start_y + i * item_height
        
        # Tag name
        tag_text = font_item.render(tag_name, True, t.hud_text)
        surface.blit(tag_text, (dialog_x + 20, y + 7))
        
        # Rename button
        rename_x = dialog_x + dialog_w - 120
        rename_surf = font_small.render("rename", True, t.hud_accent)
        surface.blit(rename_surf, (rename_x, y + 8))
        
        # Delete button
        del_x = dialog_x + dialog_w - 50
        del_surf = font_item.render("−", True, t.hud_text)
        surface.blit(del_surf, (del_x, y + 5))
    
    # Input area
    plus_rect = pygame.Rect(dialog_x + 20, input_y, 40, 30)
    pygame.draw.rect(surface, t.menu_selected_bg, plus_rect, border_radius=4)
    pygame.draw.rect(surface, t.hud_accent, plus_rect, width=2, border_radius=4)
    plus_text = font_item.render("+", True, t.hud_accent)
    surface.blit(plus_text, (plus_rect.x + 8, plus_rect.y + 2))
    
    # Input box
    input_rect = pygame.Rect(dialog_x + 70, input_y + 5, dialog_w - 100, 24)
    if state.input_active:
        pygame.draw.rect(surface, t.menu_selected_bg, input_rect, border_radius=4)
        pygame.draw.rect(surface, t.hud_accent, input_rect, width=2, border_radius=4)
        input_text = font_small.render(state.new_tag_input if state.new_tag_input else "tag name...", True,
                                      t.hud_accent if state.new_tag_input else t.hud_text)
        surface.blit(input_text, (input_rect.x + 4, input_rect.y + 4))
    else:
        pygame.draw.rect(surface, t.menu_bg, input_rect, border_radius=4)
        pygame.draw.rect(surface, t.hud_text, input_rect, width=1, border_radius=4)
    
    # OK button
    ok_text = font_item.render("OK", True, t.hud_text)
    ok_y = dialog_y + dialog_h - 35
    surface.blit(ok_text, (dialog_x + dialog_w - 50, ok_y))
    
    # Hint
    hint = font_small.render("ESC to close", True, t.hud_text)
    surface.blit(hint, (dialog_x + 20, ok_y))
    
    return False


def render_rename_dialog(
    surface: pygame.Surface,
    old_name: str,
    all_tags: list[str],
    event: Optional[pygame.event.Event] = None
) -> Optional[str]:
    """
    Render rename dialog.
    Returns new name if confirmed, None if cancelled, old_name if still editing.
    """
    state = get_or_create_state(None)  # This is hacky - fix later
    
    t = get_theme()
    w, h = surface.get_size()
    
    dialog_w = 400
    dialog_h = 150
    dialog_x = (w - dialog_w) // 2
    dialog_y = (h - dialog_h) // 2
    
    font_title = pygame.font.Font(None, 24)
    font_input = pygame.font.Font(None, 18)
    font_small = pygame.font.Font(None, 14)
    
    # Handle event
    if event:
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                return None
            elif event.key == pygame.K_RETURN:
                new_name = state.rename_input.strip().lower()
                if new_name and new_name != old_name.lower() and new_name not in [t.lower() for t in all_tags if t != old_name]:
                    return new_name
                return old_name
            elif event.key == pygame.K_BACKSPACE:
                state.rename_input = state.rename_input[:-1]
            elif event.unicode.isprintable():
                state.rename_input += event.unicode
    
    # Draw overlay
    overlay = pygame.Surface((w, h))
    overlay.set_alpha(200)
    overlay.fill((0, 0, 0))
    surface.blit(overlay, (0, 0))
    
    # Draw dialog
    pygame.draw.rect(surface, t.menu_bg, (dialog_x, dialog_y, dialog_w, dialog_h), border_radius=8)
    pygame.draw.rect(surface, t.hud_text, (dialog_x, dialog_y, dialog_w, dialog_h), width=2, border_radius=8)
    
    # Title
    title = font_title.render("Rename Tag", True, t.hud_text)
    surface.blit(title, (dialog_x + 20, dialog_y + 20))
    
    # Input
    input_rect = pygame.Rect(dialog_x + 20, dialog_y + 60, dialog_w - 40, 32)
    pygame.draw.rect(surface, t.menu_selected_bg, input_rect, border_radius=4)
    pygame.draw.rect(surface, t.hud_accent, input_rect, width=2, border_radius=4)
    input_text = font_input.render(state.rename_input, True, t.hud_text)
    surface.blit(input_text, (input_rect.x + 8, input_rect.y + 6))
    
    # Hint
    hint = font_small.render("ENTER to save, ESC to cancel", True, t.hud_text)
    surface.blit(hint, (dialog_x + 20, dialog_y + 110))
    
    return old_name
