# Thinclient-Abnahme vom 12. Dezember 2026

## Vom veröffentlichten USB-Writer bis ins Installationsmenü

Der von `srv1` gelieferte Linux-Launcher
`pve-thin-client-usb-installer-host-latest.sh` lief in einem isolierten
Debian-Gast. Das Ziel war ein einzelner virtueller USB-Massenspeicher mit
8 GiB. Der Writer erkannte ihn als Wechselmedium. Der Aufruf verwendete
`--require-checksums`. Der Download, die Prüfung der drei Live-Dateien,
beide GRUB-Installationen und der Lesevergleich vom Stick gelangen.

Für eine unabhängige Gegenprobe wurde die FAT-Partition erneut
schreibgeschützt eingehängt. In `/pve-thin-client/live` bestanden Kernel,
Initramfs und SquashFS erneut `sha256sum --strict -c SHA256SUMS`. Die
Prüfsumme der Manifestdatei auf dem Stick und im Downloadverzeichnis war
`3ae784222c3eddfc1c534c2732cd8ab18242c02944130947d61013e29f2068f2`.

Zwei getrennte KVM-Starts verwendeten das geschriebene Medium als
USB-Gerät und jeweils eine eigene Schreibschicht. SeaBIOS und x86-64-OVMF
erreichten beide das interaktive Menü mit den Optionen für Netzwerk,
Shell und Ausschalten. Die Beobachtung gilt für den generischen Host-Launcher
und den virtuellen Stick. Der Zustand eines konkreten physischen Sticks
lässt sich damit nicht feststellen.

Im Installer-Modus starteten außerdem die Endgerätekonfiguration und die
Bestätigung des OTA-Startslots. Beide Dienste meldeten unter SeaBIOS einen
Fehler. Die Runtime-Vorbereitung, Slotbestätigung und automatische Update-Suche
überspringen jetzt ausdrücklich den Kernelmodus `pve_thin_client.mode=installer`.
Systemds Bedingungsauswertung wurde für Installer, Runtime und Starts ohne
diesen Parameter geprüft.

## Mikrofon und Webcam zwischen Thinclient und VM100

Auf dem physischen Thinclient waren die Aukey-PC-LM1E-Kamera und das SC420-USB-
Mikrofon angeschlossen. Bei einer Aufnahme über die VM-Quelle
`beagle_tc_microphone` war eine TCP-Verbindung zum lokalen Audioport 43200
des Thinclients aufgebaut. Der Recorder auf dem Thinclient nutzte dabei den
Aukey-Eingang. VM100 lieferte 327 360 Mono-Samples mit 48 kHz und 16 Bit.
Von 341 Intervallen zu je 20 ms enthielten 338 ein Signal. Die Messung
zählte Samples im Arbeitsspeicher. Audiodaten wurden nicht gespeichert.

Der V4L2-Empfänger `Beagle Camera` auf VM100 lieferte 30 Frames. Die
30 Bildprüfsummen waren unterschiedlich. Die Prüfung speicherte keine
Bilder. Diese Messungen fanden während der laufenden Desktopsitzung statt.

## Laufenden Stream im Dashboard prüfen

Am physischen Thinclient identifizierte der Heartbeat den Prozess
`beagle-stream` im Modus `stream`. Er meldete den UTC-Prozessstart
11:16:15 und eine ICMP-Rundlaufzeit zum tatsächlichen Stream-Ziel.
In Chrome zeigte **Sitzungen → VM 100** den nativen Client, 12:16 Uhr
Ortszeit und bei wiederholtem Aufruf 31 bis 33 ms Ping. Eine ausstehende
Bildratenmessung bleibt leer. Die gewählte Bildrate steht im Streamprofil.

Unter **Audit** lieferte der Filter `stream.session.start` acht Ereignisse
für die letzten 24 Stunden. Im selben Browserlauf lieferten sowohl der
ungefilterte Bericht als auch der anschließend angeforderte Filter HTTP 200.
Chrome meldete bei diesem Lauf keinen JavaScript-Fehler.

## Erforderlicher WireGuard-Peer

Zwei isolierte Linux-Netzwerk-Namespaces verwendeten reale WireGuard-Interfaces.
Der Test startete mit einem zusätzlichen Peer und ohne den konfigurierten
Stream-Peer. Der Launcher stellte den erwarteten Peer mit Preshared Key
wieder her. Anschließend erreichten verschlüsselte Pakete das Gegenüber.
Nach expliziter Entfernung schlug der Ping fehl. Der nächste Start stellte
die Verbindung wieder her. Der zusätzliche Peer blieb erhalten. Dieselbe
Prüfung gelang auch mit einer älteren Statusdatei. Ein ungültiger
Pflicht-Peer wurde vor dem Clientstart abgewiesen.

Der Test ist mit `sudo scripts/test-thin-client-wireguard-peer.sh`
wiederholbar.

### Reguläres Sitzungsende im nativen Client

Der veröffentlichte Client aus `e64c5eb` öffnete den WireGuard-Peer, blieb
beim synchronen Start über den internen Broker aber vor dem ersten Bild
stehen. Qt meldete einen zweiten Seitenwechsel während der Aktivierung der
ersten Ansicht. Client-Commit `a07cffe` startet die CLI-Anforderung nach
Abschluss dieses Ansichtswechsels.

Der Test startete den gebauten AppImage-Kandidaten per `stream Desktop` auf
einem isolierten Client ohne vorkonfigurierten Stream-Peer. Er bestätigte
die authentifizierte Broker-Zuteilung, Aktivierung des dynamischen Peers,
dekodiertes H.264-Video und mehr als 50.000 empfangene Tunnelbytes. Danach
schloss der Fenstermanager das SDL-Streamingfenster. Der Client beendete
sich erfolgreich und der Peer verschwand aus dem WireGuard-Kernelzustand.
Der verwendete Broker war eine lokale Testinstanz. [Abnahmelauf mit beiden
nativen Programmen](https://github.com/meinzeug/beagle-os/actions/runs/48998126812)

## NetBridge im Desktop von VM100

Der StatusNotifierWatcher der laufenden Desktopsitzung auf Display `:0`
führte das NetBridge-Symbol. Die über D-Bus abgefragte Prozess-ID des
registrierten Eintrags gehörte zur laufenden Anwendung des
Desktopbenutzers. CUPS und der NetBridge-Client waren aktiv.

Die über NetBridge angelegte HP-DeskJet-2700-Warteschlange war aktiviert.
Bei der erneuten IPP-Abfrage direkt vom Thinclient kam innerhalb von
42 Sekunden keine Antwort. Dieselbe Abfrage von VM100 über die
Warteschlange erhielt null Antwortbytes. Die HTTP-Gerätestatusseite des
Druckers meldete `inPowerSave`. Ein physischer Druck bleibt offen.
