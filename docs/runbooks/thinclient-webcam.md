# USB-Webcam am Thinclient in der Ubuntu-VM verwenden

In der Kameraauswahl der VM erscheint die Webcam als **Beagle Camera**. Der
Thinclient erfasst die USB-Kamera mit V4L2 und stellt MJPEG auf seinem
Loopback-Interface bereit. Ein eigener SSH-Dienst leitet diesen Stream auf den
der VM zugewiesenen Kameraport. Der Empfänger in der VM schreibt die Bilder
in ein V4L2-Loopback-Gerät. Das USB-Mikrofon verwendet seinen eigenen Audiokanal.

## Tatsächliche Bildübertragung prüfen

Auf dem Thinclient zeigen diese Befehle das physische Aufnahmegerät, den
Sender und die SSH-Verbindung.

```bash
ls -l /dev/v4l/by-id/
systemctl status beagle-camera-stream.service beagle-camera-forward.service
journalctl -u beagle-camera-forward.service -b -n 25
```

Der lokale Kamera-Port ist standardmäßig 8091. Die VM verbindet sich mit
dem in der Zuteilung hinterlegten Kameraport. In VM 100 war das beim Test
53100. Die VM-spezifischen Werte stehen in der Gastkonfiguration.

```bash
cat /etc/beagle/camera-receive.env
systemctl status beagle-camera-receive.service
v4l2-ctl --list-devices
```

Für den Aufnahmetest das unter **Beagle Camera** aufgelistete Gerät verwenden.
Das folgende Beispiel liest 30 Bilder von `/dev/video1` und verwirft sie.

```bash
timeout 15 ffmpeg -hide_banner -nostdin -f v4l2 -i /dev/video1 -frames:v 30 -f null -
```

Der Kameradienst kann mit `systemctl restart beagle-camera-forward.service`
auf dem Thinclient einzeln neu verbunden werden. Der VM-Empfänger verbindet
sich anschließend erneut. In der VM bleibt ein explizit konfiguriertes
`BEAGLE_CAMERA_LOOPBACK_DEV` beim Rekonfigurieren erhalten. Neue VMs mit
`auto` verwenden eine vorhandene Beagle-Kamera oder eine freie Gerätenummer
ab 1.

## Verifikation in VM 100 am 7. Dezember 2026

Der Thinclient erkannte die Aukey PC-LM1E. Auf dem Kameraport fehlte der
SSH-Listener und in der VM fehlte der Empfangsdienst. Nach der Einrichtung
lieferte `/dev/video1` 30 unterschiedliche Bilder mit 640 × 480 Pixeln.
Chrome öffnete die Beagle Camera über `getUserMedia` und las zehn Bilder.
Nach gezieltem Beenden der Kamera-SSH-Verbindung startete systemd sie neu,
der USB-/Mikrofondienst behielt seine Prozess-ID und die VM las erneut
30 unterschiedliche Bilder.

Die VM startet den Empfänger über systemd. Der USB-Dienst des Thinclients zieht
Sender und Kameratunnel beim Start mit hoch. Bei einem Thinclient mit flüchtigem
Live-Dateisystem erfordert die Übernahme dieser Dienstdefinitionen für spätere
Kaltstarts ein aus diesem Stand gebautes und installiertes Live-Image.
