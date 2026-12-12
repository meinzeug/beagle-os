# Tests gegen einen laufenden Beagle-Host

`test_smoke_srv1.py` prüft Health, Authentifizierung, VM-Inventar und Jobs.
Dafür braucht der Test die Adresse des Managers und einen gültigen Bearer-Token.
Fehlt einer der beiden Werte, überspringt pytest die Live-Tests. Der Client
ergänzt `/api/v1` selbst. Bei der üblichen nginx-Konfiguration gehört
`/beagle-api` zur Basis-URL. Die Variable `BEAGLE_E2E_URL` hat Vorrang vor
`BEAGLE_E2E_BASE_URL`.

## Nur lesen

Im Wurzelverzeichnis des Repos unter Bash ausführen. Die verdeckte Eingabe
hält den Token aus der Shell-Historie heraus. In CI kommen Adresse und Token
aus den gleichnamigen Secrets. Der vorhandene nächtliche Lauf liest nur.

```bash
export BEAGLE_E2E_BASE_URL=https://lab.example.org/beagle-api
read -rs -p 'Admin-Token ' BEAGLE_E2E_TOKEN
export BEAGLE_E2E_TOKEN
export BEAGLE_E2E_SKIP_MUTATING=true
python3 -m pytest -q tests/e2e/
```

TLS wird standardmäßig geprüft. `BEAGLE_E2E_INSECURE=1` ist für isolierte
Tests mit einem selbstsignierten Laborzertifikat vorgesehen.

## VM-Lebenszyklus auf einem isolierten Testhost

Dieser Test benötigt freie Kapazität für eine zusätzliche VM mit zwei Kernen,
2 GiB RAM und einer virtuellen Platte von 32 GiB. Einmalig mit Schreibzugriff
ausführen oder beim manuellen Workflow-Start `skip_mutating=false` auswählen.

```bash
BEAGLE_E2E_SKIP_MUTATING=false python3 -m pytest -q tests/e2e/
unset BEAGLE_E2E_TOKEN
```

Der Test legt eine VM mit zufälligem Namen unter `beagle-e2e-smoke-` an.
Beim ersten Start erzeugt der Provider die Domäne und die Platte. Der Test
stoppt die VM, fordert einen benannten Snapshot an und prüft beim abgeschlossenen
Job sowohl Namen als auch VM-ID. Er wartet nicht auf eine Ubuntu-Installation.

Auch bei einem Fehler prüft der Test das Inventar erneut und entfernt seine
eigene VM über die Provisionierungs-API. Bei mehrdeutigem Namen oder einer
abweichenden bekannten VM-ID bricht die Bereinigung ab. Nach einem Prozessabbruch
im Dashboard den vollständigen Namen, die VM-ID und den Zeitpunkt des Auftrags
abgleichen. Ein gemeinsames Namenspräfix allein genügt nicht zum Löschen.
