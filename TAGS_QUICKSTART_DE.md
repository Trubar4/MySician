# MySician Tag-System - Schnellstart (Deutsch)

## Installation & Start

```bash
# App starten
python -m pickhero
```

## Tag-Navigation

Wenn Sie die Songübersicht sehen:

### Zwischen Tags wechseln
- **Shift + Pfeiltaste rechts** → Nächster Tag
- **Shift + Pfeiltaste links** → Vorheriger Tag
- Oben sehen Sie alle verfügbaren Tags als Buttons ("Alles", "Rock", "Blues", etc.)

### Songs zu Tags hinzufügen/entfernen
1. Wählen Sie einen Song (mit Pfeiltasten oder Mausklick)
2. **Ctrl + M** → Song zu aktuellem Tag hinzufügen
3. **Ctrl + D** → Song aus aktuellem Tag entfernen

## Wie Tags funktionieren

- **"Alles" Tag**: Zeigt alle Songs ohne Filter
- **Custom Tags**: Jeder Tag zeigt nur Songs in diesem Tag
- **Multi-Tag**: Ein Song kann in mehreren Tags gleichzeitig sein
- **Filter wirken lokal**: Sortierung und Suche beziehen sich nur auf Songs im aktuellen Tag
- **Automatisches Speichern**: Tags werden in `~/.pickhero/tags_index.json` gespeichert

## Beispiel

```
1. App starten → "Alles" Tag mit allen Songs
2. Shift+Right → "Favorites" Tag (wenn vorhanden)
3. Pfeiltasten für einen Song navigieren
4. Ctrl+M → Song zu "Favorites" hinzufügen
5. Shift+Left → Zurück zu "Alles"
6. Der Song ist nun in beiden Tags
```

## Tastaturübersicht

| Taste | Was passiert |
|-------|--------------|
| Shift+Right | Zu nächstem Tag springen |
| Shift+Left | Zu vorherigem Tag springen |
| Ctrl+M | Aktiven Song zu aktuellem Tag hinzufügen |
| Ctrl+D | Aktiven Song aus aktuellem Tag entfernen |
| Pfeiltasten ↑↓ | Song in Liste auswählen |
| Enter | Song spielen |

## Häufige Fragen

**F: Welche Tag existieren?**
A: Sie sehen alle Tags oben als Chips. Momentan können Tags nur per Code erstellt werden (das ist noch geplant).

**F: Was passiert wenn ich einen Tag lösche?**
A: Der Tag wird gelöscht, aber die Songs NICHT. Sie sind dann nur dem Tag nicht mehr zugeordnet.

**F: Kann ein Song in mehreren Tags sein?**
A: Ja! Das ist das Kernfeature. Ein Song kann überall sein wo Sie ihn haben wollen.

**F: Werden Tags gespeichert?**
A: Ja, automatisch in `~/.pickhero/tags_index.json`.

**F: Kann ich Tags mit der Maus statt Tastatur verwenden?**
A: Ja, Sie können auf die Tag-Chips oben klicken zum Wechseln.

## Für Entwickler

```bash
# Tests ausführen
python -m pytest tests/test_tags.py tools/test_tag_integration.py -v

# Mit verbosem Output
python -m pytest tests/test_tags.py -v -s
```

Siehe auch:
- [tag_manager.py](/pickhero/tags/tag_manager.py) - UI-Layer
- [tag_index.py](/pickhero/tags/tag_index.py) - Datenmodell
- [TAG_SYSTEM_COMPLETE.md](/TAG_SYSTEM_COMPLETE.md) - Technische Details
