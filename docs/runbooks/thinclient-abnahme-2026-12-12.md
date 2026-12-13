# Thinclient-Abnahme vom 12. Dezember 2026

## VM-spezifische Medien und Kaltstarts auf Hetzner

Ein temporärer Debian-Helfer bei Hetzner
stellte über `dummy_hcd` und `g_mass_storage` jeweils einen neuen
8-GiB-Datenträger bereit. Linux erkannte ihn als beschreibbares
USB-Wechselmedium. Die VM-spezifischen Skripte wurden mit dem
`InstallerScriptService` aus dem Dashboard für eine isolierte VM 296
und eigene, kurzlebige Testdaten erzeugt. Die Linux-Writer liefen mit
`--device`, `--yes` und `--require-checksums`. Eine Freigabe beliebiger
Festplatten war dabei nie erforderlich.

Nach dem Aushängen und Leeren der Caches wurde das Gadget getrennt,
neu angeschlossen und schreibgeschützt eingehängt. Ein zweiter Vergleich
prüfte die Manifestdatei, Kernel, Initramfs, SquashFS, EFI-Loader, GRUB und
Profil. Die Bootversuche liefen mit SeaBIOS oder OVMF unter QEMU auf dem
Hetzner-Helfer. QEMU sah das Stick-Abbild als entfernbaren USB-Speicher.
Jeder Installationsversuch bekam eine eigene leere 14-GiB-Zielplatte.
Die Bestätigung zum Löschen erfolgte ausschließlich für diese Platte.
Nach der Abschlussmeldung wurde QEMU beim Neustart beendet. Anschließend
wurde ausschließlich die beschriebene Platte in einen neuen Gast eingehängt.

