# PaperB&W

PaperB&W wandelt Dokumentfotos lokal und ohne Cloud-Dienste in einzelne
Graustufen- oder Schwarz-Weiß-PDFs für Paperless-ngx um.

## Bedienung

Die Anwendung enthält einen gemeinsamen Arbeitsbereich und zwei klassische
Ansichten. Wichtige Aktionen und Ordnerauswahlen
verwenden eigene Pixel-Icons im Retro-Stil; der bestehende klassische
Windows-Stil bleibt erhalten.
Eine kurze Einführung ist im Programm über **Hilfe → Anleitung...** erreichbar.

### Dokumente vorbereiten

Im gemeinsamen Arbeitsbereich Quelldateien markieren und mit **Seiten
hinzufügen** zur Dokumentliste übernehmen. Einzelne PDF- und TIFF-Seiten
lassen sich in der Vorschau ansehen, drehen und in der Liste sortieren.
Optional werden Bildseiten optimiert und begradigt; PDF-Seiten bleiben bei der
Bildoptimierung unverändert. OCR kann für das erstellte PDF aktiviert werden.
Text aus einer vorhandenen Textebene kann als Name markiert werden; **Text für
Dateinamen** erzeugt dafür bei Bedarf eine temporäre OCR-Vorschau.
Schnellvorlagen bleiben dabei erhalten.

Das Ergebnis kann ein gemeinsames PDF oder je Quelldatei ein PDF sein.
Der Zielordner wird separat gewählt; Quellen bleiben unverändert und vorhandene
Ausgaben werden nicht überschrieben. Bei Fehlern einzelner Ausgaben läuft die
Verarbeitung der übrigen Ausgaben weiter. **Abbrechen** stoppt nach dem
aktuellen Verarbeitungsschritt.
Die Seitenliste, Reihenfolge und Einstellungen werden als lokaler
Arbeitsstand gespeichert. Fehlende oder veränderte Quelldateien werden beim
Wiederherstellen gemeldet und nicht ungeprüft übernommen.

Die bisherigen Funktionen sind weiterhin in den klassischen Ansichten nutzbar.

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
   verwenden dieselben Einstellungen. **Texterkennung (Deutsch und Englisch)**
   ergänzt optional bei allen erzeugten PDFs lokal eine unsichtbare, durchsuchbare
   Textebene. Ergebnisse und dateibezogene OCR-Fehler werden am Ende aufgelistet.
3. Die gewünschten Bilder auswählen, einen anderen Zielordner auswählen und
   **AUSGEWÄHLTE BILDER IN PDFS UMWANDELN** drücken. Wenn sich der Ordnerinhalt vor dem Start geändert
   hat, wird die Liste aktualisiert und die Umwandlung muss erneut gestartet
   werden. Beim Schließen während der Verarbeitung wird nach dem aktuellen
   Schritt gestoppt; fertige PDFs bleiben erhalten. Die Quelldateien bleiben
   unverändert; es werden keine zusätzlichen Originalkopien angelegt.

Die Ordnerpfade lassen sich markieren und kopieren. Der zuletzt im
Ordnerdialog gewählte Ort wird je Auswahlzweck getrennt gemerkt: Quell- und
Zielordner der Bildverarbeitung und Dateien bearbeiten.
Das gilt auch nach einem Neustart. Die zuletzt gewählten Quell- und Zielordner
stehen dann direkt in den Feldern. In der Bildverarbeitung können sie geändert
oder erneut verwendet werden; manuelle Änderungen werden nach Abschluss der
Eingabe gespeichert. In **Dateien bearbeiten** wird der zuletzt verwendete
Quellordner beim Start automatisch geladen. **Aktualisieren** liest ihn bei
Bedarf erneut ein.
Für noch nicht verwendete Ordnerauswahlen dient der zuvor gemeinsam gespeicherte
Ort als Ausgangspunkt, bis dort ein eigener Ort gewählt wird.

In allen Vorschauen vergrößert oder verkleinert das Mausrad die Ansicht.
Mit gedrücktem Mausrad lässt sich ein vergrößerter Ausschnitt verschieben.
Für die Vorschau werden Bilder und PDF-Seiten bei Bedarf höher aufgelöst
geladen; große Vorschauen sind auf etwa 16 Megapixel begrenzt.

### Dateien bearbeiten

1. Einen Quellordner auswählen. Unterstützte PDF- und Bilddateien werden
   alphabetisch aufgelistet; die gerade angeklickte Datei erscheint in der
   Vorschau. Bei PDFs wird die erste Seite angezeigt.
