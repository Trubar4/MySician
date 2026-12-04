"""Simple modal dialogs for tag management.

Minimal implementation: just what's needed for tag operations.
Rendered directly into the menu without complex state management.
"""

import pygame
from typing import Optional


def show_input_dialog(
    surface: pygame.Surface,
    title: str,
    prompt: str,
    initial_text: str = ""
) -> Optional[str]:
    """Show a simple text input dialog. Blocking call."""
    from pickhero.ui.colors import get_theme
    
    t = get_theme()
    w, h = surface.get_size()
    
    # Dialog dimensions
    dialog_w = min(400, int(w * 0.8))
    dialog_h = 200
    dialog_x = (w - dialog_w) // 2
    dialog_y = (h - dialog_h) // 2
    
    input_text = initial_text
    input_rect = pygame.Rect(dialog_x + 20, dialog_y + 80, dialog_w - 40, 32)
    
    font_title = pygame.font.Font(None, 24)
    font_input = pygame.font.Font(None, 20)
    font_hint = pygame.font.Font(None, 16)
    
    running = True
    result = None
    
    clock = pygame.time.Clock()
    
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                elif event.key == pygame.K_RETURN:
                    result = input_text.strip().lower() if input_text.strip() else None
                    running = False
                elif event.key == pygame.K_BACKSPACE:
                    input_text = input_text[:-1]
                elif event.unicode.isprintable():
                    input_text += event.unicode
        
        # Draw semi-transparent overlay
        overlay = pygame.Surface((w, h))
        overlay.set_alpha(200)
        overlay.fill((0, 0, 0))
        surface.blit(overlay, (0, 0))
        
        # Draw dialog box
        pygame.draw.rect(surface, t.panel_bg, (dialog_x, dialog_y, dialog_w, dialog_h))
        pygame.draw.rect(surface, t.hud_text, (dialog_x, dialog_y, dialog_w, dialog_h), 2)
        
        # Title
        title_surf = font_title.render(title, True, t.hud_text)
        surface.blit(title_surf, (dialog_x + 20, dialog_y + 20))
        
        # Prompt
        prompt_surf = font_input.render(prompt, True, t.hud_text)
        surface.blit(prompt_surf, (dialog_x + 20, dialog_y + 50))
        
        # Input box
        pygame.draw.rect(surface, t.menu_selected_bg, input_rect, border_radius=4)
        pygame.draw.rect(surface, t.hud_accent, input_rect, width=2, border_radius=4)
        input_surf = font_input.render(input_text if input_text else "", True, t.hud_text)
        surface.blit(input_surf, (input_rect.x + 8, input_rect.y + 6))
        
        # Hint
        hint_surf = font_hint.render("ENTER to confirm, ESC to cancel", True, t.hud_text)
        surface.blit(hint_surf, (dialog_x + 20, dialog_y + 150))
        
        pygame.display.flip()
        clock.tick(60)
    
    return result


def show_confirm_dialog(
    surface: pygame.Surface,
    title: str,
    message: str
) -> bool:
    """Show a yes/no confirmation dialog. Blocking call."""
    from pickhero.ui.colors import get_theme
    
    t = get_theme()
    w, h = surface.get_size()
    
    # Dialog dimensions
    dialog_w = min(400, int(w * 0.8))
    dialog_h = 180
    dialog_x = (w - dialog_w) // 2
    dialog_y = (h - dialog_h) // 2
    
    # Button rectangles
    btn_w = 80
    btn_h = 32
    btn_y = dialog_y + 120
    btn_yes_x = dialog_x + dialog_w // 2 - btn_w - 10
    btn_no_x = dialog_x + dialog_w // 2 + 10
    
    yes_rect = pygame.Rect(btn_yes_x, btn_y, btn_w, btn_h)
    no_rect = pygame.Rect(btn_no_x, btn_y, btn_w, btn_h)
    
    font_title = pygame.font.Font(None, 24)
    font_msg = pygame.font.Font(None, 18)
    font_btn = pygame.font.Font(None, 16)
    
    running = True
    result = False
    
    clock = pygame.time.Clock()
    mouse_pos = pygame.mouse.get_pos()
    
    while running:
        mouse_pos = pygame.mouse.get_pos()
        
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE or event.key == pygame.K_n:
                    running = False
                elif event.key == pygame.K_y or event.key == pygame.K_RETURN:
                    result = True
                    running = False
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if yes_rect.collidepoint(event.pos):
                    result = True
                    running = False
                elif no_rect.collidepoint(event.pos):
                    running = False
        
        # Draw semi-transparent overlay
        overlay = pygame.Surface((w, h))
        overlay.set_alpha(200)
        overlay.fill((0, 0, 0))
        surface.blit(overlay, (0, 0))
        
        # Draw dialog box
        pygame.draw.rect(surface, t.panel_bg, (dialog_x, dialog_y, dialog_w, dialog_h))
        pygame.draw.rect(surface, t.hud_text, (dialog_x, dialog_y, dialog_w, dialog_h), 2)
        
        # Title
        title_surf = font_title.render(title, True, t.hud_text)
        surface.blit(title_surf, (dialog_x + 20, dialog_y + 20))
        
        # Message
        msg_surf = font_msg.render(message, True, t.hud_text)
        surface.blit(msg_surf, (dialog_x + 20, dialog_y + 60))
        
        # Buttons
        yes_color = t.hud_accent if yes_rect.collidepoint(mouse_pos) else t.hud_text
        no_color = t.hud_accent if no_rect.collidepoint(mouse_pos) else t.hud_text
        
        pygame.draw.rect(surface, t.menu_selected_bg, yes_rect, border_radius=4)
        pygame.draw.rect(surface, yes_color, yes_rect, width=2, border_radius=4)
        yes_text = font_btn.render("Yes", True, yes_color)
        surface.blit(yes_text, (yes_rect.x + (yes_rect.w - yes_text.get_width()) // 2,
                                yes_rect.y + (yes_rect.h - yes_text.get_height()) // 2))
        
        pygame.draw.rect(surface, t.menu_selected_bg, no_rect, border_radius=4)
        pygame.draw.rect(surface, no_color, no_rect, width=2, border_radius=4)
        no_text = font_btn.render("No", True, no_color)
        surface.blit(no_text, (no_rect.x + (no_rect.w - no_text.get_width()) // 2,
                               no_rect.y + (no_rect.h - no_text.get_height()) // 2))
        
        pygame.display.flip()
        clock.tick(60)
    
    return result
