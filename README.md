# VidSync

VidSync ist ein lokales Windows-Tool für ein vollständiges Backup einer internen Video-SSD auf eine externe SSD. Es vergleicht Dateien pfadunabhängig, zeigt Backup-Lücken in einem lokalen Web-Dashboard und kopiert fehlende Dateien standardmäßig nur von intern nach extern.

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
    root: "X:/MEDIA Paul"      # interne Quelle
  portabel:
    root: "D:/"                # externes Backup-Ziel
exclude_dirs: ["model"]
```

Die Pfade dürfen unterschiedlich sein. VidSync verwendet relative Pfade, Dateiname, Größe, Zeitstempel und optional SHA-256, statt absolute Pfade direkt zu vergleichen. Der Ordner `model` wird in der Vorlage ignoriert.

## Start

```powershell
python run.py
```

Das Dashboard wird unter `http://127.0.0.1:8765` geoeffnet.

## Workflow

1. Laufwerkspfade in `config.yaml` eintragen.
2. Dashboard starten.
3. `Schnell-Scan` ausfuehren.
4. Optional `Hash-Scan` ausführen.
5. `Plan` erzeugt nur einen Dry-Run für fehlende Dateien auf dem externen Backup.
6. Erst `Ausführen` kopiert die ausgewählten Dateien.

VidSync löscht im ersten Wurf nie automatisch Dateien. `allow_delete: false` ist die Vorgabe und es gibt keinen Lösch-Endpunkt. Dateien, die nur extern existieren, werden als Info gezeigt, aber nicht in den Standard-Backup-Plan aufgenommen.

## API

- `GET /status`
- `GET /settings`
- `POST /settings`
- `GET /system/drives`
- `POST /scan` mit `{ "drive": "intern" | "portabel" | "both", "with_hash": false }`
- `GET /scan/{task_id}`
- `GET /report`
- `GET /report/summary`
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