| Medium und Ausgangsstand | Ergebnis |
|---|---|
| Linux-Writer, veröffentlichte Dateien von srv1, Manifest `3ae784222c3e…` | Live-USB unter BIOS mit DHCP. UEFI-Installation abgeschlossen. Kaltstart ohne Stick mit UEFI und BIOS. |
| [ISO aus CI-Lauf 49000740749](https://github.com/meinzeug/beagle-os/actions/runs/49000740749), SHA-256 `494b99704174…` | Als DVD unter UEFI und als entfernbarer Hybrid-USB-Stick unter BIOS gestartet. Installer und SHA-256 des nativen Clients geprüft. |
| [ISO aus CI-Lauf 49007905521](https://github.com/meinzeug/beagle-os/actions/runs/49007905521), SHA-256 `b3b0d3d11566…` und PowerShell-Funktionen des VM-Downloads | Installationsstick unter BIOS und UEFI bis zum vollständigen Schreiben. Je ein erfolgreicher Kaltstart unter der jeweils anderen Firmware. UEFI-Live-Stick mit DHCP, Registrierung und X11. |
| Korrigierter ISO-Kandidat mit separatem FAT-Profil | UEFI-DVD mit `.ps1` und BIOS-Hybrid-USB mit `.sh`. Beide Profile wurden als Daten eingelesen. Beide Installationen und Kaltstarts gelangen. Im BIOS-Fall war während der Installation keine Netzwerkkarte vorhanden. |
| Linux-Writer mit korrigiertem Testpaket, Manifest `fcecbd58a9b4…` | Live-USB unter UEFI mit X11, Openbox und Gerätesynchronisierung. BIOS-Installation mit abschließendem Lesevergleich. UEFI-Kaltstart von `/dev/vda2` mit X11, Openbox und verfügbarem Client. |
| Linux-Writer nach Bereinigung des Live-Dateisystems, Manifest `6f8c27dfa428…` | BIOS-Live-Start und UEFI-Installation mit Lesevergleich. BIOS-Kaltstart von der Platte ohne Stick. In beiden Fällen stimmten Kernelname, `hostname` und Profil überein. Debian `start-stop-daemon` 1.22.22, DHCP, SSH, X11, Openbox und Streaming-Client geprüft. |
| PowerShell, korrigiertes Test-ISO `567f0acaf716…` | FAT-Inhalte beider Medien erneut gelesen. UEFI-Live-Start bis zur Gerätesynchronisierung und zum Desktop. BIOS-Installation mit UEFI-Kaltstart. Weitere UEFI-Installation mit BIOS-Kaltstart ohne Stick im isolierten Netzwerk des neuen Testprogramms. |

Beim Live-Start war `/run/live/medium` die FAT-Partition `/dev/sda1`,
beim Kaltstart die ext4-Partition `/dev/vda2`. Das Testnetz lieferte
`10.0.2.15/24`. Der isolierte Testserver verwendete die Beagle-Dienste für
Registrierung und Tokenbindung. Auf die erfolgreiche Registrierung mit
HTTP 201 folgte die an das Gerät gebundene Synchronisierung mit HTTP 200.
Das Gerät meldete `phase=prepare-runtime.ready` und `binary_available=1`.
Der NetBridge-Katalog blieb ohne Tunnel geschlossen. Sobald die
WireGuard-Testadresse vorhanden war, öffnete derselbe Prozess den Katalog
nur auf dieser Adresse. Eine Produktionssitzung auf VM100 wurde dadurch
nicht übernommen.

Die Konsole des BIOS-Live-Gasts zeigt zuerst die
[automatische Netzwerkkonfiguration](evidence/thinclient/2026-12-12/network.png)
und danach den [lokalen X11-Desktop](evidence/thinclient/2026-12-12/desktop.png).
Die Aufnahmen zeigen das Testgerät vor dem Verbindungsaufbau zur Desktop-VM.

### Unverändertes Thinclient-ISO und separate VM-Profile

Der [Build von `536a8bf`](https://github.com/meinzeug/beagle-os/actions/runs/49022816449)
lieferte das ISO `beagle-os-installer-amd64.iso` mit SHA-256
`9a4620c0fdf0f6185767cda66223c194785cc1353a14f8a710fcee19e7db8ec1`.
Die Datei `live/SHA256SUMS` hatte SHA-256
`a8f284952b655089c06865cab8bef5f75ad1d7affbe3d1b7c5a40920ebb9ccff`.
Auf dem Hetzner-Helfer stimmten Archiv, ISO, Live-Dateien und Bootdateien
mit den jeweiligen Prüfsummen überein.

| Startmedium | VM-Profil auf separatem FAT32-Stick | Installation | Kaltstart ohne Wechselmedien |
|---|---|---|---|
| UEFI-DVD | `.ps1` | Offline aus den mitgelieferten Dateien, Abschluss um 21:08 UTC | UEFI, `/dev/vda2` mit ext4 |
| BIOS-Hybrid-USB | `.sh` | Offline ohne Netzwerkkarte, Abschluss um 21:09 UTC | BIOS, `/dev/vda2` mit ext4 |

Beide neuen Gäste hatten beim Kaltstart eine Netzwerkkarte. Das QEMU-Inventar
enthielt jeweils nur die Zielplatte und bei UEFI die Firmware. Beide Gäste
erhielten per DHCP eine Adresse. Der Testmanager bestätigte zwei Registrierungen
mit HTTP 201 sowie zwei gerätegebundene Synchronisierungen mit HTTP 200.
SSH, NetBridge, Xorg, Openbox und die Clientdatei waren verfügbar.
Die Laufzeit meldete `prepare-runtime.ready` und `binary_available=1`.
Der SHA-256-Marker des Clients lautete in beiden Fällen
`a91294f11512782b515a8b0a2127b46b42c80dfe84fcde3479b3d0fbfe0142c6`.

Die beiden Linux-Downloads für VM 296 liefen mit denselben Live-Dateien
auf zwei neuen virtuellen USB-Geräten. Beide Sticks bestanden den
Lesevergleich nach dem erneuten Anschließen. Um 21:29 UTC startete der
Live-Stick allein unter BIOS von `/dev/sda1`. Der Installationsstick
schrieb unter UEFI 1.136.406.528 Byte auf die leere virtuelle Platte.
Nach einem Abbruch des Steuerprogramms wurde die Bestätigung erst nach
erneuter Prüfung von Medium, Zielplatte und Dialog gesendet. Die
Installation endete um 21:25 UTC. Um 21:34 UTC bestand die Zielplatte
den Kaltstart ohne Stick unter BIOS. Beide Laufzeiten erreichten DHCP,
X11 und Openbox mit ausführbarem Streaming-Client und meldeten sich
beim Testmanager an.

Beim Start ohne Netzwerkkarte meldete der ursprüngliche Installer nach
über einer Minute einen Fehler von `systemd-networkd-wait-online`.
Seit `2343d02` überspringt nur der Installationsmodus diesen Wartevorgang.
`systemd-networkd` bleibt für die Netzwerkauswahl verfügbar. Der ISO-Test
startet USB ohne Netzwerkkarte und DVD mit Netzwerkkarte und prüft beide Dienste.

### Windows PowerShell und DiskPart

Der [erste Windows-Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49026260832)
scheiterte nach dem ISO-Download vor dem Formatieren, weil der Befehl
`Get-FileHash` fehlte. Das Skript berechnet SHA-256 jetzt über einen
.NET-Dateistream. Der
[zweite Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49026736641)
erzeugte die VM-spezifischen Skripte über `InstallerScriptService` mit
Wegwerfprofilen. Er startete beide Downloads mit `powershell.exe` unter
Windows und prüfte den Inhalt nach dem erneuten schreibgeschützten Einhängen.

Der Test erzeugt für jede Variante eine eigene leere 8-GiB-VHD. Nur die
Busbezeichnung dieses Datenträgers wird gegenüber dem Skript als USB
ausgegeben. Der Test bietet keine Auswahl eines vorhandenen Datenträgers
an. DiskPart, ISO-Einbindung, FAT32-Formatierung, Laufwerksbuchstaben,
BIOS-Schreibzugriff und EFI-Kopie liefen unter Windows. Ein zweiter Leser
verglich den Bootbereich und per Python die SHA-256-Werte von Kernel,
Initramfs, SquashFS, Manifest und EFI-Datei mit dem ISO.

Zur Wiederholung den Workflow `build-iso` manuell mit
`build_target=thin-client` und `verify_windows_usb=true` starten. Ein
erfolgreicher Lauf meldet `BEAGLE_WINDOWS_USB_REREAD_PASS` für
`installer` und `live`. Der reguläre Prüflauf entfernt die VHDs beim
Aufräumen. Nur für den Bootversuch bei Hetzner hat der separate Testzweig
die beiden VHDs vor dem Entfernen verschlüsselt übertragen.

### Start der unter Windows beschriebenen Medien bei Hetzner

Nach der Entschlüsselung stimmten die SHA-256-Werte mit den auf dem
Windows-Runner ermittelten Werten überein. Das Archiv und der private
Einmalschlüssel wurden anschließend gelöscht.

| Datenträger | SHA-256 der VHD |
|---|---|
| Installation | `c667e954057f484417a2ed846789c1778d65fc6aacfeb65b9b8649df5c86ac7a` |
| Live | `31c0c953bfbb80b0519e8292fc8fa47acdd51775a885dab5309a55671e8f3f07` |

Nach der Umwandlung von VHD in Rohdaten prüfte ein weiterer FAT-Leser
beide Profile, die EFI-Datei und die Live-Dateien gegen das ISO. Beide
Abbilder hatten genau 8 GiB. Das Testprogramm startete sie direkt als
entfernbare USB-Geräte. Jeder Installationslauf erhielt eine neue leere
Zielplatte. Änderungen am USB-Gerät blieben im temporären QEMU-Abbild.

| Versuch | Ergebnis des Gasttests über SSH |
|---|---|
| Installation mit BIOS und Ethernet | UEFI-Kaltstart von der Platte, 21:44 UTC |
| Installation mit UEFI ohne Netzwerkkarte | BIOS-Kaltstart von der Platte mit Ethernet, 22:00 UTC |
| Live-Stick unter UEFI ohne Zielplatte | Live-Dateisystem auf FAT32, 22:00 UTC |
| Live-Stick unter BIOS ohne Zielplatte | Live-Dateisystem auf FAT32, 22:09 UTC |

Alle vier Prüfungen bestätigten DHCP, die laufende Thinclient-Sitzung,
Xorg, Openbox und den ausführbaren Beagle-Client. Die Windows-Testprofile
enthielten einen absichtlich unerreichbaren Manager. Ein temporärer
DNS-Dienst beantwortete ausschließlich Anfragen für `manager.invalid`
im isolierten Testnetz des Live-Gasts. Es gab dort keine erfolgreiche
Geräteregistrierung. Diese wurde separat mit dem Testmanager geprüft.

Beim ersten Start ohne DNS-Antwort blieb das Menü trotz verfügbarer
Ethernet-Verbindung über 15 Minuten aktiv. Seit `959a600` prüft es nur
die Verbindung mit Adresse und Standardroute. Die Laufzeit prüft die
Namensauflösung vor der Registrierung. Die Laufzeit des Resolverprozesses
zählt zum gemeinsamen Zeitlimit aller Namen.

**Grenzen der Abnahme.** Die Windows-Prüfung lief mit Administratorrechten.
UAC-Bestätigung, physische USB-Controller, der ursprünglich verwendete
Stick und Secure Boot bleiben gesonderte Hardwaretests.

## Wiederholung mit einem simulierten Stick

Nur in einem entbehrlichen Linux-Gast mit passendem Kernel,
`dummy_hcd`, `g_mass_storage`, GRUB für BIOS und EFI, FAT-Werkzeugen und
freien 8 GiB je Lauf arbeiten. Das Testprogramm erzeugt das Ziel selbst.
Es prüft Pfad im USB-Simulator, Backing-Datei, Seriennummer, Größe,
Schreibschutz, Mounts und die Systemplatte. Ein vorhandenes Gadget oder
ein echter USB-Device-Controller führt zum Abbruch. Das Manifest muss zum
verwendeten Live-Paket gehören. Einmalprofile getrennt für beide Starts
ausstellen.

```bash
manifest=$(sha256sum dist/pve-thin-client-installer/live/SHA256SUMS | cut -d' ' -f1)
sudo scripts/test-thin-client-usb-writer.sh live ./pve-thin-client-live-usb-vm-296.sh "$manifest"
sudo scripts/test-thin-client-usb-writer.sh installer ./pve-thin-client-usb-installer-vm-296.sh "$manifest"
```

Jeder Erfolg liefert `BEAGLE_USB_REREAD_PASS` mit dem Pfad zur neuen
`stick.raw`. Die Verzeichnisse enthalten private Profildaten und sind nach
dem Bootversuch zu entfernen. Für die ISO prüft
`python3 scripts/test-thin-client-iso-boot.py BEAGLE.iso` je zwei
Firmwarevarianten als DVD, Hybrid-USB und mit den Windows-Bootdateien.
Der letzte Test prüft den Bootloader, die vollständigen Installationen
stehen gesondert in der Tabelle.

Der zweite Test läuft als normaler Benutzer. Er braucht QEMU, OVMF, SSH
und `sshpass`. Die Datei `$HOME/test-password` enthält ausschließlich das
lokale Passwort des Kontos `thinclient` im Wegwerfprofil und hat Modus 0600.
Für `stick` den absoluten Pfad aus `BEAGLE_USB_REREAD_PASS` einsetzen.
Das folgende Beispiel prüft den Installationsstick unter UEFI und startet
danach die neue Platte unter BIOS. Für den Live-Stick `installer` durch
`live` ersetzen und `--disk-firmware bios` weglassen. Um die Installation
ohne Netzwerk zu prüfen, beim Installationslauf `--offline-install`
ergänzen. Der Test wählt nur dann die erste Option, wenn sie als
`offline` angezeigt wird. Beim Kaltstart erhält die Zielplatte wieder
einen virtuellen Ethernet-Adapter.

```bash
umask 077
work=$(mktemp -d /var/tmp/beagle-usb-input.XXXXXXXX)
sudo cp --sparse=always -- "$stick" "$work/stick.raw"
sudo chown "$(id -u):$(id -g)" "$work/stick.raw"
sudo systemd-run --collect --wait --pipe --uid="$(id -u)" --gid="$(id -g)" \
  -p PrivateNetwork=yes -p NoNewPrivileges=yes --working-directory="$PWD" \
  /usr/bin/python3 -u scripts/test-thin-client-usb-boot.py installer "$work/stick.raw" \
  --firmware uefi --disk-firmware bios --verify-health --password-file "$HOME/test-password"
```

QEMU erhält eine temporäre Kopie beim Schreiben und eine eigene, leere
14-GiB-Testplatte. Beide landen in einem privaten Unterverzeichnis von
`/var/tmp`. Für einen anderen Datenträger kann man dem Testprozess ein
beschreibbares `TMPDIR` mitgeben. Auf dem 4-GiB-Testhost füllten zwei
parallele Installationen das 1,9 GiB große RAM-Dateisystem unter `/tmp`.
QEMU hielt beide Gäste mit dem Fehler `nospace` an.

Ohne zusätzliche Optionen verwendet der Test einen xHCI-Controller
und eine neue VirtIO-Platte. Mit `--usb-controller ehci` arbeitet der
Stick an USB 2.0. Der Installer unterstützt zusätzlich `--disk-bus sata`
oder `--disk-bus nvme`. Für jeden Lauf erzeugt das Testprogramm die
Zieldatei selbst. Die Auswahl eines vorhandenen Ziellaufwerks ist
ausgeschlossen. Vor der Bestätigung muss die Konsole genau einmal das
zum Modell passende Ziel nennen.

| Option | Zulässiges Ziel im Gast | Laufzeit nach Kaltstart |
|---|---|---|
| `--disk-bus virtio` | `/dev/vda` | `/dev/vda2` (ext4) |
| `--disk-bus sata` | `/dev/sda` | `/dev/sda2` (ext4) |
| `--disk-bus nvme` | `/dev/nvme0n1` | `/dev/nvme0n1p2` (ext4) |

Im zweiten QEMU-Prozess fehlt der USB-Speicher. Der separate Netzwerk-Namespace
enthält nur Loopback. QEMU stellt DHCP und eine Standardroute bereit.
`BEAGLE_USB_DESKTOP_OK` setzt den richtigen Bootmodus, das erwartete
Dateisystem, eine DHCP-Adresse mit Standardroute, die aktive Laufzeit,
den NetBridge-Agenten, X11, Openbox und einen ausführbaren nativen Client
voraus. Mit `--verify-health` liest der Test zusätzlich über `sudo -n` im
Gast den Autologin sowie den lokalen Gesundheits- und Updatezustand aus.
Auf beiden Medien muss die laufende Version der Build-Version entsprechen.
Ein ausstehender Neustart oder eine unbestätigte Aktualisierung schlägt
fehl. Bei deaktivierten Updates muss der Updater die entsprechende
Profileinstellung bestätigen. Nach einer Installation müssen auch
Manifest und Slot A stimmen. Ein fehlendes Stream-Ziel ist im privaten Netz zu
erwarten. Die Prüfung schlägt fehl, wenn der Updater deshalb eine Reparatur
oder Rückkehr zur vorherigen Version empfiehlt. Bei älteren Images ohne
getrennte Zustandsmeldungen kann man die Option weglassen.
Die Registrierung wird getrennt mit dem isolierten Testmanager geprüft.
Nach dem Test beide privaten Stick-Kopien und die Zugangsdaten entfernen.

Für das generische ISO die unveränderte VM-spezifische Installerdatei
aus dem Dashboard auf einen zweiten FAT-Stick kopieren. Nach dem Start
`Load VM profile from USB` wählen. VM-Nummer kontrollieren, nur den
Profilstick entfernen und vor der Installation die Zielplatte prüfen.
Die Offline-Auswahl ist für lokal vorhandene Installationsdateien und
ein gültiges Profil vorgesehen. Für die Anmeldung braucht das installierte
Gerät später eine Verbindung zum Manager.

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

In einer weiteren Chrome-Sitzung beantwortete der Test ausschließlich
Berichtsanfragen dieses Browsers vorübergehend mit HTTP 504. Das Dashboard
zeigte den Fehler und die Schaltfläche zum Wiederholen. Beim Klick lieferte
`srv1` HTTP 200 und acht gefilterte Ereignisse. Chrome erfasste keinen
unbehandelten JavaScript-Fehler.

## Bild und Dienste am physischen Thinclient über mehrere Stunden

Zwischen 13:28:57 und 16:49:00 UTC zeigte VM100 zu acht Zeitpunkten je
zwölf definierte Farbwechsel in einem kleinen X11-Fenster. Der physische
Thinclient las einen einzelnen Bildpunkt aus seinem dekodierten Desktop.
Bei allen acht Stichproben kamen sämtliche zwölf Wechsel in der erwarteten
Reihenfolge an. Es wurden weder Desktopbilder noch Bildschirminhalte
außerhalb des Messpunkts aufgezeichnet.

Von 12:19:38 bis 16:49:28 UTC beobachteten 128 Dienstabfragen jeweils
einen nativen Client, WireGuard, NetBridge und USB am Thinclient. Seine
WireGuard-Schnittstelle zählte in diesem Zeitraum 17.305.568.324 zusätzliche
Empfangsbytes. VM100 meldete bei 127 erfolgreichen Abfragen aktive Dienste
für Streaming, NetBridge, USB und CUPS. Eine Gastabfrage um 12:26 UTC blieb
ohne Antwort. Zwischen 16:02:16 und 16:21:30 UTC pausierte die Erfassung.
Die bestehende physische Sitzung lief mit dem zuvor gestarteten Client.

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

Das separat erstellte und veröffentlichte AppImage `beagle-v0.1.0-a07cffe`
hat SHA-256 `a91294f11512782b515a8b0a2127b46b42c80dfe84fcde3479b3d0fbfe0142c6`.
Der Abnahmelauf mit dem heruntergeladenen Release bestand ebenfalls. Er
bestätigte den ersten dekodierten Desktop und das Entfernen des Peers
beim regulären Sitzungsende. [Release](https://github.com/meinzeug/beagle-stream-client/releases/tag/beagle-v0.1.0-a07cffe) · [Test des veröffentlichten AppImage](https://github.com/meinzeug/beagle-os/actions/runs/48999522310)

Der Paketbuild schreibt die geprüfte AppImage-SHA-256 nach
`/opt/beagle-stream-client/appimage.sha256` und liest sie vor der Freigabe
aus dem fertigen SquashFS zurück. Am entpackten USB-Payload lässt sich die
Clientversion so mit dem Release vergleichen:

```sh
unsquashfs -cat live/filesystem.squashfs opt/beagle-stream-client/appimage.sha256
```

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

## Wiederholung nach den Korrekturen für DNS und Offline-Installation

Ein [früherer Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49028225508)
überschritt beim UEFI-Start von USB das Zeitlimit von 540 Sekunden. Die
serielle Konsole allein zeigte keine Ursache. Der Test sichert deshalb
seit `83d1801` bei einem erneuten Fehler zusätzlich den QEMU-Bildschirm.
Ein absichtlich auf sieben Sekunden begrenzter Test lieferte das erwartete
Bild. Vier weitere lokale KVM-Starts von USB mit jeweils frischem
UEFI-Variablenspeicher dauerten 64, 65, 66 und 66 Sekunden. Der einzelne
Zeitablauf ist damit dokumentiert. Seine genaue Ursache ist weiterhin offen.

Der [erneute CI-Lauf 49031345587](https://github.com/meinzeug/beagle-os/actions/runs/49031345587)
bestand alle sechs Bootprüfungen und den Windows-Job. Der Hetzner-Host
lud das unmodifizierte Archiv direkt aus diesem Lauf. Die Prüfung deckte
Archiv, ISO, Kernel, Initramfs, SquashFS und die drei Windows-Bootdateien ab.

| Gegenstand | SHA-256 |
|---|---|
| CI-Archiv mit 5.310.139.115 Byte | `7a91c67783a18c8f0d69eaffc24eb43e0aa2589a6c7a7fdf96f12e7b0987b7a7` |
| Thinclient-ISO | `b88723186c407b2044851120ada73d910fc47fe4e01234063b330532f30b4d9f` |
| Manifest der Live-Dateien | `d16c702263cb8ff21254b3e14cbce5c4cd012ac92142089273f11cac73928bcb` |
| Separates Testpaket für die Skripte | `ecc1561910ce1ab7b3a2b9b9d342b6ad606f06c49957e679ffc463ac0da35e6f` |
| Windows-VHD für Installation | `eda1d8fe51f6244dd07972375f4da0d7a67ac822f6c9c1dc1708e3100683b480` |
| Windows-VHD für Live-Betrieb | `d598e97e0912ada86d0365045fe075ffe1c7fd7490f12907bb367a203434b48f` |

Für das ISO als USB-Medium ohne Netzwerkkarte las der Installer das
`.sh`-Profil von einem eigenen FAT-Stick. Die Installation endete um
22:37 UTC. Der Kaltstart ohne externe Medien bestätigte um 22:46 UTC
UEFI, ext4 auf `/dev/vda2`, DHCP, die Gerätebindung, SSH, NetBridge,
X11 und Openbox mit dem oben protokollierten Client-Hash.
Beim parallelen DVD-Versuch mit `.ps1`-Profil beendete der Linux-Kernel
des 4-GiB-Testhosts den QEMU-Prozess wegen Speichermangels. Zu diesem
Zeitpunkt liefen zusätzlich die Entschlüsselung und Prüfung der VHDs.
Die Wiederholung begann mit einer frischen leeren Zielplatte nach Ende
der Entschlüsselung. Der DVD-Installer beendete den Schreibvorgang und
löste um 22:42 UTC den Start ohne externe Medien aus. Um 22:51 UTC
bestand der BIOS-Gast die gleiche Prüfung bis zum X11-Desktop und zum
ausführbaren Streaming-Client auf der eigenen Platte.

Beide Linux-Skripte verifizierten die neu eingehängten USB-Dateisysteme.
Der Live-Stick erreichte um 22:55 UTC unter UEFI den Desktop direkt von
der FAT-Partition `/dev/sda1`. Der Installationsstick startete mit BIOS
und löste um 22:58 UTC den Kaltstart ohne Stick mit UEFI aus.

PowerShell 7 auf Linux bestand beide Schreib- und Leseprüfungen mit
simulierten Laufwerksfunktionen. Der [separate Windows-Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49033102163)
lieferte zwei mit echtem DiskPart erstellte VHDs. Alle Daten wurden nach
der Übertragung noch einmal gegen das ISO geprüft. Das verschlüsselte
Transferarchiv und der private Einmalschlüssel wurden gelöscht.

## Wartezeit bei fehlender Antwort des Managers

Der physische Thinclient protokollierte in einem Startlauf zunächst eine
erfolgreiche Synchronisierung nach rund 59 Sekunden. Beim Wechsel der
Netzverbindung liefen die Vorbereitung und der periodische Abgleich
gleichzeitig. Ein Aufruf von curl wartete 25.002 Millisekunden. Der
erste bestätigte Abgleich über WireGuard gelang nach rund 118 Sekunden.
Die jüngsten 120 Einträge zur Laufzeit waren erfolgreiche Abgleiche.

Seit `0b6f8d5` wartet der periodische Abgleich auf das Ende der
Vorbereitung. Für den ersten POST gelten drei Sekunden für den
Verbindungsaufbau und sechs Sekunden insgesamt. Ein lokaler Testserver
nahm die Anfrage an und antwortete absichtlich nicht. Der Aufrufer fuhr
nach 6,103 Sekunden fort. Die nachfolgenden Abgleiche behalten ihre
bisherigen Zeitlimits. Ein weiterer Test behielt bei einer ausgebliebenen
Antwort die vorhandene Gerätesperre bei und löste sie erst nach einer
erfolgreichen Antwort mit entsprechender Anweisung.

## Prüfung der unter Windows erzeugten USB-Datenträger auf Hetzner

Die beiden unter Windows mit DiskPart beschriebenen virtuellen Datenträger
aus [Lauf 49033102163](https://github.com/meinzeug/beagle-os/actions/runs/49033102163)
wurden nach dem Abmelden der Laufwerke verschlüsselt übertragen. Die
SHA-256-Werte beider VHDs stimmten nach dem Entschlüsseln mit dem
Windows-Protokoll überein. Nach der Konvertierung in ein Rohabbild wurden
Kernel, Initramfs, SquashFS und die EFI-Datei gegen das Ausgangsmedium
geprüft. QEMU auf der temporären Hetzner-VM präsentierte die Abbilder als
USB-Massenspeicher. Für diese Durchläufe gab es keine künstliche Auflösung
des im Testprofil absichtlich ungültigen Manager-Hostnamens.

| Medium | Start | Ziel | Ergebnis in UTC |
|---|---|---|---|
| Windows Live | UEFI | Direkt vom Stick | 12. Dezember 23:04:42, Desktop |
| Windows Live | BIOS | Direkt vom Stick | 12. Dezember 23:17:06, Desktop |
| Windows Installation ohne Netzwerkkarte | UEFI | Kaltstart mit BIOS, Netzwerk wieder verfügbar | 12. Dezember 23:48:01, Desktop |
| Windows Installation mit Netzwerk | BIOS | Kaltstart mit UEFI | 13. Dezember 00:01:38, Desktop |
| Linux Installation aus dem CI-Abbild | BIOS | Kaltstart mit UEFI | 12. Dezember 23:07:18, Desktop |

Der Installer musste die Installation abschließen. Für die Abnahme der
Zielplatte wurde eine neue QEMU-Instanz ohne USB-Stick und ohne CD gestartet.
Die beiden wiederholten Windows-Installationen prüften DHCP, Standardroute,
Xorg, Openbox, NetBridge und den ausführbaren Streaming-Client. Der
Testmanager für eine echte Gerätebindung war den nachfolgenden
Durchläufen vorbehalten.

Bei einer früheren Parallelprüfung liefen die beiden Zielplatten unter
`/tmp` in ein gemeinsames, 1,9 GiB großes tmpfs. QEMU hielt sie mit
`nospace` an. Beide Gäste konnten nach Freigabe von Platz fortfahren.
Für die Tabelle zählen die vollständigen Wiederholungen mit neuen
Zielplatten. Seit `53bfac6` liegen diese unter `/var/tmp`.

## Auf srv1 angebotene Medien mit gebundenem Testgerät

Für den Stand `2145e20` wurden die vier angebotenen Vorlagen und deren
SHA-256-Einträge über HTTPS geprüft. Die Skripte wurden für ein isoliertes
Geräteprofil gerendert. Das Profil enthielt die Adresse und den
TLS-Schlüsselabdruck des Testmanagers. Diese Tests registrierten keine
zusätzlichen Geräte am produktiven Manager.

| Datei | SHA-256 |
|---|---|
| Installer-ISO | `ccc3c1e0224fd8c3db0712715f2e06d861964dfb9e2b4cfe076f9a56f637780a` |
| USB-Paket | `88a5f31dafd4b0631074d333df9475145df65211ad9f0c62896e460f96101e28` |
| Prüfsummenliste des Live-Systems | `adfcd1c688a56bf487b5f16c545917ad60cdd0b4fe7fe542516ce4af7d4ae300` |

Die Shell-Skripte schrieben je einen über den Linux-USB-Stack simulierten
Wechseldatenträger. Die folgenden PowerShell-7-Läufe verwendeten Linux
mit simulierten Windows-Laufwerksfunktionen. Die separate Windows-Prüfung
mit DiskPart ist oben beschrieben.

| Werkzeug | Quelle | Erreichtes Ziel | Abnahme in UTC |
|---|---|---|---|
| Shell Live | BIOS, Stick | X11 und Openbox direkt von FAT | 12. Dezember 23:34:48 |
| Shell Installer | UEFI, Stick | Kaltstart mit BIOS von ext4 | 12. Dezember 23:51:00 |
| PowerShell Live | UEFI, Stick | X11 und Openbox direkt von FAT | 13. Dezember 00:02:17 |
| PowerShell Installer | BIOS, Stick | Kaltstart mit UEFI von ext4 | 13. Dezember 00:18:54 |

Die Registrierung lieferte HTTP 201. Nach der Bindung an das Testgerät
antwortete der Manager auf dessen Gerätesynchronisierung mit HTTP 200.
Der Streaming-Client hatte in allen vier Fällen den SHA-256-Wert
`a91294f11512782b515a8b0a2127b46b42c80dfe84fcde3479b3d0fbfe0142c6`.
Die Prüfung des Live-Sticks aus Windows mit den zusätzlichen Anforderungen
an Standardroute und NetBridge bestand erneut am 13. Dezember um 00:10:45
unter BIOS und um 00:19:07 UTC unter UEFI.

## Laufende Sitzung beim Aktualisieren schützen

Auf dem physischen Thinclient lief der native Prozess als `beagle-stream`.
Der bisherige Test prüfte einen Prozessnamen, der länger als das von
`pgrep -x` ausgewertete Linux-Feld ist, und zusätzlich das Startskript.
Seit `979483a` erkennt der Updater auch den nativen Prozess und den auf
15 Bytes gekürzten früheren Namen. Wenn die Prozessabfrage fehlschlägt,
bleiben das Downloadlimit und die Neustartsperre aktiv.

Die korrigierte Prüfung lief am 12. Dezember um 23:53 UTC direkt gegen
den aktiven Client. Sie meldete die Sitzung als beschäftigt. Der
Streaming-Dienst und der NetBridge-Agent blieben aktiv. Auf der physischen
Maschine lag eine neue Rolling-Version in Slot B bereit. Sie lief während
dieser Prüfung weiter von Slot A.

## Kaltstart und zweiter Start am 13. Dezember

Ein weiteres Exemplar der auf srv1 angebotenen ISO aus `2145e20` startete
von einem virtuellen USB-Datenträger mit einem separaten Profil für die
Test-VM 296. Der Installer lief ohne Netzwerkkarte, bestätigte um 00:29 UTC
den Abschluss und schrieb 1 448 493 056 Bytes auf die Zielplatte. Die
strenge Prüfung des Offline-Starts meldete eine Wartezeit auf das Netzwerk.
Daher gilt dieser Lauf nur für die Installation und den anschließenden
Kaltstart. Ohne Installationsmedium oder Profilstick erreichte die Platte
unter UEFI um 00:43:37 UTC den Desktop mit Openbox, X11, DHCP und dem
geprüften Streaming-Client.

Beim zweiten Start einer Kopie der mit PowerShell installierten Platte
fehlten `ip=none` und `systemd.ssh_auto=no` in allen fünf vom Updater
neu erzeugten GRUB-Einträgen. Der erste Start hatte beide Optionen noch
enthalten. Der Updater behält seit `ebef0f6` die passenden Netzwerkeinstellungen,
die Kompatibilitätsmodi und die Wahl zwischen Desktop und Gaming auf
installierten Systemen bei. Bei FAT-Medien benötigt das Menü nur die
Module, die im eigenständigen Windows-Bootloader enthalten sind.

### Test auf FAT32 und ext4

`sudo bash scripts/test-thin-client-update-media.sh` erzeugt auf einem
isolierten Linux-Testhost zwei neue Dateisysteme in temporären Abbilddateien.
Der Test nimmt kein Laufwerk als Parameter entgegen. Benötigt werden
Loop-Geräte, Mount-Namespaces, Python 3, dosfstools, e2fsprogs, util-linux
und grub-script-check.

Am 13. Dezember um 00:45 UTC wechselte die Auswahl auf Hetzner unter
FAT32 und ext4 jeweils von A nach B und zurück nach A. Beide Bootmenüs
bestanden die GRUB-Syntaxprüfung. Nach erneutem schreibgeschütztem Einhängen
stimmten Menü und Startauswahl überein. Das FAT-Dateisystem hatte beim
Fehlertest null freie Blöcke. Der Schreibversuch lieferte `ENOSPC` und
die vorherige Auswahl blieb lesbar. Die Testdateien für diesen
Dateisystemtest sind klein. Die großen Kernel- und Systemdateien werden
in den separaten Startprüfungen verwendet.

Am 13. Dezember um 02:36:50 UTC führte derselbe Test auf Hetzner mit
dem Updater aus `26676e2` zusätzlich eine echte Archivextraktion auf
beiden Dateisystemen aus. Vor dem Aktivieren und vor dem Zurückwechseln
wurde der jeweils andere Kernel beschädigt. Der Updater lehnte beide
Wechsel ab und ließ Menü, Auswahl und ausstehende Bestätigung unverändert.
Nach Wiederherstellung der Datei gelangen beide Wechsel. Der Test
simuliert die Kernelargumente des nächsten Starts aus dem erzeugten
GRUB-Eintrag. Nach erneutem Einhängen im Lesemodus waren die Versionen
1.0 in A und 2.0 in B sowie beide Slot-Zuweisungen korrekt.

### Wiederaufnahme und Cache

Die Übertragung eines 1 111 741 573 Bytes großen Updatepakets an die
Testplatte brach nach 900 Sekunden ab. Der Server hatte rund 781 MB
gesendet. Die interne Wiederholung von curl begann bei Byte null. Der
Test mit einem lokalen HTTP-Server reproduzierte das mit 131 072 bereits
empfangenen Bytes. Seit `c8c118c` liest jeder Wiederholungsversuch den
aktuellen Dateistand neu. Die erwartete SHA-256-Summe bindet die Teildatei
an genau einen Build.

Eine neue Kopie des Updaters lief auf der isolierten Testplatte unter
`/run`. Beim Wechsel auf diese Kopie waren 220 299 264 Bytes gespeichert.
Der HTTPS-Testserver protokollierte die erste Fortsetzung genau an dieser
Position. Nach einem weiteren, absichtlich auf 480 Sekunden verkürzten
Zeitlimit folgte am 13. Dezember um 01:00:02 UTC der nächste Abruf bei
Byte 699 383 808. Eine laufende Kundensitzung war an diesem Test nicht
beteiligt.

Seit `5367b0a` trennt der Shell-Schreiber einen unterbrochenen Abruf von
einer älteren, gleichnamigen Datei im Cache. Ein Test mit echtem curl und
einem HTTP-Server schließt die erste Antwort nach der Hälfte der Datei.
Die zweite Anfrage setzt genau dort an. Ein absichtlich veraltetes ISO
gleicher Länge, unvollständige und doppelte Prüfsummen, eine zusätzliche
Signaturzeile sowie ein ISO mit fehlerhaftem innerem Manifest prüfen
die Fehlerpfade. Die vorhandenen Startdateien bleiben bei einer
fehlgeschlagenen Prüfung erhalten.

### Zweite Windows-Abnahme auf Hetzner

Der [Windows-Lauf 49044514251](https://github.com/meinzeug/beagle-os/actions/runs/49044514251)
benutzte den Stand `8dd4ec4` und die Thinclient-ISO mit SHA-256
`70431b2e941529e90960753f85c889b5d38d156785148bb93baf1acfea355271`.
Windows Server 2025 stellte für jedes Skript eine neue dynamische VHD
mit 8 GiB bereit. Der Testadapter meldete diese beiden leeren Testplatten
als USB und prüfte ihre Identität vor jedem Schreibzugriff. DiskPart
und Windows PowerShell schrieben die Medien. Nach dem Aushängen wurden
beide Dateien verschlüsselt übertragen und mit den Hashes des
Windows-Laufs abgeglichen.

| Variante | SHA-256 der VHD |
|---|---|
| Installer | `a6e2d58fb647fed8c68ce8871c60d33b93fb21ea08a042886196600cfcdfb781` |
| Live | `bc7355a66fadc0081bf07ab0b1cf655c7d1c217a94fd3a353fb741088ac24dae` |

Nach der Konvertierung in Rohabbilder las der Test auf Hetzner die
FAT-Dateien erneut. Für die Starts dienten virtuelle USB-Massenspeicher
mit separaten Schreibschichten. Die Zeit bezieht sich jeweils auf die
erfolgreiche Desktop-Prüfung am 13. Dezember 2026 in UTC.

| Startmedium | Firmware des Sticks | Desktop von | Uhrzeit |
|---|---|---|---|
| Installation | BIOS | leere Zielplatte nach Installation, UEFI | 00:56:22 |
| Installation | UEFI | leere Zielplatte nach Installation, BIOS | 01:10:26 |
| Live | BIOS | demselben USB-Stick | 01:17:55 |
| Live | UEFI | demselben USB-Stick | 01:25:23 |

Die beiden installierten Rechner wurden ohne USB neu gestartet. Alle vier
Prüfungen erfassten DHCP, Xorg, Openbox und den Client. Der Testmanager
war in dieser Windows-Reihe absichtlich unerreichbar. Die
Registrierung an einem isolierten Manager ist separat belegt.

### Firmware und Rohabbild

Bei [Lauf 49047437725](https://github.com/meinzeug/beagle-os/actions/runs/49047437725)
erreichte der UEFI-Start der als USB eingebundenen ISO innerhalb von
540 Sekunden kein Menü. Der Konsolenabzug zeigt das TianoCore-Logo.
Das Laufwerk wurde in diesem Lauf vor dem Abbruch nicht als Artefakt
gespeichert. Die genaue Ursache ist daher offen.

Die über HTTPS abgerufene ISO von srv1 aus `09a6bec` hatte 1 413 222 400
Bytes und SHA-256
`e544affc57b685e1c0f895444af8209b6b76864bbbdc7ad6e3477e5c2fb0fcaf`.
Das dazugehörige USB-Paket hatte SHA-256
`207634739406768f79306a1d77a3193ed2ad4f68d235af420417c4dea5b24509`.
Auf lokalem KVM erreichte diese ISO als USB-Laufwerk unter UEFI
nach 74,28 Sekunden die geprüfte Installer-Shell. Eine am Anfang
bytegleiche Kopie auf einem simulierten 8-GiB-Stick bestand unter UEFI
nach 72,90 Sekunden und unter BIOS nach 78,43 Sekunden. Das Laufwerk
war jeweils schreibgeschützt. Ein zu früh gestarteter Versuch vor
Abschluss der Kopie wurde verworfen.

Auf `da1d850` bestanden anschließend beide unabhängigen Builds
[49049824765](https://github.com/meinzeug/beagle-os/actions/runs/49049824765)
und [49049832667](https://github.com/meinzeug/beagle-os/actions/runs/49049832667)
die BIOS- und UEFI-Tests für DVD, USB und die Windows-Startdateien.
Der zweite Lauf prüfte zusätzlich beide Schreiber auf frischen VHDs
unter Windows.

### Reproduzierbarkeit des USB-Pakets

Ein lokaler Test verwendete einen abweichenden Namen für das
Build-Verzeichnis. Zuvor gelangten die Startdateien unter diesem Namen
ins Archiv. Bei fehlender `initrd.img` ersetzte der fehlerhafte Lauf
das funktionierende Paket vor der Prüfung. Die neue Paketierung prüft
die ursprünglichen Hashes vor dem Veröffentlichen und legt die vier
Dateien immer unter `dist/pve-thin-client-installer/live/` ab.
Ein beschreibbares Arbeitsverzeichnis verhindert, dass die
schreibgeschützten Verzeichnisrechte der ISO das Aufräumen blockieren.

Zwei vollständige Paketläufe mit den echten Live-Dateien der
srv1-ISO aus `09a6bec` verwendeten dasselbe Skriptverzeichnis. Für
die separaten Kiosk-Artefakte wurden Platzhalter eingesetzt. Vor dem
zweiten Lauf änderte der Test die Zeit eines Skripts und legte eine
Python-Cachedatei an. Beide Archive hatten SHA-256
`76e16829cc9b3a17b29a30298ffc55109203c20bb8747e146d004888f75105f5`.
Die Veröffentlichungslisten stimmten, die temporären Kopien waren
entfernt. Eine tatsächliche Änderung am Skriptinhalt erzeugt weiterhin
eine andere Prüfsumme. Dieser Hash identifiziert nur das lokale
Testpaket.

### Auf srv1 angebotene Medien nach der Korrektur des Offline-Starts

Auf dem temporären CX23 in Helsinki liefen am 13. Dezember 2026 sechs
weitere Prüfungen mit dem über HTTPS geladenen Stand `09a6bec`.
Die Hashes der ISO und des USB-Pakets im Downloadverzeichnis waren
`e544affc57b685e1c0f895444af8209b6b76864bbbdc7ad6e3477e5c2fb0fcaf`
und `207634739406768f79306a1d77a3193ed2ad4f68d235af420417c4dea5b24509`.
Die Prüfsummenliste der ISO-Livedateien hatte SHA-256
`d61767b0974cd31f5f6bee26c3c122e75e2f01e44ee590057f92859530fdaa6b`.

| Startmedium | Firmware beim ersten Start | Installation beendet (UTC) | Ergebnis des Desktoptests (UTC) |
|---|---|---|---|
| ISO als USB-Massenspeicher mit Shell-Profil | UEFI | 01:34:52 | UEFI von Zielplatte um 01:42:14 |
| ISO als DVD mit PowerShell-Profil | BIOS | 01:52:35 | BIOS von Zielplatte um 01:59:56 |
| Shell-Installer | BIOS | 02:07:22 | UEFI von Zielplatte um 02:14:42 |
| Shell Live | UEFI | entfällt | Live vom Stick um 02:08:30 |
| PowerShell-Installer | UEFI | 02:15:58 | BIOS von Zielplatte um 02:23:25 |
| PowerShell Live | BIOS | entfällt | Live vom Stick um 02:25:13 |

Beide ISO-Installationen liefen im Offline-Modus. Der USB-Gast hatte
keine Netzwerkkarte, der DVD-Gast eine VirtIO-Karte. Beide kamen ohne
fehlgeschlagenen Netzwerk-Wartedienst aus. Für jeden Kaltstart enthielt
das neue QEMU-Gerätemodell nur noch die Zielplatte und die zum Test
nötige Netzwerkverbindung. Bei Live-Starts blieb der simulierte Stick
angesteckt. Der Desktoptest prüfte den Bootmodus und das Medium, X11,
Openbox, die Netzwerkkonfiguration, die Runtime, den NetBridge-Dienst
und die SHA-256 des ausführbaren Streaming-Clients (`a91294f11512…`).
Die Profile zeigten auf einen getrennten Testmanager. Eine produktive
Desktop-Sitzung war nicht Teil dieser sechs Prüfungen.

Die Linux-Schreiber nutzten den simulierten USB-Wechseldatenträger
im Linux-Kernel, PowerShell 7 auf Linux die nachgebildeten
Windows-Laufwerksfunktionen. Der getrennte DiskPart-Test oben deckt
den nativen Windows-Schreibpfad ab.

### Unterbrochenes Update und Rückkehr zur vorherigen Installation

Ausgangspunkt war eine Kopie der mit PowerShell erstellten Installation
von Version 8.3.20. Der alte Updater brach bei langsamer Übertragung ab.
Auf dem Testgerät lief danach der korrigierte Client aus `/run`. Ein
absichtlich auf 480 Sekunden begrenzter Transfer brach mehrfach ab.
Weitere Aufrufe setzten denselben Download ab 220 299 264, 699 383 808
und 1 077 313 536 Bytes fort. Das vollständige Archiv mit 1 111 741 573
Bytes hatte SHA-256
`e7d9bbda9b26494706b39bc912b183b97cbf98617eaf3ad1eb65873f6e5a8e25`.

Der Start von Slot B bestätigte Version 8.3.21 unter UEFI. Beide
Kennzeichen für einen ausstehenden Neustart oder eine Bestätigung waren
danach aus. Der Rückweg startete Slot A unter BIOS bis zum Desktop.
Dessen ältere Windows-Installation meldete `unknown` als Version und
zeigte als vorherigen Slot fälschlich erneut A an. Zwei Aufrufe des
reparierten `confirm-boot` auf demselben Testgerät erkannten A mit
8.3.20 und B mit 8.3.21. Die gesicherte Fassung blieb bytegleich.

Der anschließende Regressionstest reproduzierte 16 Fehlerfälle. Seit
`26676e2` muss der ausgewählte Slot zum Manifest passen. Der Updater
prüft Kernel, Initramfs und SquashFS vor dem Aktivieren und vor einem
Rollback. Der erste Wechsel eines Live-Sticks erhält ein Manifest für
die ursprünglichen Dateien. Sobald ein neuer Download den inaktiven
Slot ersetzt, kann die alte Rücksprungversion nicht mehr ausgewählt
werden. Alle 263 betroffenen USB-, Thinclient- und Update-Tests bestanden.

### Erneuter Start desselben Live-Sticks mit anderer Firmware

Die [Test-ISO 8.3.21](https://github.com/meinzeug/beagle-os/actions/runs/49042991100)
von `8dd4ec4` und die zugehörigen Linux-Skripte durchliefen am
13. Dezember auf Hetzner folgende Tests. Die Zeitangaben sind UTC.

| Medium | Installation beendet | Desktop erreicht |
|---|---|---|
| ISO als USB, UEFI, ohne Netzwerkkarte | 02:31:19 | 02:37:57 von Platte unter UEFI |
| ISO als DVD, BIOS, Offline-Modus | 02:33:06 | 02:39:58 von Platte unter BIOS |
| Installationsstick aus dem Shell-Skript | 02:44:16 unter BIOS | 02:50:43 von Platte unter UEFI |
| Live-Stick aus dem Shell-Skript | entfällt | 02:46:47 unter UEFI und 02:54:15 unter BIOS |

Auf dem Live-Stick sicherte der Test nach dem UEFI-Start eine Markierung
und die SHA-256 des Profils. Nach dem Herunterfahren startete er den
gleichen FAT32-Inhalt mit einem weiteren beschreibbaren Overlay unter
BIOS. Der Gast erkannte um 02:57:07 sein Wechsellaufwerk als `/dev/sda1`,
las die Markierung aus dem Zustandsverzeichnis und bestätigte die
unveränderte Prüfsumme von `pve-thin-client/preset.env`. Der Test belegt
das Speichern dieser Daten auf dem Stick. Er prüft keine vollständige
Persistenz des Live-Desktops.

### Firmwarediagnose und FAT32-Geometrie

Im [ersten Lauf für 8.3.22](https://github.com/meinzeug/beagle-os/actions/runs/49055947073)
meldete OVMF beim kleinen FAT32-Prüfabbild keine Bootoption.
Die Sektorzahl vor der Partition war im Dateisystem mit null angegeben,
obwohl die Partition bei Sektor 2 048 begann. Seit `6313d74` stimmen die
Werte überein. Vor dem Start vergleicht der Test die beiden FAT32-Bootsektoren
und liest den EFI-Loader und die GRUB-Datei zurück. Bei einem misslungenen
Start sammelt er zusätzlich das Abbild und die Laufwerksstatistik.

Je 20 lokale UEFI-Starts vor und nach der Anpassung erreichten das
Bootmenü. Die abweichende Sektorzahl ist damit als Ursache des früheren
CI-Ausfalls nicht belegt. Ein absichtlich leeres Medium führte zum
erwarteten Fehler mit Konsolenbild und Lesestatistik. Der
[neue Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49057802492)
bestand die Bootprüfungen und den Schreibtest auf Windows Server 2025.

### Thinclient 8.3.22 auf Hetzner, 13. Dezember

Für die Abnahme von `6313d74` kam die ISO mit SHA-256
`46418a09c9712d47c573b8c89287970c9cb22fc7918c0c99dd273516a22d01e4`
zum Einsatz. Die Linux-Skripte schrieben die beiden USB-Geräte über den
virtuellen USB-Controller des Testhosts. Die Kontrolle nach dem erneuten
Einbinden war um 03:18:20 UTC für Live und 03:20:20 für Installation
erfolgreich. Die [Windows-Prüfung](https://github.com/meinzeug/beagle-os/actions/runs/49059067252)
benutzte Windows PowerShell, DiskPart und zwei leere virtuelle Festplatten.
Die verschlüsselt übertragenen Dateien wurden nach der Prüfung in
USB-Massenspeicher für QEMU umgewandelt. Die Prüfsummen der VHD-Dateien
vor der Umwandlung waren

- Live `a239d139662c3815c527acdda1b5b77d56857f8771057fcba9b6cdbc60855c78`
- Installation `d5e244323db94529df1c26dc099c8f4a17a92a35e9cb3fcb323d4f2903ddab36`

Alle Uhrzeiten sind UTC. Bei Installationen startete eine neue QEMU-Instanz
mit der beschriebenen Systemplatte und ohne die Installationsmedien.
Beim Live-Betrieb prüfte der Test das Wechsellaufwerk als Startmedium.

| Medium | Erster Start | Installation fertig | Desktop erreicht | Quelle des Desktops |
|---|---|---|---|---|
| ISO als USB, ohne Netzwerkkarte | UEFI | 03:23:46 | 03:30:11 | Platte, UEFI |
| ISO als DVD, offline | BIOS | 03:23:46 | 03:30:24 | Platte, BIOS |
| Linux-Installer | BIOS | 03:36:35 | 03:43:04 | Platte, UEFI |
| Linux-Live | UEFI | entfällt | 03:37:23 | USB |
| Windows-Installer | UEFI | 03:43:27 | 03:49:47 | Platte, BIOS |
| Windows-Live | BIOS | entfällt | 03:50:38 | USB |
| Windows-Installer | BIOS | 03:55:46 | 04:01:58 | Platte, UEFI |
| Windows-Live | UEFI | entfällt | 03:57:18 | USB |

Die Windows-Profile dieser Runde enthielten eine absichtlich unerreichbare
Manageradresse. Geprüft wurden dort DHCP, Xorg, Openbox und der vorhandene
Client. Ab 8.3.23 kam eine kontrollierte Gegenstelle mit einem eigenen
Zertifikat zur Prüfung der Anmeldung hinzu. Das temporäre verschlüsselte
CI-Artefakt und der dazugehörige private Schlüssel wurden gelöscht.

### Wiederholung des UEFI-Fehlers mit unverändertem Datenträger

Beim [ersten Versuch für 8.3.23](https://github.com/meinzeug/beagle-os/actions/runs/49060835503)
blieb der Fehler trotz korrekter FAT32-Geometrie reproduzierbar. Die
Firmware hatte nur 96 768 Bytes in 75 Vorgängen gelesen. Bereits der
EFI-Loader ist 806 912 Bytes groß. Das unveränderte Prüfabbild mit SHA-256
`2c9dbed6547dc9d7b92bec733db801168679d4ba58c5de78d8d3dc5fcebbd7a4`
bestand `fsck.fat -n` und 15 lokale Starts. Sein EFI-Loader stimmte
bytegenau mit dem aus dem erfolgreichen Vorgängerlauf überein.

Die [Wiederholung auf den CI-Hosts](https://github.com/meinzeug/beagle-os/actions/runs/49062162625)
blieb auf Ubuntu 26.04 mit verschachteltem KVM, QEMU 10.2.1 und OVMF
2025.11 im vierten Versuch hängen. Mit Q35 trat der Stillstand im dritten
Versuch auf. Auf Ubuntu 24.04 mit QEMU 8.2.2 gelangen alle 22 Versuche.
Das grenzt die betroffene Kombination ein. Die genaue Ursache innerhalb
des Virtualisierungsstapels ist offen.

Seit `2eb42e7` verwendet die CI für USB-Starts mit UEFI die
Softwareemulation von QEMU. Das gilt für die ISO am USB-Anschluss und für
das FAT32-Prüfabbild. BIOS und DVD behalten die bisherige Beschleunigung.
Beim [Vergleich mit identischem Abbild](https://github.com/meinzeug/beagle-os/actions/runs/49063156987)
erreichten beide Hostvarianten je 24-mal in Folge das Bootmenü.
Die eigentlichen [Build- und Schreibprüfungen](https://github.com/meinzeug/beagle-os/actions/runs/49063042937)
liefen danach ebenfalls durch. Für fehlgeschlagene Bootversuche gibt es
keine automatische Wiederholung.

### Anmeldeprüfung mit 8.3.23

Der Testhost prüfte die ISO `4baff43a3da31218a8f3a8e9cc4e618882278238fe574aea7a1d1067adab788b`
und das Archiv für die Linux-Schreibskripte
`71a40b4518c59b6defccb7884c90fdf7717fc9c8742ab7f39912d8162231658e`.
Die [Windows-Skripte](https://github.com/meinzeug/beagle-os/actions/runs/49064481347)
erstellten zwei 8-GiB-Datenträger mit echten Bootdateien. Die VHD-Dateien
hatten folgende SHA-256-Werte.

- Live `784653f56bc4071c0aa85c20ecc3ec511052b35e0a280705177d477c43a9fd80`
- Installation `7ba47a23514f853c26f9e25d2a04e87e4c109732cb898ee003f3adbf9bf4b23d`

Den vier Medien waren separate Zugangsdaten für eine isolierte
Testverwaltung zugeordnet. Ihre TLS-Verbindung war an den öffentlichen
Schlüssel dieser Verwaltung gebunden. Die VM-Nummer 296 in den Profilen
bezeichnet ausschließlich eine Testzuordnung. Alle vier Anmeldungen
lieferten HTTP 201. Beim folgenden Abgleich bestätigte die Gegenstelle
die Gerätebindung mit HTTP 200.

| Medium | Installation fertig | Desktop am 13. Dezember, UTC | Geprüftes Medium |
|---|---|---|---|
| Windows-Installer, UEFI | 04:25:51 | 04:32:46, BIOS | `/dev/vda2`, ext4 |
| Windows-Live | entfällt | 04:40:27, BIOS | `/dev/sda1`, FAT32 |
| Linux-Installer, BIOS | 04:50:21 | 04:57:58, UEFI | `/dev/vda2`, ext4 |
| Linux-Live | entfällt | 05:07:07, UEFI | `/dev/sda1`, FAT32 |

Auf beiden installierten Rechnern bestätigte das Manifest Slot A und
Version 8.3.23. Für die Abnahme waren Xorg, Openbox und die geprüfte
Clientdatei erforderlich. Die Testverwaltung stellt keinen Videostream
bereit. Die Streaming-Prüfung mit echter Bildübertragung erfolgt separat.

### Aktualisierung und Rückkehr mit unverändertem Updater

Die aus dem Linux-Installationsstick 8.3.22 installierte Platte blieb für
alle drei Starts dieselbe. Nur im Arbeitsspeicher der Test-VM wurde der
abgesicherte Update-Kanal des Labors für diesen Versuch freigegeben.
Auf dem Medium waren Updates zunächst deaktiviert. Weder der Updater noch
die Startdateien wurden von Hand ausgetauscht.

| Stand am 13. Dezember, UTC | Firmware | Kernelparameter | Bestätigtes System |
|---|---|---|---|
| 04:09:23 | UEFI | `live-media-path=/live/a` | 8.3.22, Slot A |
| 05:28:33 | BIOS | `live-media-path=/live/b` | 8.3.23, Slot B |
| 05:47:04 | UEFI | `live-media-path=/live/a` | 8.3.22, Slot A |

Der erste Download brach nach 900 Sekunden bei 785 301 504 von
1 111 495 381 Bytes ab. Die Gegenstelle protokollierte die Fortsetzung ab
genau diesem Offset. Der Updater prüfte das Paket und schrieb Slot B.
Vor jedem Ausschalten stimmten der nächste Startslot und der Link
`/live/current` überein. Nach jedem Wechsel wurde die Installation
automatisch bestätigt. Im laufenden System stimmten Build-Version,
Kernelparameter, Installationsmanifest und Slot überein. Das vorherige
Manifest gehörte jeweils zum anderen Slot. Beide Felder `pending_reboot`
und `pending_confirm` waren anschließend `false`. Xorg und Openbox liefen
bei jedem Start ohne angeschlossenes Installationsmedium.

In 8.3.23 löste die nicht erreichbare Stream-Gegenstelle trotz vorhandener
Clientprogramme noch `health-failed` aus. Der folgende Rollback wurde für
den Test bewusst angefordert. Er erfolgte nicht automatisch.

### USB-Skripte und Zustandsmeldung in 8.3.24

Die [Testversion aus `cdd0314`](https://github.com/meinzeug/beagle-os/actions/runs/49067037401)
enthält den überarbeiteten Gesundheitscheck. Der SHA-256-Abgleich auf
dem Hetzner-Host umfasste das Archiv aus der CI, die Bootdateien und die
im SquashFS enthaltenen Prüf-, Anmelde- und Updateprogramme.

| Datei | SHA-256 |
|---|---|
| Thinclient-ISO | `559d5bba293761a0f71899ed5a86472854365cd52947e2993caebfb154eb14be` |
| USB-Paket | `2eb3e1e74ebe2f8c0fde8ccc3d8eeb2d1135fde365fc152e63b400764d5993ec` |
| Windows-VHD, Installation | `61c24460bbece776983cdd04c387d25f09005a1c28cf52f78b7ee4bc43bf7c4c` |
| Windows-VHD, Live | `92d529ca01c65c1a4a50ed2ab40f6d21bb7e4115b5a4f385cb1f010dbedf42f4` |

Die Shell-Skripte beschrieben je ein simuliertes 8-GiB-USB-Gerät.
Der erneute Lesezugriff nach dem Einbinden bestand für Live um 05:08:04
UTC und für Installation um 05:09:53 UTC. Der
[Windows-Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49068473159)
verwendete Windows PowerShell 5.1 und DiskPart auf Windows Server 2025.
Beide VHDs waren verschlüsselt übertragen worden. Nach dem Entschlüsseln
stimmten die Dateihashes, der FAT-Inhalt und das zugeordnete VM-Profil.
QEMU erhielt die konvertierten Abbilder als USB-Massenspeicher.

| Quelle und Firmware | Installation fertig | Desktop am 13. Dezember, UTC | Eingebundenes Startmedium |
|---|---|---|---|
| Windows-Installer, UEFI | 05:14:04 | 05:21:03, BIOS | `/dev/vda2`, ext4 |
| Windows-Live, BIOS | entfällt | 05:29:07, BIOS | `/dev/sda1`, FAT32 |
| Linux-Installer, BIOS | 05:40:53 | 05:48:03, UEFI | `/dev/vda2`, ext4 |
| Linux-Live, UEFI | entfällt | 05:56:04, UEFI | `/dev/sda1`, FAT32 |

Jeder der vier Clients erhielt HTTP 201 für die Anmeldung und HTTP 200
für den gerätegebundenen Abgleich. Der Test-Broker lieferte absichtlich
kein Stream-Ziel. Nach dem Abschluss des Gesundheitschecks meldeten alle
vier Clients `broker session unreachable` und beide Clientprogramme als
vorhanden. `health_failure` und `rollback_recommended` waren `false`.
Bei den Installationen blieb der Updatezustand `current`, beim Live-Betrieb
war die automatische Aktualisierung deaktiviert.

### Autologin und Geräteverwaltung

Der Windows-Live-Stick meldete trotz Xorg und Openbox den Autologin als
inaktiv. Der Desktop startete über die Beagle-Anpassung von
`getty@tty1.service`. Die alte Prüfung fragte nur `beagle-autologin.service`
ab. Nach dem unveränderten Start wurde `99eb5af` im Arbeitsspeicher
dieser Test-VM geprüft. Die Restart-Funktion des Geräteskripts ersetzte
die Xorg- und Openbox-Prozesse, die alte Xorg-PID war verschwunden und
die Prüfung meldete `active`. Dieser Versuch rief die Funktion lokal auf.

Auf dem physischen Thinclient von VM100 blieb der Prozess des laufenden
Streams bei der Aktualisierung der flüchtigen Laufzeitdateien unverändert.
Am 13. Dezember gegen 05:43 UTC bestätigte auch der bei srv1 gespeicherte
Bericht den aktiven Autologin, die vorhandene Laufzeit und die
Erreichbarkeit beider Ziele. Auf eine Meldung `skipped-streaming` folgte
nach `ed54ed1` wieder `ready`. Zwei Regressionstests reproduzieren das
falsche Erkennen von GeForce NOW anhand eines Dateinamens in einem
Prozessargument oder eines ähnlich benannten Programms. Der physische
Rechner lief weiter von Slot A mit 8.3.20. Der Test ersetzt keinen
Kaltstart des physischen Gerätes mit neuem Medium.

### Installation von der ISO 8.3.24 mit getrenntem Profil

Für diese beiden Installationen war die ISO selbst das Startmedium. Das
Menü `Load VM profile from USB` las das VM-Profil von einem separaten
FAT-Datenträger ein. Der UEFI-Installer startete ohne Netzwerkkarte.
Beide Installationen liefen nach der Bestätigung von `/dev/vda` zu Ende.
Danach entfernte der Test sämtliche Installations- und Profilmedien und
startete den Rechner mit der installierten Platte und Netzwerkkarte neu.

| Quelle und Firmware | Profil | Installation fertig | Desktop am 13. Dezember, UTC |
|---|---|---|---|
| ISO als USB, UEFI | Shell | 05:55:54 | 06:02:34 |
| ISO als DVD, BIOS | PowerShell | 06:04:09 | 06:10:48 |

Beide Tests bestätigten `/dev/vda2` mit ext4, Slot A, Version 8.3.24,
Xorg und Openbox. Auch hier führte der fehlende Stream beim Test-Broker
zu einem Verbindungshinweis. Der Updatezustand blieb `current` ohne
Gesundheitsfehler oder Rollback-Empfehlung.

### Autologin im unveränderten Image 8.3.25

[CI für `99eb5af`](https://github.com/meinzeug/beagle-os/actions/runs/49072451394)
erzeugte das Testimage mit der Korrektur für `getty@tty1`. Die Nummer
8.3.25 diente der Unterscheidung der Testläufe. Das Projekt auf `main`
blieb bei 8.3.20. Der Testhost verglich die Bootdateien der ISO mit den
Live-Dateien des CI-Archivs, prüfte die Windows-Bootdateien und las das
SquashFS ohne Änderung aus. Dreizehn installierte Programme und Skripte
stimmten mit dem Quellstand überein. Die SHA-256-Prüfsumme des AppImage war
`c74c67da3a57de0e2fbc42b4548a620874156156291fe55ec6f226cfff11deb3`.

| Medium | SHA-256 |
|---|---|
| Thinclient-ISO | `13267b09366ba93b764ab2eac81a7068c67220bdd5452ea3fcc44efd1d765c9a` |
| daraus gepacktes USB-Archiv | `0ddbc6d2c72512aaf72c0b4618b76aef9c42f36238f66fb5b93df28bcbcaabc4` |
| Windows-VHD, Installation | `b6a5b1706244853d9ccba900e2f143afdbda9aa3a0ba40dbc4e3656ac8141de5` |
| Windows-VHD, Live | `54811583f29f8f4547622ebd14397897a940d6e3967dd28d01aaa0e734921d24` |

Die Shell-Skripte schrieben wieder getrennte 8-GiB-Sticks. Die
Leseprüfungen nach dem erneuten Einbinden bestanden um 06:17:13 UTC
für Live und um 06:19:10 UTC für Installation. Die beiden
[Windows-Datenträger](https://github.com/meinzeug/beagle-os/actions/runs/49073961285)
wurden erst nach der Prüfung mit Windows PowerShell und DiskPart
ausgehängt, verschlüsselt übertragen, auf Hetzner entschlüsselt und
als USB-Massenspeicher vorbereitet. Für beide stimmten SHA-256, FAT,
Bootdateien und VM-Profil.

Am 13. Dezember 2026 startete die ISO direkt als UEFI-USB-Medium ohne
Netzwerkkarte sowie als BIOS-DVD. Beide Installationen nutzten den
lokalen Inhalt mit separatem VM-Profil. Der UEFI-Installer meldete den
Abschluss um 06:23:13 UTC, der BIOS-Installer um 06:23:32 UTC. Ohne
Installations- und Profilmedium erreichten die Systeme um 06:30:38 UTC
und 06:30:11 UTC den Desktop. Beide liefen von `/dev/vda2` mit ext4,
Slot A und Version 8.3.25. Beide hatten Xorg und Openbox, meldeten
`autologin_state=active`, beide Clientprogramme und keinen Reparaturbedarf.
Die Anmeldung lieferte zweimal HTTP 201, der gerätegebundene Abgleich
jeweils HTTP 200. Der Testmanager deaktivierte beim Abgleich automatische
Updates. Die BIOS-Installation meldete nach der Abfrage `disabled` und
der unveränderte Updater bestätigte die zugehörige Profileinstellung.

Nach der ISO folgten vier unabhängige Starts von USB-Massenspeichern
auf demselben Hetzner-Testhost. Alle Zeiten gelten für den 13. Dezember
2026 in UTC. Bei den Installationen startete im zweiten QEMU-Prozess
ausschließlich die zuvor leere Zielplatte. Die Live-Tests hatten keine
Zielplatte.

| Skript und Modus | Firmware am Stick | Installation beendet | Desktop erreicht | Aktives Medium |
|---|---|---|---|---|
| Linux, Installation | BIOS | 06:38:00 | 06:45:38 mit UEFI | `/dev/vda2` ext4 |
| Windows PowerShell, Installation | UEFI | 06:39:18 | 06:46:47 mit BIOS | `/dev/vda2` ext4 |
| Linux, Live | UEFI | entfällt | 06:52:55 | `/dev/sda1` FAT32 |
| Windows PowerShell, Live | BIOS | entfällt | 06:54:52 | `/dev/sda1` FAT32 |

Die vier Systeme meldeten Version 8.3.25, eine aktive automatische
Anmeldung, beide ausführbaren Clientprogramme und einen laufenden
NetBridge-Agenten. Die Disk-Manifeste bestätigten Slot A. Die Registrierung
und der authentifizierte Abgleich mit dem Testmanager gelangen. Der bewusst
unerreichbare Stream-Broker löste auf keinem Gerät einen lokalen
Laufzeitfehler oder eine Rollback-Empfehlung aus. Zusätzlich bestand
der SSH-Prüfbefehl des USB-Testskripts als Benutzer `thinclient` auf
beiden Live-Systemen. Damit ist der Start bis zum Desktop belegt.
Die Bildübertragung zu einem echten Stream-Ziel ist ein eigener Test.

### Auf srv1 angebotene Zwischenfassung `da1d850`

Der Lauf auf srv1 endete am 13. Dezember 2026 um 06:31:18 UTC.
Das per HTTPS gelesene Archiv enthielt dasselbe Manifest und dieselben
drei Live-Dateien wie der Host. Die Thinclient-ISO hatte 1 413 222 400
Bytes mit SHA-256 `2770575ac61b2f4292fa5f956eeb31f1210b43090ba26448cc2a13479d95d4a0`,
das USB-Archiv 1 441 723 006 Bytes mit SHA-256
`172c583da2107e3215a5db635095b3f909ab5a9f1ef9054598837ec6689e02bc`.
Der Client im SquashFS war noch `a91294f11512`.

Auf dem Hetzner-Host lasen die Shell-Skripte die frisch geschriebenen
Sticks um 06:37:10 und 06:40:30 UTC erfolgreich zurück. Zusätzlich
durchliefen die Windows-Skripte unter PowerShell 7 auf Linux die
Dateiauswahl und Vorbereitung des Sticks. Ein FAT32-Testmedium mit
den erzeugten Dateien und dem GRUB-Bootcode bestand die Leseprüfung
um 06:40:52 und 06:41:22 UTC. Der gesonderte DiskPart-Test für
den neuen Stand folgt im nächsten Abschnitt.

| Installationsmedium | Firmware am Stick | Installation beendet | Kaltstart ohne Stick | Desktop erreicht | Version im Manifest |
|---|---|---|---|---|---|
| Linux | UEFI | 07:06:12 | 07:06:25 BIOS | 07:15:07 | 8.3.20 |
| PowerShell 7 und FAT32 | BIOS | 07:06:28 | 07:06:41 UEFI | 07:15:22 | `unknown` |

Beide Zielplatten starteten von `/dev/vda2` mit ext4. Beide Systeme
meldeten sich beim Testmanager an (HTTP 201) und synchronisierten ihre
Gerätedaten (HTTP 200). Der Windows-Pfad bestand die Versionsprüfung
dieser Zwischenfassung nicht. In `/etc/beagle-os/build-info` stand
8.3.20, im Installationsmanifest und im Updater jeweils `unknown`.
Das installierte `install_payload_assets.sh` mit SHA-256-Präfix
`a333aa56d2fa` entsprach exakt `da1d850`. Bei gebündelten Dateien ohne
USB-Manifest fehlte dort die Abfrage der Build-Version. Der bereits
in `26676e2` korrigierte Installer und die Kontrolle mit `--verify-health`
decken diesen Fall ab.

Die Live-Sticks dieser Veröffentlichung starteten mit BIOS (Linux,
07:22:34 UTC) und UEFI (PowerShell 7, 07:23:21 UTC) von `/dev/sda1`.
Beide meldeten 8.3.20 im Build, einen erreichbaren Desktop mit Openbox,
erfolgreiche Registrierung (HTTP 201) und Abgleich (HTTP 200). Die
Installation auf der zweiten Platte und das zugehörige Manifest sind
bei einem Live-Start kein Bestandteil der Prüfung.

### Gemeinsamer Stand für ISO und USB-Skripte auf `main`

Der [Build von `30d619d`](https://github.com/meinzeug/beagle-os/actions/runs/49077193204)
erzeugte Version 8.3.20 mit dem korrigierten Installer, dem neuen
Updater und dem Client `c74c67da3a57`. Der Hetzner-Host validierte den
SHA-256-Wert des vollständigen CI-Archivs (`036cab08e5de…`, 5 309 640 294
Bytes). Die drei extrahierten Live-Dateien der ISO stimmten byteweise
mit dem Verzeichnis `live` überein. GRUB-BIOS, EFI-Loader und dreizehn
Programme und Skripte im SquashFS stimmten mit ihren Referenzen überein.

| Datei oder Medium | SHA-256 |
|---|---|
| Thinclient-ISO, 1 073 700 864 Bytes | `f34d44a64d2bc8d2aa119835ae791eb16c0f483d7cfeab98032aeb3b62cbabd1` |
| Manifest der Live-Dateien | `6832ebf1a9ed6f28ffdee06ecc62839eca79c778223ee1fe34c7ecd40d7ab723` |
| Auf dem Testhost gepacktes USB-Archiv | `04dfe565b58c0f2b4922be70c97a5063a758d279c2a20fcd2c5534beb0d58f25` |
| Windows-VHD, Installation | `ce8802a49c10cdb9b6737280a2be1ffdb59d93d29c3507c543c8e62c78add819` |
| Windows-VHD, Live | `c7edae6ede5222412afb1ee94f09966c315e00131c533621683ab59d39b9d596` |

Neben dem Windows-Test im Hauptlauf erzeugte ein
[isolierter Windows-Lauf](https://github.com/meinzeug/beagle-os/actions/runs/49078564744)
mit Windows PowerShell und DiskPart zwei VHDs. Die beiden
verschlüsselt übertragenen Abbilder bestanden auf Hetzner die Prüfung
der VHD-Prüfsummen, der FAT-Struktur, der Bootdateien und des
jeweiligen Profils. Das Transferarchiv, der Testbranch und der
Entschlüsselungsschlüssel wurden entfernt. Die beiden Linux-Skripte
schrieben je ein simuliertes 8-GiB-Wechselmedium und bestanden den
Lesevergleich nach dem Neuanschluss um 07:07:55 UTC (Live) und
07:09:42 UTC (Installation).

Die ISO wurde auf Hetzner in zwei gesonderten Gästen ohne Netzwerk
installiert. Jeder erhielt ein zweites FAT-Medium mit dem passenden
VM-Profil. Der Neustart erfolgte jeweils in einem neuen QEMU-Prozess
mit der Zielplatte und Netzwerkkarte, ohne ISO oder Profilmedium.

| ISO als | Profil | Firmware | Start UTC | Installation fertig | Erster Start der Platte | Desktop bestätigt | Laufzeit geprüft |
|---|---|---|---|---|---|---|---|
| USB-Massenspeicher | `.sh` | UEFI | 07:23:13 | 07:31:16 | 07:31:25 | 07:38:01 | 07:40:22 |
| DVD | `.ps1` | BIOS | 07:23:34 | 07:31:11 | 07:31:20 | 07:38:50 | 07:40:29 |

Beide Zielplatten lieferten `/dev/vda2` (ext4), Slot `a` und 8.3.20 in
Build, Installationsmanifest und Updater. Der isolierte Manager zählte
zwei Registrierungen (201), sechs Hardwareabgleiche (200) und 14
Aktionsabfragen (200). Xorg, Openbox als `thinclient`, Autologin,
NetBridge, Streaming-Client und Gesundheitstimer liefen. Der Updater
meldete `current` bzw. entsprechend dem zweiten Profil `disabled`.
Ein absichtlich unerreichbarer Sitzungsdienst verursachte jeweils
einen Verbindungshinweis, keinen Laufzeitfehler und keine
Rollback-Empfehlung. Auch die Gastprüfung aus `--verify-health`
bestand in beiden Sitzungen.

Die aus den Skripten erzeugten Installationssticks starteten mit dem
gleichen Stand. Beim Kaltstart wechselte die Firmware. Die Zielplatten
enthielten jeweils mehr als 1,13 GB geschriebene Daten.

| Skript und Werkzeug | Start am Stick | Installation beendet | Platte allein | Desktop erreicht | Versionsprüfung |
|---|---|---|---|---|---|
| Linux Shell | BIOS 07:40:45 | 07:47:03 | UEFI 07:47:10 | 07:53:45 | 8.3.20 um 07:54:13 |
| Windows PowerShell und DiskPart | UEFI 07:41:00 | 07:47:05 | BIOS 07:47:11 | 07:53:50 | 8.3.20 um 07:54:14 |

Beide Gäste starteten von `/dev/vda2` (ext4). Build-Information,
`install-manifest.json` und `update/status.json` enthielten jeweils
8.3.20. Der frühere Windows-Befund `unknown` trat beim neuen Installer
nicht mehr auf. Beide erreichten `current`, Slot `a` ohne ausstehenden
Neustart oder Bestätigung. Sie bestanden `--verify-health` und die
zusätzliche Kontrolle der Zustände für den unerreichbaren Sitzungsdienst.
Im Messfenster bis 07:53:35 UTC kamen zwei Registrierungen mit 201,
vier Hardwareabgleiche und vier Aktionsabfragen mit 200 an.

| Live-Stick | Start direkt vom Stick | Desktop bestätigt | Gastprüfung aus dem Repository |
|---|---|---|---|
| Linux Shell | UEFI 07:54:23 | 08:01:54 | 08:01:57 |
| Windows PowerShell und DiskPart | BIOS 07:54:29 | 08:02:08 | 08:02:04 |

Beide liefen von `/dev/sda1` (FAT32). Nach dem Anlaufen der Dienste
bestanden die Prüfung der Desktop-Sitzung und die Versionskontrolle
auf beiden Live-Systemen. Die ersten frühen Prüfversuche hatten noch
kein positives Ergebnis geliefert. Die lokale Laufzeit meldete mit
8.3.20 einen aktiven Autologin sowie beide Streaming-Programme.
Die Dienstprotokolle enthielten zwei Registrierungen mit 201 und
vier hardwaregebundene Abgleiche mit 200. Der Profilwert für Updates
war unter Linux aktiv, im Windows-Live-Profil deaktiviert. Es gab
keinen Rollback-Vorschlag.

**Gegenprobe mit dem Testprogramm des Repositorys**

Die unveränderten Abbilder dienten ein zweites Mal als Eingabe, jeweils
mit umgekehrter Firmware. Die Prozesse liefen als unprivilegierter
Testbenutzer in getrennten Netzwerk-Namespaces. Beim Installieren
war keine Netzwerkkarte vorhanden. Erst für den Kaltstart erhielt der
Gast eine lokale DHCP-Verbindung. Das Programm prüfte mit
`--verify-health` sowohl die Anmeldung als auch den laufenden Desktop.

| Installationsstick | Firmware am Stick | Installation beendet UTC | Platte allein | Desktop und Laufzeit bestätigt |
|---|---|---|---|---|
| Linux Shell | UEFI | 08:08:21 | BIOS 08:08:27 | 08:15:30 |
| Windows PowerShell und DiskPart | BIOS | 08:08:08 | UEFI 08:08:15 | 08:14:57 |

Den Linux-Live-Stick und den mit Windows PowerShell und DiskPart
geschriebenen Live-Stick prüften wir danach zusätzlich mit
`--usb-controller ehci`. Beide Gäste liefen ohne Zielplatte. Das
Testprogramm bestätigte jeweils die gestartete Firmware, DHCP, Xorg,
Openbox, den Streaming-Client und die Laufzeitprüfung.

| Live-Stick | USB | Firmware | Vollständiger Test beendet UTC |
|---|---|---|---|
| Windows PowerShell und DiskPart | 2.0 | UEFI | 08:22:57 |
| Linux Shell | 2.0 | BIOS | 08:23:36 |

**Andere Zielplatten im Hetzner-Test**

| Stick | Controller und Firmware | Platte | Installation fertig UTC | Kaltstart ohne Stick | Desktop und Laufzeit bestätigt |
|---|---|---|---|---|---|
| Linux Shell | USB 2.0 BIOS | SATA | 08:31:13 | 08:31:19 | 08:38:04 |
| Windows PowerShell und DiskPart | USB 3.0 UEFI | NVMe | 08:29:40 | 08:29:46 | 08:36:16 |

**Veröffentlichte Medien von srv1**

Der Build `30d619d` erreichte um 08:39:03 UTC den Zustand `ok / finalize`.
Alle vier angebotenen Skripte und der über HTTPS abgerufene USB-Download
mit 1.441.705.208 Bytes wurden geprüft. Auf Hetzner stimmten die
ISO-Prüfsumme `43004688a0c71df147441725220d7fbcf760c9e0ea91e614b5edfc95a66a19c5`
und das Manifest der drei Bootdateien mit der Veröffentlichung überein.
Die Linux-Writer schrieben und lasen Live- und Installationsstick um
08:44:10 und 08:46:48 UTC erfolgreich zurück. Die Gegenprobe der
PowerShell-Funktionen auf Linux mit FAT32 endete um 08:47:19 und
08:47:40 UTC. Das war ein separater Lesevergleich. Die weiter oben
protokollierten Windows-Starts verwendeten die mit DiskPart erstellten
VHDs des CI-Builds desselben Commits.

**ISO und separater Profilstick**

Das Testprogramm kann eine unveränderte VM-Datei ohne Ausführung
auf einen zweiten FAT32-Stick kopieren, sie erneut lesen und nach der
Bestätigung der VM-Nummer diesen Stick über QMP entfernen. Für die
DVD-Variante `--iso-medium dvd` verwenden. Beispiel für den isolierten
Test mit einem Wegwerfprofil und einem zuvor geprüften ISO

```bash
sudo systemd-run --collect --wait --pipe --uid="$(id -u)" --gid="$(id -g)" \
  -p PrivateNetwork=yes -p NoNewPrivileges=yes --working-directory="$PWD" \
  /usr/bin/python3 -u scripts/test-thin-client-usb-boot.py iso "$PWD/beagle-os-installer-amd64.iso" \
  --profile-writer "$PWD/pve-thin-client-usb-installer-vm-296.ps1" --iso-medium usb \
  --firmware bios --disk-firmware uefi --disk-bus nvme --offline-install \
  --verify-health --password-file "$HOME/test-password"
```

Auf Hetzner entfernte der Test mit dem ISO aus CI den PS1-Profilstick
um 08:39:39 UTC und den Shell-Profilstick um 08:41:51 UTC. In beiden
Fällen war die VM-Nummer 296 bestätigt und die Netzwerkkarte abwesend.
Die Installation vom Hybrid-USB auf NVMe endete um 08:44:27 UTC,
die von der DVD auf SATA um 08:46:27 UTC. Die Kaltstarts um
08:44:34 und 08:46:34 UTC hatten jeweils nur die neue Zielplatte.
Die Laufzeitprüfung erfolgt getrennt vom Installationsabschluss.
