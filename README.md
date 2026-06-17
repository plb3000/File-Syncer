# VidSync

VidSync ist ein lokales Windows-Tool für ein vollständiges Backup von einer Quelle auf ein Backup-Ziel. Quelle und Ziel können beliebige Festplatten oder Ordner sein. Das Tool vergleicht Dateien pfadunabhängig, zeigt Backup-Lücken in einem lokalen Web-Dashboard und kopiert fehlende Dateien standardmäßig nur von Quelle nach Backup-Ziel.

## Setup

```powershell
cd C:\Projekte\Claude\vidsync
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Danach `config.yaml` bearbeiten:

```yaml
drives:
  intern:
    root: "X:/MEDIA Paul"      # Quelle
  portabel:
    root: "D:/"                # Backup-Ziel
file_extensions: []            # leer = alle Dateien; optional z.B. [".mp4", ".jpg"]
exclude_dirs: ["model"]
```

Die Pfade dürfen unterschiedlich sein. VidSync verwendet relative Pfade, Dateiname, Größe, Zeitstempel und optional SHA-256, statt absolute Pfade direkt zu vergleichen. Der Ordner `model` wird in der Vorlage ignoriert. Im Dashboard können Quelle, Backup-Ziel, ignorierte Ordner und Dateitypen angepasst werden.

## Start

```powershell
python run.py
```

Das Dashboard wird unter `http://127.0.0.1:8765` geoeffnet.

## Workflow

1. Quelle und Backup-Ziel in `config.yaml` oder im Dashboard eintragen.
2. Dashboard starten.
3. `Schnell-Scan` ausfuehren.
4. Optional `Lücken verifizieren` ausführen, um nur fehlende Quelldateien per SHA-256 zu hashen.
5. `Plan` erzeugt nur einen Dry-Run für fehlende Dateien auf dem externen Backup.
6. Erst `Ausführen` kopiert die ausgewählten Dateien.

VidSync löscht im ersten Wurf nie automatisch Dateien. `allow_delete: false` ist die Vorgabe und es gibt keinen Lösch-Endpunkt. Dateien, die nur extern existieren, werden als Info gezeigt, aber nicht in den Standard-Backup-Plan aufgenommen.

## v0.3 Stabilitätsfunktionen

- Scan- und Apply-Tasks können über das Dashboard abgebrochen werden.
- Apply und Lücken-Verifikation zeigen Fortschritt mit geschätzter Restzeit.
- Hash-Verifikation läuft gezielt nur für Backup-Lücken, nicht für den gesamten Bestand.
- Der letzte fehlerfreie Backup-Lauf wird lokal gespeichert und im Dashboard angezeigt.
- Fehler pro Datei werden im Task-Log und im Task-Ergebnis sichtbar.

## v0.4 Media Backup Safety

- Dateien, die nur auf dem Backup-Ziel liegen, werden als `Archiv auf Backup` behandelt.
- Das Dashboard zeigt freien Speicher auf dem Backup-Ziel.
- Kopierpläne warnen bei zu wenig Speicher, sehr großen Datenmengen oder sehr vielen Dateien.
- Standard-Ignorierliste ist auf Foto-/Video-Platten ausgelegt und überspringt System-/Cache-Ordner.
- Duplikatgruppen werden nach Hash angezeigt, sobald Hashes vorhanden sind. Es wird niemals automatisch gelöscht.

## API

- `GET /status`
- `GET /settings`
- `POST /settings`
- `GET /system/drives`
- `GET /browse`
- `POST /scan` mit `{ "drive": "intern" | "portabel" | "both", "with_hash": false }`
- `GET /scan/{task_id}`
- `POST /tasks/{task_id}/cancel`
- `GET /report`
- `GET /report/summary`
- `POST /verify-gaps`
- `GET /export/report.csv`
- `GET /export/report.json`
- `POST /plan`
- `POST /apply` mit `confirm: true`
- `GET /apply/{task_id}`

## Tests

```powershell
python -m unittest discover -s tests
```

Die Tests arbeiten nur mit temporaeren Ordnern und brauchen keine echten SSDs.