2. Eine Datei auswählen und **Umbenennen** wählen oder eine bzw. mehrere
   Dateien auswählen und **Löschen** wählen. **Texterkennung** kann für eine
   oder mehrere ausgewählte Dateien gestartet werden; die Ergebnisliste zeigt
   Erfolge, bereits vorhandene Textebenen und dateibezogene Fehler. Beim
   Umbenennen bleibt die
   Dateierweiterung erhalten; andere Dateien und vorhandene `Originale`-Ordner
   werden nicht verändert. Schnellvorlagen lassen sich in der scrollbaren
   Liste auswählen und direkt im Dialog verwalten. Text lässt sich in der
   Umbenennen-Vorschau markieren und wird als Snake Case übernommen;
   Vorlagenpräfixe bleiben erhalten. **Keine** entfernt den zuletzt
   angewendeten Vorlagenpräfix.
3. Zum Zusammenführen die gewünschten Dateien mit Strg oder Umschalt mehrfach auswählen. Sie
   werden in der Reihenfolge der Liste zusammengefügt. Eingabe-PDFs werden
   seitenweise übernommen, Bilder als PDF-Seiten ergänzt.
4. Einen neuen Namen ohne Erweiterung eingeben und **Dateien zusammenführen** wählen. Die
   gemeinsamen Schnellvorlagen und **F1–F8** stehen auch hier zur Verfügung.
   Die neue PDF wird im Quellordner erstellt und die Dateiliste neu geladen.
   Vorhandene Dateien werden nicht überschrieben.
5. **Ursprüngliche Dateien löschen** ist standardmäßig abgewählt und kann
   ausdrücklich aktiviert werden. Erst nach erfolgreicher
   PDF-Erstellung werden unveränderte Quelldateien gelöscht; nicht gelöschte
   Dateien werden gemeldet. Das Löschen ist nicht rückgängig zu machen.

Früher begonnene Dokumentengruppen werden beim Öffnen ihres Ordners im neuen
Reiter zur Fortsetzung angeboten.

Beide Arbeitsabläufe speichern ihren Fortschritt lokal. Beim Programmstart
werden die Ordnerfelder wie oben beschrieben vorbelegt. Die Bildverarbeitung
zeigt das erste unterstützte Bild des gespeicherten Quellordners automatisch
in der Vorschau; **Dateien bearbeiten** lädt seinen gespeicherten Ordner.
Beim erneuten Öffnen
eines Ordners mit Fortschritt kann der Vorgang fortgesetzt, neu gestartet oder
zurückgesetzt werden. Geänderte Dateien werden anhand von Dateigröße und
Änderungszeit erkannt; bei der Bildverarbeitung wird eine Ausgabe nur dann als
erledigt gewertet, wenn der Erfolg gespeichert ist und die PDF-Ausgabe noch
den gespeicherten Dateidaten entspricht.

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

Der Tab **Dateien bearbeiten** unterstützt JPG, JPEG, PNG, BMP, TIF, TIFF und PDF direkt
im ausgewählten Ordner. Für die Vorschau werden Bilder verkleinert geladen;
PDFs werden auf die erste Seite begrenzt. Die Originaldateien werden dadurch
nicht verändert.

Für **Texterkennung** muss Tesseract lokal installiert sein, einschließlich
der deutschen (`deu`) und englischen (`eng`) Sprachdaten. Die Texterkennung
läuft vollständig auf dem Computer. PDFs ohne extrahierbaren Text erhalten
eine unsichtbare Textebene; das sichtbare Seitenbild wird nicht ersetzt.
Unter Windows kann Tesseract über
[die offizielle Download-Seite](https://github.com/tesseract-ocr/tesseract/releases/latest)
installiert werden. Im Installer müssen `deu` und `eng` ausgewählt sein.
Alternativ lässt sich Tesseract mit `winget install --id tesseract-ocr.tesseract`
installieren; anschließend müssen beide Sprachdaten vorhanden sein.

Vorhandene PDFs und doppelte Ausgabenamen werden vor dem Start als
Namenskonflikt gemeldet. Auch später auftretende Konflikte werden nicht
überschrieben. Fehlerhafte Bilder werden gemeldet; die übrigen werden weiter
verarbeitet. Die Quelldateien bleiben unverändert; eine separate
Datensicherung wird empfohlen.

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
