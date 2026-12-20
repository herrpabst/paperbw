# PaperB&W

PaperB&W wandelt Dokumentfotos lokal und ohne Cloud-Dienste in einzelne
Graustufen- oder Schwarz-Weiß-PDFs für Paperless-ngx um.

## Bedienung

Die Anwendung enthält drei Tabs. Wichtige Aktionen und Ordnerauswahlen
verwenden eigene Pixel-Icons im Retro-Stil; der bestehende klassische
Windows-Stil bleibt erhalten.

### Bildverarbeitung

1. Einen Quellordner auswählen. Die unterstützten Bilder werden alphabetisch
   aufgelistet und das erste Bild automatisch für die Ergebnisvorschau
   ausgewählt. Ein anderes Bild kann einzeln angeklickt werden.
2. **Graustufen** bestimmt die Anzahl der
   Helligkeitsstufen von 2 (Schwarz-Weiß, Voreinstellung) bis 256 (feine
   Graustufen). Der Regler springt von 2 auf 8 und danach in Achterschritten.
   **Helligkeit / S/W-Schwelle** steuert bei Graustufen den
   Wert, ab dem Bildbereiche weiß werden; bei 2 Stufen ist es der bisherige
   Schwarz-Weiß-Schwellenwert. **Begradigen** dreht Bilder nur bei eindeutig erkennbarer Neigung
   anhand von Textzeilen oder Blatträndern. Unsichere Bilder bleiben unverändert;
   es erfolgt keine perspektivische Entzerrung. Vorschau und Stapelverarbeitung
   verwenden dieselben Einstellungen.
3. Einen anderen Zielordner auswählen und **ALLE BILDER IN PDFS UMWANDELN**
   drücken. Das ausgewählte Bild dient nur der Vorschau; verarbeitet werden
   alle Bilder im Quellordner. Wenn sich der Ordnerinhalt vor dem Start geändert
   hat, wird die Liste aktualisiert und die Umwandlung muss erneut gestartet
   werden. Beim Schließen während der Verarbeitung wird nach dem aktuellen
   Schritt gestoppt; fertige PDFs bleiben erhalten. Im Zielordner
   wird ein Unterordner `Originale` angelegt, der unveränderte Kopien der
   verarbeiteten Fotos unter ihren ursprünglichen Dateinamen enthält.

Die Ordnerpfade lassen sich markieren und kopieren. Der zuletzt im
Ordnerdialog gewählte Ort wird je Auswahlzweck getrennt gemerkt: Quell- und
Zielordner der Bildverarbeitung, Umbenennen und Zusammenfassen.
Das gilt auch nach einem Neustart. Die zuletzt gewählten Quell- und Zielordner
stehen dann direkt in den Feldern. In der Bildverarbeitung können sie geändert
oder erneut verwendet werden; manuelle Änderungen werden nach Abschluss der
Eingabe gespeichert. In den beiden anderen Reitern lädt **Öffnen** den
angezeigten Quellordner, ohne ihn erneut suchen zu müssen.
Für noch nicht verwendete Ordnerauswahlen dient der zuvor gemeinsam gespeicherte
Ort als Ausgangspunkt, bis dort ein eigener Ort gewählt wird.

In allen Vorschauen vergrößert oder verkleinert das Mausrad die Ansicht.
Mit gedrücktem Mausrad lässt sich ein vergrößerter Ausschnitt verschieben.
Für die Vorschau werden Bilder und PDF-Seiten bei Bedarf höher aufgelöst
geladen; große Vorschauen sind auf etwa 16 Megapixel begrenzt.

### Dateien umbenennen

1. Zuerst im Tab **Bildverarbeitung** die Bilder in Kontrast-PDFs umwandeln.
   Danach im Tab **Dateien umbenennen** den Zielordner der PDFs als Quellordner
   auswählen.
2. Die direkt darin enthaltenen Bild- und PDF-Dateien werden alphabetisch
   durchgegangen. Bei PDFs wird die erste Seite als Vorschau angezeigt. Den
   neuen Dateinamen ohne Erweiterung eingeben und **Speichern & Weiter**
   drücken. Die ursprüngliche Erweiterung bleibt erhalten. Zu einem PDF wird
   das gleichnamige Bild im Unterordner `Originale` automatisch mit umbenannt.
   Mehrdeutige Zuordnungen oder Namenskonflikte werden gemeldet; dabei wird
   keine der Dateien überschrieben.
3. **Überspringen** lässt eine Datei unverändert; **Abbrechen** beendet den
   Durchlauf. Bereits umbenannte Dateien behalten ihren neuen Namen.
4. Schnellvorlagen setzen ihren Präfix vor den Namen. Unter **Vorlagen
   verwalten...** lassen sich Vorlagen hinzufügen, umbenennen, löschen und
   sortieren. **F1–F8** wählen die ersten acht Vorlagen; **Enter** speichert
   die aktuelle Datei, **Pfeil rechts** überspringt sie und **Strg+Z** macht
   die letzte Umbenennung einschließlich des zugehörigen Originalbilds rückgängig.

