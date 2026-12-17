# PaperB&W

PaperB&W wandelt Dokumentfotos lokal und ohne Cloud-Dienste in einzelne
schwarz-weiße PDFs für Paperless-ngx um.

## Bedienung

1. Quell- und Zielordner auswählen. Sie müssen unterschiedlich sein.
2. Optional ein Testbild auswählen und mit dem Schieberegler den Schwellenwert
   einstellen. Vorschau und Stapelverarbeitung verwenden dasselbe Verfahren.
3. **VERARBEITUNG STARTEN** drücken. Mit **Abbrechen** wird nach dem aktuellen
   Verarbeitungsschritt gestoppt; fertige PDFs bleiben erhalten.

Unterstützt werden JPG, JPEG, PNG, BMP, TIF und TIFF direkt im Quellordner;
Unterordner werden nicht durchsucht. Bei mehrseitigen TIFF-Dateien wird die
erste Seite verarbeitet. Je Datei entsteht ein PDF mit dem ursprünglichen
Dateinamen und einer Bildseite. Die Bildauflösung bleibt erhalten; im PDF sind
300 dpi hinterlegt. EXIF-Drehungen werden berücksichtigt.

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
Eine bereits vorhandene Verknüpfung gleichen Namens wird nur aktualisiert,
wenn sie auf dieselbe EXE zeigt. Nach dem Verschieben der EXE muss die
Verknüpfung entsprechend angepasst werden.

`scanner.ico` ist lokal eingebunden und kann bei Bedarf mit
`python generate_icon.py` aus Pillow neu erzeugt werden.

## Tests

Nach Installation der Abhängigkeiten aus dem Projektordner ausführen:

```text
python -m unittest discover -s tests -v
```
