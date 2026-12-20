# Ideen für den Dokumenten-Workflow

Ziel: Dokumente mit dem iPhone möglichst schnell erfassen, aufbereiten und in
Paperless-ngx wiederfinden. PaperB&W soll dabei die Erfassung vereinfachen;
Paperless-ngx bleibt zunächst das Archiv und übernimmt OCR und Volltextsuche.

## Aktuelle Aufgaben

- [x] Einstellbare Graustufen und bisherigen Schwarz-Weiß-Modus anbieten.
- [x] Verarbeitete Originalfotos im Zielordner kopieren und beim Umbenennen
  der zugehörigen PDFs mit umbenennen.
- [x] Die Oberfläche behutsam um passende Windows-98-Retro-Icons ergänzen.
- [ ] Den zuletzt verwendeten Ordner für jeden Auswahlzweck getrennt merken.
- [ ] Beim automatischen lokalen Neubau ein Update-Fenster statt des
  PowerShell-Terminals anzeigen; eine Fortschrittsanzeige prüfen, sofern
  sie sich mit vertretbarem Aufwand umsetzen lässt.
- [ ] iPhone-Import vereinfachen; Importweg und Umgang mit Duplikaten sind
  noch zu klären.

Die weiteren Punkte sind Vorschläge und noch keine zugesagten Funktionen.

## 1. iPhone-Import

- HEIC/HEIF-Fotos bei Bedarf lokal verarbeiten oder umwandeln.
- Die Bildausrichtung berücksichtigen und Originale unverändert lassen.
- Bereits importierte Fotos erkennen und den erneuten Import erleichtern.
- Den Importweg an den tatsächlichen Ablauf mit dem iPhone anpassen.

## 2. Seitenübersicht und Dokumentbildung

- Neue Fotos in einer Übersicht mit Vorschaubildern anzeigen.
- Mögliche Probleme wie Unschärfe oder abgeschnittene Ränder markieren.
- Mehrere Seiten auswählen, ihre Reihenfolge prüfen und zusammenfassen.
- Den Wechsel zwischen den bisherigen Arbeitsschritten reduzieren.

## 3. Schnellvorlagen und Paperless-Upload

- Schnellvorlagen um Paperless-Tags, Dokumenttyp und optional Absender ergänzen.
- Dokumente mit den gewählten Metadaten direkt an Paperless-ngx senden.
- Den asynchronen Importstatus anzeigen und Fehler verständlich melden.
- Fotos und PDFs standardmäßig behalten, mindestens bis der Import bestätigt
  und ein Backup vorhanden ist.
- Zugangsdaten sicher speichern und eine geschützte Verbindung verwenden.

## 4. OCR und automatische Zuordnung

- Schwarz-Weiß- und einstellbare Graustufenverarbeitung hinsichtlich
  OCR-Qualität, Dateigröße und Lesbarkeit vergleichen.
- Datum und Absender aus erkanntem Text vorschlagen, aber nicht ungeprüft setzen.
- Paperless' Posteingang für zu prüfende Dokumente verwenden und nach der
  Kontrolle entfernen, damit bestätigte Zuordnungen als Beispiele dienen können.
- Automatische Paperless-Zuordnung und Regeln nutzen, statt OCR und Suche
  vorschnell selbst nachzubauen.

## 5. Alternativen und praktische Versuche

- Die Dokumentenscan-Funktion des iPhones am vorhandenen Gestell ausprobieren;
  sie kann mehrere Seiten direkt erfassen.
- Falls ausschließlich lokal am Windows-PC gesucht werden soll: Ordner,
  durchsuchbare PDFs und eine geeignete Suchfunktion als einfachere Alternative
  zu Paperless-ngx prüfen. Automatische Zuordnung und geräteübergreifender
  Zugriff wären dabei gesondert zu lösen.

## Referenzen

- [Paperless-ngx: Funktionen](https://docs.paperless-ngx.com/)
- [Paperless-ngx: API und Dokumenten-Upload](https://raw.githubusercontent.com/paperless-ngx/paperless-ngx/main/docs/api.md)
- [Paperless-ngx: automatische Zuordnung](https://docs.paperless-ngx.com/advanced_usage/)
- [Apple: Dokumente auf dem iPhone scannen](https://support.apple.com/de-lu/108963)