### Dateien zusammenfassen

1. Einen Quellordner auswählen. Unterstützte PDF- und Bilddateien werden
   alphabetisch aufgelistet; die gerade angeklickte Datei erscheint in der
   Vorschau. Bei PDFs wird die erste Seite angezeigt.
2. Die gewünschten Dateien mit Strg oder Umschalt mehrfach auswählen. Sie
   werden in der Reihenfolge der Liste zusammengefügt. Eingabe-PDFs werden
   seitenweise übernommen, Bilder als PDF-Seiten ergänzt.
3. Einen neuen Namen ohne Erweiterung eingeben und **Speichern** wählen. Die
   gemeinsamen Schnellvorlagen und **F1–F8** stehen auch hier zur Verfügung.
   Die neue PDF wird im Quellordner erstellt und die Dateiliste neu geladen.
   Vorhandene Dateien werden nicht überschrieben.
4. Optional **Ursprüngliche Dateien löschen** auswählen. Erst nach erfolgreicher
   PDF-Erstellung werden unveränderte Quelldateien gelöscht; nicht gelöschte
   Dateien werden gemeldet. Das Löschen ist nicht rückgängig zu machen.

Früher begonnene Dokumentengruppen werden beim Öffnen ihres Ordners im neuen
Reiter zur Fortsetzung angeboten.

Beide Arbeitsabläufe speichern ihren Fortschritt lokal. Beim Programmstart
werden die Ordnerfelder wie oben beschrieben vorbelegt. Die Bildverarbeitung
zeigt das erste unterstützte Bild des gespeicherten Quellordners automatisch
in der Vorschau; die anderen Vorgänge bleiben zunächst geschlossen. Beim erneuten Öffnen
eines Ordners mit Fortschritt kann der Vorgang fortgesetzt, neu gestartet oder
zurückgesetzt werden. Geänderte Dateien werden anhand von Dateigröße und
Änderungszeit erkannt; bei der Bildverarbeitung wird eine Ausgabe nur dann als
erledigt gewertet, wenn der Erfolg gespeichert ist und die PDF-Ausgabe noch
den gespeicherten Dateidaten entspricht. **Strg+Z** stellt eine Datei nur wieder her, wenn sie seit der
Umbenennung nicht verändert wurde und der ursprüngliche Name frei ist. Bei
zugehörigen Originalbildern gilt dies für beide Dateien.

Fortschritt und Schnellvorlagen werden in `progress.sqlite3` im lokalen
Anwendungsdatenordner gespeichert. Fehlerprotokolle stehen dort in
`paperbw.log`.

Die Bildverarbeitung unterstützt JPG, JPEG, PNG, BMP, TIF und TIFF direkt im
Quellordner; Unterordner werden nicht durchsucht. Bei mehrseitigen TIFF-Dateien
wird die erste Seite verarbeitet. Je Datei entsteht ein PDF mit dem
ursprünglichen Dateinamen und einer Bildseite. Die Bildauflösung bleibt
erhalten; im PDF sind 300 dpi hinterlegt. Graustufen werden verlustfrei mit
8 Bit pro Pixel gespeichert, Schwarz-Weiß mit 1 Bit. EXIF-Drehungen werden
berücksichtigt. Fortgesetzte alte Vorgänge ohne Graustufeneinstellung verwenden
weiterhin Schwarz-Weiß.

Der Umbenennungs-Tab unterstützt JPG, JPEG, PNG, BMP, TIF, TIFF und PDF direkt
im ausgewählten Ordner. Für die Vorschau werden Bilder verkleinert geladen;
PDFs werden auf die erste Seite begrenzt. Die Originaldateien werden dadurch
nicht verändert.

Vorhandene PDFs und doppelte Ausgabenamen werden vor dem Start als
Namenskonflikt gemeldet. Auch später auftretende Konflikte werden nicht
überschrieben. Fehlerhafte Bilder werden gemeldet; die übrigen werden weiter
verarbeitet. Gleichnamige Originalkopien werden nur wiederverwendet, wenn ihr
Inhalt übereinstimmt; bei anderem Inhalt wird das Bild nicht verarbeitet und
die vorhandene Kopie bleibt erhalten. Fehlende Kopien bereits erledigter
Bilder werden beim Fortsetzen nachgetragen. Die Quelldateien bleiben
unverändert. Kopien im Zielordner ersetzen keine separate Datensicherung.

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
Python-Umgebung vorhanden bleiben. Während des Neubaus erscheint ein
Update-Fenster statt eines Terminals. Der Laufbalken zeigt Aktivität, aber
keinen geschätzten Prozentwert. Ohne Änderungen startet die Anwendung ohne
Update-Fenster. Wenn der Build fehlschlägt, zeigt ein Fehlerdialog auf Wunsch
die Build-Ausgabe; die alte EXE wird nicht gestartet. Ein GitHub-Update wird
nicht automatisch heruntergeladen. Die EXE kann weiterhin eigenständig auf anderen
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
