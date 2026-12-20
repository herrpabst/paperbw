# PaperB&W

PaperB&W wandelt Dokumentfotos lokal und ohne Cloud-Dienste in einzelne
schwarz-weiße PDFs für Paperless-ngx um.

## Bedienung

Die Anwendung enthält zwei Tabs:

### Bildverarbeitung

1. Quell- und Zielordner auswählen. Sie müssen unterschiedlich sein.
2. Optional ein Testbild auswählen und mit dem Schieberegler den Schwellenwert
   einstellen. Vorschau und Stapelverarbeitung verwenden dasselbe Verfahren.
3. **VERARBEITUNG STARTEN** drücken. Mit **Abbrechen** wird nach dem aktuellen
   Verarbeitungsschritt gestoppt; fertige PDFs bleiben erhalten.

Die Ordnerpfade lassen sich markieren und kopieren. Der zuletzt im
Ordnerdialog gewählte Ort wird für spätere Ordnerauswahlen gemerkt, auch nach
einem Neustart.

### Dateien umbenennen

1. Zuerst im Tab **Bildverarbeitung** die Bilder in Kontrast-PDFs umwandeln.
   Danach im Tab **Dateien umbenennen** den Zielordner der PDFs als Quellordner
   auswählen.
2. Die direkt darin enthaltenen Bild- und PDF-Dateien werden alphabetisch
   durchgegangen. Bei PDFs wird die erste Seite als Vorschau angezeigt. Den
   neuen Dateinamen ohne Erweiterung eingeben und **Speichern & Weiter**
   drücken. Die ursprüngliche Erweiterung bleibt erhalten.
3. **Überspringen** lässt eine Datei unverändert; **Abbrechen** beendet den
   Durchlauf. Bereits umbenannte Dateien behalten ihren neuen Namen.
4. Für ein mehrseitiges Dokument **Zum Dokument hinzufügen** wählen und die
   gewünschten Seiten sammeln. **Seite entfernen** korrigiert die Auswahl;
   **Dokument abschließen** erstellt daraus eine PDF-Datei. Eingabe-PDFs werden
   seitenweise übernommen, Bilder werden als PDF-Seiten ergänzt. Quelldateien
   bleiben unverändert und vorhandene Ausgaben werden nicht überschrieben.
5. Schnellvorlagen setzen ihren Präfix vor den Namen. Unter **Vorlagen
   verwalten...** lassen sich Vorlagen hinzufügen, umbenennen, löschen und
   sortieren. **F1–F8** wählen die ersten acht Vorlagen; **Enter** speichert
   die aktuelle Datei, **Pfeil rechts** überspringt sie und **Strg+Z** macht
   die letzte Umbenennung rückgängig.

Beide Arbeitsabläufe speichern ihren Fortschritt lokal. Beim nächsten Start
wird der zuletzt verwendete Vorgang zur Fortsetzung angeboten. Beim Öffnen
eines Ordners mit Fortschritt kann der Vorgang fortgesetzt, neu gestartet oder
zurückgesetzt werden. Geänderte Dateien werden anhand von Dateigröße und
Änderungszeit erkannt; bei der Bildverarbeitung wird eine Ausgabe nur dann als
erledigt gewertet, wenn der Erfolg gespeichert ist und die PDF-Ausgabe noch
den gespeicherten Dateidaten entspricht. Ein abgebrochener Dokumentaufbau
bleibt als Gruppe gespeichert und kann nach Möglichkeit wiederhergestellt
werden. **Strg+Z** stellt eine Datei nur wieder her, wenn sie seit der
Umbenennung nicht verändert wurde und der ursprüngliche Name frei ist.

Fortschritt und Schnellvorlagen werden in `progress.sqlite3` im lokalen
Anwendungsdatenordner gespeichert. Fehlerprotokolle stehen dort in
`paperbw.log`.

Die Bildverarbeitung unterstützt JPG, JPEG, PNG, BMP, TIF und TIFF direkt im
Quellordner; Unterordner werden nicht durchsucht. Bei mehrseitigen TIFF-Dateien
wird die erste Seite verarbeitet. Je Datei entsteht ein PDF mit dem
ursprünglichen Dateinamen und einer Bildseite. Die Bildauflösung bleibt
erhalten; im PDF sind 300 dpi hinterlegt. EXIF-Drehungen werden berücksichtigt.

Der Umbenennungs-Tab unterstützt JPG, JPEG, PNG, BMP, TIF, TIFF und PDF direkt
im ausgewählten Ordner. Für die Vorschau werden Bilder verkleinert geladen;
PDFs werden auf die erste Seite begrenzt. Die Originaldateien werden dadurch
nicht verändert.

Vorhandene PDFs und doppelte Ausgabenamen werden vor dem Start als
Namenskonflikt gemeldet. Auch später auftretende Konflikte werden nicht
überschrieben. Fehlerhafte Bilder werden gemeldet; die übrigen werden weiter
verarbeitet. Die Originaldateien bleiben unverändert.

## EXE erstellen

Unter Windows eine 64-Bit-Python-Installation ab Version 3.10 mit `venv` und
Internetzugang für die erstmalige Installation der Abhängigkeiten bereitstellen.
Dann `build.bat` starten. Das Skript erstellt eine lokale virtuelle Umgebung,
installiert die Abhängigkeiten und baut `dist\PaperB&W.exe`. Die EXE benötigt
auf dem Zielrechner weder Python noch Internet. Der erste Start kann durch das
Entpacken der Einzeldatei etwas länger dauern.

Das Skript erstellt außerdem die Verknüpfung **PaperB&W** auf dem Desktop.
Beim Start über diese Verknüpfung werden lokale Änderungen am Quellcode erkannt
und die EXE bei Bedarf neu gebaut. Dazu müssen der Projektordner und seine
Python-Umgebung vorhanden bleiben. Die erste Prüfung nach dieser Umstellung
baut die EXE einmal neu. Wenn der Build fehlschlägt, wird eine Fehlermeldung
angezeigt und die alte EXE nicht gestartet. Ein GitHub-Update wird nicht
automatisch heruntergeladen. Die EXE kann weiterhin eigenständig auf anderen
Rechnern verwendet werden, dort aber ohne automatische Neubauten.
Eine bereits vorhandene Verknüpfung gleichen Namens wird nur aktualisiert,
wenn sie zu diesem Projekt gehört. Nach dem Verschieben des Projektordners
muss `build.bat` erneut ausgeführt und gegebenenfalls die alte Verknüpfung
entfernt werden.

`scanner.ico` ist lokal eingebunden und kann bei Bedarf mit
`python generate_icon.py` aus Pillow neu erzeugt werden.

## Tests

Nach Installation der Abhängigkeiten aus dem Projektordner ausführen:

```text
python -m unittest discover -s tests -v
```
