# Tag System - Benutzerhandbuch

Das Tag-System ist jetzt in die MenuScreen integriert! Sie können damit Songs in verschiedene Tags organisieren.

## Wie man die App startet

```bash
python -m pickhero
```

## Tag-Funktionen (Tastenkombinationen)

### Tag-Navigation
- **Shift + Pfeiltaste rechts**: Zum nächsten Tag wechseln
- **Shift + Pfeiltaste links**: Zum vorherigen Tag wechseln

### Song-Verwaltung
- **Ctrl + M**: Song zu aktuellem Tag hinzufügen
- **Ctrl + D**: Song aus aktuellem Tag entfernen

## Anzeige

- **Tag-Chips** oben auf dem Bildschirm zeigen alle verfügbaren Tags
- **"Alles"** zeigt alle Songs (Standard-Ansicht)
- Der aktive Tag ist hervorgehoben

## Wie Tags funktionieren

1. Ein Song kann in mehreren Tags gleichzeitig sein
2. Die Filter (Suchtext, Stimmung, etc.) beziehen sich nur auf Songs im aktuellen Tag
3. Wenn Sie einen Tag löschen, werden die Songs NICHT gelöscht, nur dem Tag entfernt
4. Tags werden automatisch in `~/.pickhero/tags_index.json` gespeichert

## Beispiel-Workflow

1. Starten Sie die App: `python -m pickhero`
2. Sie sehen den "Alles" Tag mit allen Songs
3. Drücken Sie **Shift+Pfeiltaste rechts** um zu verschiedenen Tags zu navigieren
4. Wählen Sie einen Song und drücken **Ctrl+M** um ihn zum aktuellen Tag hinzuzufügen
5. Drücken Sie **Shift+Pfeiltaste rechts** um zu "Alles" zurück zu wechseln und alle Songs zu sehen

## Technische Details

- **Datenbank**: `~/.pickhero/tags_index.json`
- **Thread-sicher**: TagIndex verwendet Locks für sichere Concurrency
- **Persistent**: Alle Tags werden automatisch gespeichert
- **Path-Normalisierung**: Pfade werden standardisiert um Duplikate zu vermeiden

## Testen

Für Entwickler:

```bash
# Unit-Tests
python -m pytest tests/test_tags.py -v

# Integration-Test
python -m pytest tools/test_tag_integration.py -v
```

## Bekannte Einschränkungen

- Für eine vollständige Liste muss man noch einen Tag-Manager oder UI für Tag-Erstellung hinzufügen
- Momentan können Tags nur per Code (via Python) erstellt werden
- Eine weitere UI für Tag-Management ist geplant
