# Thinclient mit wiederholten AMDGPU-Bildwechselfehlern

## Erkennen

Bei längerem Streaming kann Xorg für fast jedes Bild die Meldungen
`AMDGPU(0): Page flip failed: Invalid argument` und `AMDGPU(0): present flip failed`
schreiben. Auf einem Live-System belegt das Protokoll den beschreibbaren Teil
des Dateisystems im RAM. Ist er voll, scheitern auch Statusmeldungen.

Auf dem Thinclient als Administrator prüfen

```sh
df -h /
du -h /var/log/Xorg.0.log
tail -c 2048 /var/log/Xorg.0.log
systemctl is-active beagle-runtime-heartbeat.timer
runuser -u thinclient -- env DISPLAY=:0 XAUTHORITY=/home/thinclient/.Xauthority \
  xrandr --current --props | grep -E ' connected|TearFree:'
```

## Automatische Reparatur

Der Heartbeat prüft vor seinen Schreibzugriffen höchstens die letzten 32 KiB
von `/var/log/Xorg.0.log`. Ab acht passenden Fehlerpaaren mit aktuellen
Present-Fehlern innerhalb von 45 Sekunden aktiviert er `TearFree` in der
lokalen X11-Sitzung des Benutzers `thinclient`. Er ändert ausschließlich
aktive Ausgänge mit `TearFree: auto`. Die Einstellungen `on` und `off` bleiben
erhalten. Ohne Sitzung kann der nächste Heartbeat die Reparatur wiederholen.

Ab 16 MiB belegtem Speicher kürzt der Helfer ein betroffenes Protokoll auch
ohne Zugriff auf X11. Er erhält die ersten 128 KiB und die letzten 32 KiB.
Xorg kann an seiner alten Schreibposition fortfahren. Daher zeigt `du`
den relevanten Speicherverbrauch auch dann, wenn `ls -l` eine große Datei meldet.
Für die Statusmeldung werden je Journalabfrage höchstens 60 Einträge angefordert.

## Manuell korrigieren und überprüfen

Den aktiven Anschluss aus der Abfrage oben einsetzen. Bei bekannter Störung
kann der folgende Befehl die Ausgabe im laufenden Betrieb umstellen.

```sh
runuser -u thinclient -- env DISPLAY=:0 XAUTHORITY=/home/thinclient/.Xauthority \
  xrandr --output DisplayPort-0 --set TearFree on
stat -c '%s %y' /var/log/Xorg.0.log
sleep 30
stat -c '%s %y' /var/log/Xorg.0.log
systemctl show -p Result beagle-runtime-heartbeat.service
```

Bei laufendem Stream prüfen, ob neue Fehler hinzukommen. Alte Meldungen
bleiben lesbar. Für bereits betroffene Geräte kann die
[optionale Xorg-Konfiguration](../../thin-client-assistant/examples/90-beagle-amdgpu-tearfree.conf)
unter `/etc/X11/xorg.conf.d/` das Verhalten schon beim Start festlegen.
Sie gilt für AMDGPU-Ausgänge dieses Geräts. [Der Treiber nutzt dafür zwei
Bildpuffer](https://manpages.debian.org/trixie/xserver-xorg-video-amdgpu/amdgpu.4.en.html).

## Live-Systeme und Rücknahme

Bei einem flüchtigen Root-Dateisystem gehen Änderungen unter `/etc` und
`/usr/local` nach dem Neustart verloren. Neue Beagle-Images enthalten die
automatische Reparatur. Für den geprüften älteren Debian-Live-Slot liegt
`zz-beagle-amdgpu-recovery.squashfs` neben `filesystem.squashfs`. Dieses
separate Modul enthält das Xorg-Beispiel, den Heartbeat, dessen Grafikhelfer
und `runtime/device_sync.sh`. Ein vollständiges Slot-Update ersetzt es.

Zum Zurücknehmen des lokalen Moduls dessen Endung im betreffenden Slot vor dem
nächsten Start auf `.disabled` ändern. Das Basisimage bleibt erhalten. In der
laufenden Sitzung lässt sich die ursprüngliche Eigenschaft mit
`--set TearFree auto` wiederherstellen. Mit `off` bleibt der Ausgang auch bei
erneuten Fehlern von der automatischen Umstellung ausgenommen.

## Hardwaretest

Am IGEL M350C mit Radeon Vega (1002:15d8) traten bei 1920 × 1200 und 60 Hz
61 fehlgeschlagene Bildwechsel in zwei Sekunden auf. Nach der Umstellung
lief der Stream ohne weitere Meldungen weiter. Die Rückkehr zu `auto`
reproduzierte den Fehler im kurzen Gegenversuch nicht. Eine separate Kopie
der letzten 184 Fehler mit aktualisierten Zeitangaben löste die Reparatur
am echten DisplayPort-Ausgang aus. Das Zusatzmodul wurde schreibgeschützt
eingehängt und mit den Quelldateien verglichen. Ein Neustarttest steht aus.
