"""In-app introduction to the main workflows."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout


TUTORIAL = """Willkommen bei PaperB&W

PaperB&W wandelt Dokumentfotos in Schwarz-Weiß- oder Graustufen-PDFs um und
hilft beim Bearbeiten und Zusammenführen von Dateien.

BILDVERARBEITUNG

1. Wähle den Quellordner mit deinen Bildern. Die Liste zeigt unterstützte
   Bilder alphabetisch; das aktuelle Bild erscheint in der Vorschau.
2. Wähle die Bilder aus, die umgewandelt werden sollen. Mit Strg oder
   Umschalt kannst du mehrere Bilder markieren. „Alle auswählen“ markiert
   alle Bilder; ein weiterer Klick hebt die Auswahl wieder auf.
3. Passe Helligkeit und Graustufen an. „Begradigen“ versucht, schiefe Bilder
   gerade auszurichten. Das Ergebnis wird in der Vorschau angezeigt.
4. Optional aktiviert „Texterkennung (Deutsch und Englisch)“ die lokale OCR
   für alle erzeugten PDFs. Die scrollbar dargestellte Abschlussmeldung
   listet erkannte Dateien und Fehler einzeln auf. Wähle einen anderen
   Zielordner und starte die Umwandlung. Währenddessen ist der Tabwechsel
   gesperrt; danach wird der Fortschrittsbalken zurückgesetzt. Die Quellbilder
   bleiben unverändert.

DATEIEN BEARBEITEN

Wähle einen Quellordner. Die Liste enthält unterstützte Bilder und PDFs
in alphabetischer Reihenfolge. Der zuletzt verwendete Ordner wird beim Start
automatisch geladen. „Aktualisieren“ liest den Ordner erneut ein.
Die Vorschau zeigt bei PDFs die erste Seite.

• Umbenennen: Wähle genau eine Datei und klicke auf „Umbenennen“. Gib den
  neuen Namen ohne Dateiendung ein. Im Dialog kannst du Schnellvorlagen
  aus der Liste auswählen und über „Vorlagen verwalten“ ändern. Markiere
  erkannten Text in der Vorschau, um ihn automatisch als Dateinamen in
  Snake Case zu übernehmen; ein ausgewählter Vorlagenpräfix bleibt erhalten.
  Ohne Textebene ist die manuelle Eingabe weiterhin möglich. „Keine“ entfernt
  einen zuvor über die Liste hinzugefügten Vorlagenpräfix.
• Texterkennung: Wähle eine oder mehrere Dateien und klicke auf
  „Texterkennung“. PDFs ohne Textebene erhalten lokal eine unsichtbare,
  durchsuchbare Textebene. Die Abschlussmeldung listet Erfolge, bereits
  vorhandene Textebenen und Fehler mit Dateinamen scrollbar auf.
• Löschen: Wähle eine oder mehrere Dateien und klicke auf „Löschen“.
  Bestätige die Rückfrage; das Löschen ist nicht rückgängig zu machen.
• Zusammenführen: Wähle die gewünschten Dateien mit Strg oder Umschalt aus.
  Sie werden in der Reihenfolge der Liste zu einer neuen PDF zusammengefügt.
  Gib im Bereich „Dateien zusammenführen“ einen Namen ohne Endung ein und
  starte den Vorgang. „Ursprüngliche Dateien löschen“ ist vorausgewählt:
  Deaktiviere die Option, wenn du die Quelldateien behalten möchtest.

TIPPS

In den Vorschauen vergrößert oder verkleinert das Mausrad die Ansicht.
Mit gedrücktem Mausrad lässt sich ein vergrößerter Ausschnitt verschieben.
Vorhandene Dateien werden nicht überschrieben; Namenskonflikte und Fehler
werden angezeigt. Behalte wichtige Dateien zusätzlich als Sicherung.

TESSERACT INSTALLIEREN (WINDOWS)

Für lokale Texterkennung muss Tesseract OCR einschließlich der deutschen
(`deu`) und englischen (`eng`) Sprachdaten installiert sein. Lade den
Windows-Installer von der offiziellen Tesseract-Seite herunter und wähle
beim Installieren beide Sprachdaten aus:
[Offizielle Tesseract-Download-Seite](https://github.com/tesseract-ocr/tesseract/releases/latest)

Alternativ kann Tesseract mit winget installiert werden:
winget install --id tesseract-ocr.tesseract
Prüfe anschließend, dass die Sprachdaten `deu` und `eng` mitinstalliert
wurden, und starte PaperB&W neu.
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PaperB&W – Hilfe")
        self.resize(600, 480)
        layout = QVBoxLayout(self)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        self.text.setMarkdown(TUTORIAL)
        layout.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
