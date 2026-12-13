# Start und Installation der Server-ISO am 12. Dezember 2026

## Unveränderter Kandidat bis zur ersten Anmeldung

Der Build von Commit `8a1c499fa9afa6774a801dd169087f968f0ac050`
erzeugte den Kandidaten 8.3.21. Die unveränderte Datei aus dem CI-Artefakt
hat SHA-256 `de0380209b89669a22ddbd3d6cf06e46ee2e9b2fa0fa5086c8f7b117da26cec9`.
Ein unabhängiger Prüflauf installierte sie in einer UEFI-VM auf einer leeren
48-GiB-Platte. Ein separates schreibgeschütztes Medium enthielt die Antworten
für den Installer. Nach dessen automatischem Neustart startete die VM allein
von der installierten Platte. [ISO-Build](https://github.com/meinzeug/beagle-os/actions/runs/48996942576) · [Erstboot-Abnahme](https://github.com/meinzeug/beagle-os/actions/runs/48997958580)

Chrome legte den Administrator an, meldete ihn an und lud die Systemübersicht
mit einem Knoten und leerem VM-Inventar. Die vier authentifizierten Endpunkte
`/auth/me`, `/health`, `/vms` und `/virtualization/overview` antworteten mit
HTTP 200. Der Browser zeigte die installierte Version 8.3.21.
[Screenshot nach der Anmeldung](evidence/r1-clean-install/2026-12-12/first-login.png)

Die öffentliche Stable-ISO 8.3.19 war weiterhin das zuvor geprüfte Artefakt
mit fehlendem Firmware-Bootkatalog. Der Prüflauf veröffentlichte keinen neuen
Stable-Tag. Für spätere Builds prüft der Workflow „Verify a built server ISO“
das exakte ISO eines angegebenen `build-iso`-Laufs auf `main`.


## Veröffentlichter Stand

Die am 12. Dezember von `https://beagle-os.com/beagle-updates/` geladene Datei
`beagle-os-server-installer-amd64.iso` hatte die im öffentlichen `SHA256SUMS`
angegebene SHA-256-Prüfsumme
`ebdf6964432b947d1bea7e6755f5a1fb19ace4e3a4816ffa2db30909db5d80de`.
OVMF übersprang die virtuelle DVD. `xorriso -report_el_torito plain -report_system_area plain`
fand weder einen Bootkatalog noch einen Systembereich. Eine erfolgreiche
Prüfsummenprüfung allein erkannte diesen Fehler nicht.

## Firmware-Abnahme

Der Reparaturtest verwendete den Kernel, die Initramfs und das Live-Dateisystem
des veröffentlichten Mediums. Das Skript `scripts/assemble-server-installer-iso.sh`
ergänzte den Bootloader und das Beagle-Startmenü. Die SHA-256-Prüfsumme dieses
lokalen Prüfmusters war `11fcae38323c7b9ed11933624129885496c345cdb1d221adfb39383180e9b6ad`.

| Firmware | Medium | Beobachtung |
| --- | --- | --- |
| SeaBIOS | DVD | Installer ausführbar, Live-Dateisystem eingehängt |
| SeaBIOS | USB-Massenspeicher | Installer ausführbar, Live-Dateisystem eingehängt |
| OVMF (x86-64) | DVD | Installer ausführbar, Live-Dateisystem eingehängt |
| OVMF (x86-64) | USB-Massenspeicher | Installer ausführbar, Live-Dateisystem eingehängt |

Alle vier Starts gelangen in einer eigenen KVM-Testmaschine auf `srv1`.
Ein zweiter Durchlauf mit dem folgenden Befehl bestand auf einem separaten
Rechner. Der Test benötigt QEMU, SeaBIOS und OVMF. Jede Instanz erhält nur das
schreibgeschützte Installationsmedium. Das Skript prüft einen Befehl im
Gast nach dem automatischen seriellen Login.

```bash
python3 scripts/test-server-iso-boot.py /pfad/zur/beagle-os-server-installer-amd64.iso
```

Der vollständige CI-Neubau aus Commit `ed888bc` bestand dieselben vier
Firmware-Starts im Job „Build live-build ISO“. Das CI-Artefakt
`beagle-server-installer-8.3.21` enthielt eine AMD64-ISO mit SHA-256
`d0c8288e55cefddf8be08a8764791b55de244d4c4a3e7cb6dbe78b5685200cd8`.
Die Bezeichnung stammt aus der Versionsauflösung des Build-Workflows. Dieses
Artefakt wurde als Testbuild erzeugt. [CI-Lauf](https://github.com/meinzeug/beagle-os/actions/runs/48973068047)

## Installation mit dem dokumentierten Adminnamen

Nach dem Firmwarestart lief die Installation auf einer leeren virtuellen
48-GiB-Platte bis zur Einrichtung des Benutzers. Debian Trixie enthält bereits
die Gruppe `operator`. Beim Seed mit `admin_username: operator` versuchte
`useradd`, eine gleichnamige Gruppe anzulegen und beendete die Installation
mit Status 9. Der Installer verwendet bei solch einer Namenskollision die
primäre Gruppe `users` und gewährt dem neuen Konto die vorgesehene
`sudo`-Mitgliedschaft. Für Namen ohne Gruppenkollision gilt weiterhin die
Debian-Vorgabe für Benutzergruppen.

Der zweite Start auf leerer Platte erreichte die Installation des Host-Stacks.
Bash brach dort beim Erzeugen der Cluster-Beitrittsumgebung mit
`bad substitution: no closing '}'` ab. Auch der Einzelhostpfad war betroffen.
Der Installer übergibt die Seed-Werte nun als Umgebungsvariablen an den
Chroot. Ein Ausführungstest prüft den Wertetransport bis in einen Kindprozess,
einschließlich Leerzeichen, Apostroph und Dollarzeichen.

Der dritte Durchlauf installierte den Host-Stack und startete selbstständig
neu. Ohne Installationsmedium bootete die virtuelle Platte über UEFI. Bei
Netzwerkmodus DHCP blieb die Ethernet-Schnittstelle zunächst ohne Adresse.
Das Journal von ifupdown2 meldete, dass der Aufruf von `/sbin/dhclient` für
`ens3` fehlschlug. Der Installer fordert nun auf DHCP-Systemen das Debian-Paket
`isc-dhcp-client` an. Ein Ausführungstest deckt DHCP und statische Adressierung ab.

Zur Gegenprobe wurde das Paket auf dem isolierten Testgast installiert.
Nach einem weiteren Plattenstart erhielt `ens3` die Lease `10.0.2.15/24`.
Der Zugriff über SSH und HTTPS gelang. Das Root-Dateisystem lag auf
`/dev/vda3`, die EFI-Partition auf `/dev/vda2`. Networking, nginx und
libvirt waren aktiv. Die Ersteinrichtung im Browser legte den Administrator
an. Die API bestätigte Anmeldung, VM-Inventar und Virtualisierungsübersicht
mit HTTP 200. Dieser Durchlauf benötigte die nachträgliche Paketinstallation.

Beim ersten Artefaktaufbau lief der Refresh-Dienst mit `UMask=0077`.
Dadurch war das neue Download-Verzeichnis nur für root zugänglich.
Der Health-Endpunkt lieferte HTTP 500, während das VM-Inventar erreichbar
blieb. Der Refresh legt die öffentliche Verzeichnisebene jetzt mit Modus
0755 an und repariert sie auch bei vorhandener Statusdatei. Kann die API
ihre optionalen Katalogdateien nicht prüfen, enthält die Health-Antwort
eine Warnung. Auf dem Testgast konnten nginx und der Control-Plane-Benutzer
die Statusdatei nach der Korrektur lesen. Die angemeldeten Aufrufe von
Health, Inventar und Virtualisierungsübersicht lieferten jeweils HTTP 200.

## Wiederholung mit einem neuen Abbild

Der manuelle Lauf von `build-iso.yml` bietet für das Ziel `iso` die Option
`verify_server_install`. Derselbe Test lässt sich auf einem Linux-Rechner
mit QEMU, OVMF, xorriso und Internetzugang ausführen.

```sh
python3 scripts/test-server-iso-install.py dist/iso/beagle-os-server-installer-amd64.iso
```

Der Test erstellt eine leere temporäre QCOW2-Disk und ein separates
schreibgeschütztes Seed-Medium. Nach der automatischen Installation
startet er die Maschine ohne beide CDs. Er prüft das Dashboard, die
Erstanlage eines Administrators, den Login sowie die authentifizierten
Endpunkte für Health, Inventar und Virtualisierung. Die HTTPS-Freigabe
bindet an Loopback. Zugangsdaten und VM-Dateien existieren nur für den Test.

## Unterbrochene Ubuntu-Gastinstallation

Auf dem neu installierten Testhost ließ sich VM 298 in Chrome löschen und unter
derselben ID neu anlegen. Der Medienjob meldete HTTP 202. Nach der
Statusabfrage und dem erneuten Extrahieren der Initramfs antwortete die
VM-Erstellung mit HTTP 201. Die neue Libvirt-UUID unterschied sich vom
gelöschten Gast.

Der Testhost reagierte während der Ubuntu-Installation nicht mehr auf SSH,
Konsole oder ACPI. Beim nächsten Start wertete ein lesender Inventaraufruf
den ausgeschalteten Gast als fertig installierten Gast. Er entfernte
Installations- und Seed-CD und startete die leere Systemdisk. Sie hatte
197.120 Byte qcow2-Metadaten und keinen geschriebenen Datenblock des Gasts.
Für den Stillstand des Testhosts konnte das Journal keine Ursache belegen.

Ein Statusabruf belässt eine unbestätigte Installation jetzt in
`autoinstall`. Ein ausgeschalteter Gast erhält einen entsprechenden
Hinweis. Der reguläre Übergang zu `firstboot` erfordert die Bestätigung
des Installers. Schlägt die Übermittlung aus der Live- und der
Zielumgebung nach allen Versuchen fehl, meldet der Installer einen Fehler.

Der Gegenversuch mit VM 299 unterbrach die Installation durch Ausschalten.
Drei nachfolgende Status- und Inventarabfragen beließen die VM in
`autoinstall` und im Libvirt-Zustand `shut off`. Installations-ISO und
Seed-CD waren weiterhin eingehängt. Dieselbe UUID ließ sich anschließend
wieder mit beiden Medien starten.

Beim nächsten Start mit derselben UUID erhielt VM 299 eine DHCP-Adresse.
Subiquity schloss die Partitionierung ab. Die Konsole zeigte Curtin beim
Entpacken des Ubuntu-Abbilds auf die Zielplatte. Vor dem angeforderten
ACPI-Shutdown zählte libvirt 1.251.310.592 geschriebene Byte am Gastlaufwerk.
Die API meldete zu diesem Zeitpunkt weiterhin `installing/autoinstall`.
Erstboot, Rückmeldung des Ubuntu-Installers und Desktop dieses neuen Gastes
bleiben offen. Die oben dokumentierte Anmeldung am Beagle-Host lief in
einer separaten Prüfung.

## Wiederholung mit einer frischen Serverinstallation und verschachteltem KVM

Die unveränderte Server-ISO aus [Lauf 49003444010](https://github.com/meinzeug/beagle-os/actions/runs/49003444010)
hatte SHA-256 `6559769a4c64a3382529b4ac6fe64394007cbe1ff202d1b4f6edb23577317bb4`.
Das Testsystem hatte UEFI, vier virtuelle CPUs, 8 GiB RAM, eine leere
112-GiB-Platte und ein separates schreibgeschütztes Antwortmedium.
Die Plattenseriennummer `BEAGLELABHOST` begrenzte den Installationslauf auf
den Testgast. Wegen langer Wartezeiten auf die Platten wurden die
Schreibbarrieren des ext4-Testdateisystems vorübergehend abgeschaltet,
einmal am Installationsziel und einmal im gestarteten Testhost. Die Einstellung
bestand nur bis zum nächsten Aushängen. Diese Messung prüft keine
Ausfallsicherheit bei Stromverlust.

Die Installation von `fd47d7f` endete am 12. Dezember um 19:15 UTC. Nach dem
Neustart ohne Installationsmedien erhielt der Host per DHCP eine Adresse.
Chrome schloss die Erstanmeldung um 19:18 UTC ab. Die Gesundheitsprüfung,
das VM-Inventar und die Virtualisierungsübersicht antworteten mit HTTP 200.
Der lokale Speicherpool und das Netzwerk `beagle` waren aktiv.

### Erneuter Aufbau von VM 299

Beim ersten Versuch meldete Curtin einen SHA-256-Fehler für das Ubuntu-Paket
`linux-firmware-marvell-prestera`. Die VM lief für die Fehlerdiagnose weiter,
während das Dashboard noch „Installation läuft“ anzeigte. Die Anpassungen
an der Installationsvorlage und der Fehleranzeige wurden auf dem getrennten
Testhost und mit den lokalen Webdateien im Testbrowser geprüft. Sie waren
beim ursprünglichen ISO-Build noch nicht enthalten.

Chrome zeigte jetzt gleichzeitig den Betriebszustand „Läuft“ und den Hinweis
auf das abgelehnte Paket. Das Löschen über die Weboberfläche endete nach
14,7 Sekunden mit HTTP 200. Die Vorbereitung der neuen Installation lieferte
HTTP 202. Bei der ersten Abfrage des Auftrags simulierte der Testbrowser
einmalig HTTP 503. Das Dashboard fragte denselben Auftrag erneut ab.
Die VM-Erstellung lieferte nach 95,3 Sekunden HTTP 201. Libvirt vergab für
die wiederverwendete VM-ID eine neue UUID. Der Installer bezog eine
DHCP-Adresse und begann die Partitionierung mit der geänderten APT-Vorlage.

Für den weiteren Lauf erhielt die Labordisk zwei temporäre QCOW2-Dateien
für neue Schreibzugriffe. Die erste lag im Arbeitsspeicher, die zweite
ab 21:53 UTC auf der Platte. Die Begrenzung der Schreibbandbreite galt
dem Testhost. Die Installation lief während des Wechsels weiter.

Um 21:33 UTC öffnete Chrome die Konsole von VM 299 über das Dashboard.
Der Zugriff auf noVNC lieferte HTTP 200. Der WebSocket verband sich und
der Browser zeigte die Ubuntu-Installation auf 1280 × 800 Pixeln.
Um 21:35 UTC meldete die API `installing/firstboot`. Libvirt führte nur
noch die Zielplatte. Der Gast bezog eine DHCP-Adresse und erlaubte die
SSH-Anmeldung mit dem bei der Erstellung gewählten verwalteten Konto.
Dieses Konto gehörte keiner Administratorgruppe an.

### Paketlisten beim ersten Start

Der erste Start erreichte die Paketinstallation, scheiterte aber bei
`apt-get update`. Der Fehler erschien im Dashboard als `failed/firstboot`.
Das Gastjournal und die schreibgeschützt eingehängte Systemplatte zeigten
sechs leere Indexdateien für Ubuntu 24.04, darunter `noble_InRelease`.
Die Datei hatte den Zeitstempel der vollständigen Fassung im Archiv.
Der direkte Abruf lieferte 255.850 Byte mit gültiger Ubuntu-Signatur.

Nur leere Dateien zu entfernen reichte nicht aus. APT verwendete auch
eine gekürzte Kopie des Universe-Indexes mit 54.525.952 statt 73.379.142
Byte. Die Prüfsumme stimmte laut Journal bei `store:` nicht überein.
Die neue Erststartvorlage räumt daher bei leeren Indizes oder fehlender
Release-Datei die zusammengehörigen Dateien dieser Paketquelle und
Suite unter der APT-Sperre auf. Der anschließende Aufruf mit
`--error-on=any` verlangt eine erfolgreiche Aktualisierung. Paket- und
Signaturprüfung bleiben aktiv.

Für die Wiederholung wurde ausschließlich das Erststartskript im
abgeschalteten Gast aktualisiert. Vor dem erneuten Start waren das
Dateisystem ausgehängt, die zugehörige LVM-Gruppe deaktiviert und das
temporäre NBD-Gerät getrennt. Die QCOW2-Prüfung bestand. Nach dem Start
um 21:51 UTC lag die vollständige signierte Release-Datei vor. Um
21:59 UTC entpackte `dpkg` die geladenen Pakete. Dieser Reparaturtest
verwendete dieselbe VM und dieselbe Platte wie der fehlgeschlagene Versuch.

### Gesundheitsprüfung und Beobachtung eines Wiederholungsversuchs

Der eigene Medienbau der Neuinstallation endete um 22:17 UTC mit dem
Status `ok`. Der ursprüngliche Hostcheck meldete zwei Fehler für den
öffentlichen Ersatzdownload von 8.3.21. Die öffentliche Version existierte
zu diesem Zeitpunkt noch nicht. Der Host lieferte seine eigenen Dateien
über HTTPS. Die Fassung aus `e469d93` bestand hier alle 40 Prüfungen und
meldete zwei Warnungen für den Ersatzdownload. Auf srv1 bestanden auch
die 43 Prüfungen mit `--require-public-mirror`. Die lokale Prüfung umfasste
die Prüfsummen von ISO, USB-Paket und allen vier Skripten sowie den
Vergleich der Live-Manifeste. Die erweiterte Prüfung liest zusätzlich
Kernel, Initramfs und SquashFS einzeln zurück.
Ein Host, der den Ersatzdownload benötigt, muss ihn weiterhin erreichen.

Für den verschachtelten Test lagen zwei temporäre QCOW2-Schichten auf
einem RAM-Dateisystem. Um 22:20 UTC wechselten die Schreibzugriffe
wieder auf die Testplatte. Die Schichten belegten zu diesem Zeitpunkt
10.700 und 6.894 MiB. Die Speicherbegrenzung des Testprozesses lag bei
27 GiB. VM 100 blieb eingeschaltet.

Im Gast waren Kernel, Gastagent und Kameratreiber installiert. Beim
Einrichten der Anwendungen zeigte das Dashboard weiterhin den zuvor
gespeicherten Fehler. Für den Test wurden der Callback-Handler und die
Zustandsauswertung im Testhost aktualisiert. Der laufende Gast hatte noch
das zuvor erzeugte Skript. Deshalb wurde die neue Meldefunktion während
des nachgewiesenen APT-Laufs für LibreOffice und Thunderbird einmal über
den Gastagenten aufgerufen. Die Probe nutzte den öffentlichen Schlüssel
des Testmanagers. Das war eine gezielte Wiederholung dieses Schritts.

Die erste Probe lieferte HTTP 400, weil der HTTP-Handler den JSON-Text
nur bei Fehlermeldungen einlas. Nach der Korrektur bestätigte der Manager
um 22:36 UTC den Schritt `apps` mit HTTP 200. Chrome zeigte
„Anwendungen installieren“ in Übersicht und VM-Detailansicht und blendete
den alten Fehler aus. Der Browser lud die geänderten Dashboard-Dateien aus
dem lokalen Checkout. Die API lief auf dem verschachtelten Testhost.

Der installierte Proxy verwendete `/etc/beagle/tls/beagle-proxy.crt`,
während der Manager zunächst nur nach `/etc/beagle/manager-ssl.pem`
suchte. Der Manager berücksichtigt jetzt die Proxy-Konfiguration.
Eine ausdrücklich konfigurierte `BEAGLE_MANAGER_CERT_FILE` hat Vorrang.
Der Vergleich von srv1 über HTTPS mit dem durch den Dienstbenutzer
gelesenen Proxy-Zertifikat ergab denselben öffentlichen Schlüssel.

### Nutzbarer Speicher im Gast

VM 299 erhielt eine virtuelle Platte mit 40 GiB. Nach den Bootpartitionen
blieben 37.832 MiB in der Volume Group. Davon waren 18.916 MiB für
das Root-Dateisystem reserviert. Die anderen 18.916 MiB waren ungenutzt.
Um 22:58 UTC meldete das Dateisystem nur noch 3,6 GiB freien Platz.

Im isolierten Testgast wurden zuerst UUID, virtuelle Platte, einziges
Physical Volume und logisches Volume geprüft. Danach wurden das logische
Volume und das eingehängte ext4-Dateisystem auf den verfügbaren Platz
erweitert. Die Kontrolle um 22:59 UTC ergab 37 GiB und 21 GiB freien
Platz. Die laufende Ersteinrichtung setzte die Paketinstallation fort.

Seit `5caa80d` setzt die Vorlage für neue Desktops die von
[Subiquity unterstützte LVM-Option `sizing-policy: all`](https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html#storage).
Die Tests prüfen den gerenderten Installationsauftrag für beide
Berechtigungsstufen. Die Erweiterung im laufenden Gast und die Prüfung
der Vorlage sind getrennte Nachweise. Bestehende Desktops behalten ihre
bisherige Aufteilung.

### Erster Desktop, Abschlussmeldung und Neustart von VM 299

Nach der Paketinstallation blieb der Dienst für den ersten Start vor
`multi-user.target` stehen. Der Aufruf von `systemctl enable --now` wartete
auf den Streaming-Server. Dessen Abhängigkeit von `graphical.target` setzte
den Abschluss von `multi-user.target` voraus. Im Gast lagen vier gleichzeitig
offene Aufträge vor.

| Auftrag | Beobachtung um 23:13 UTC |
|---|---|
| beagle-ubuntu-firstboot.service | Start läuft, der Aufruf von systemctl wartet |
| beagle-stream-server.service | Wartet auf graphical.target |
| graphical.target | Wartet auf multi-user.target |
| multi-user.target | Wartet auf die Ersteinrichtung |

Um 23:14:08 UTC entfernten wir in der Test-VM die Abhängigkeit des
Streaming-Servers von `graphical.target` und luden die Dienstdefinitionen
neu. Derselbe Startauftrag wechselte sofort in die Vorprüfung. Zehn Sekunden
später lief der Server. Beim Warten auf die Ports trat ein zweiter Fehler auf.
Bash setzte die Sondervariable `_` auf das letzte Befehlsargument. Die
Arithmetik der Wiederholung brach mit der Meldung „beagle ist nicht gesetzt“
ab. Der automatische Wiederholungsversuch der älteren Vorlage erreichte die
Ports rechtzeitig und schloss die Einrichtung ab.

Seit `f07a296` warten beide Vorlagen auf den Display-Manager sowie die
konkreten X11- und Audio-Prüfungen. Ein eigener Zähler steuert die
Wiederholungen. Ein ausführbarer Bash-Test simuliert zwei Anfragen an
einen inaktiven Dienst und anschließend geschlossene Ports. Die Reparatur
erfolgt nach 30 Prüfungen. Die 31. Prüfung findet den offenen API-Port.

| Nachweis | Ergebnis |
|---|---|
| Protokoll des HTTPS-Proxys auf dem Testhost | Ein POST auf `/complete?restart=0` um 23:16:12 UTC, HTTP 200 |
| Zeitstempel im Gast | `ubuntu-firstboot.done` und `ubuntu-firstboot-callback.done` um 23:16:13 UTC |
| API des Hosts | VM läuft, Provisionierung abgeschlossen, Fehlerfeld leer |
| Automatischer Neustart | Wechsel von Kernel 6.8.0-100 auf 6.8.0-155, Anmeldung als `beagle` auf X11 |
| Dienste nach dem Neustart | Streaming-Server, x11vnc, PipeWire, NetBridge, USB, Kamera und Mikrofonbrücke aktiv |
| Eingabe über das Webdashboard | Chrome öffnete noVNC aus der VM-Karte. Über die Tastatur startete die Suche nach KCalc. Ein Mausklick öffnete den Rechner. Die Eingabe von 299 + 1 ergab 300. |

[Bildschirmnachweis der Bedienung](evidence/r1-clean-install/2026-12-12/desktop-299.png)

Der Desktop erreichte 1920 × 1080 Pixel. Chrome skalierte die Anzeige
für die Aufnahme. Während der Einrichtung zeigte dieselbe Konsole
zeitweise nur eine leere Fläche. Eine erfolgreiche WebSocket-Verbindung
allein genügt deshalb nicht für die Desktop-Abnahme. Dieser Lauf belegt die
Wiederherstellung des Testgasts mit Eingriffen. Für eine durchgängige
Neuinstallation aus der korrigierten Vorlage ist ein weiterer Lauf nötig.

## Wiederanlauf der korrigierten Ersteinrichtung

Auf VM 299 lief die Ersteinrichtung mit den Korrekturen aus `f07a296`
erneut. Die Testumgebung verwendete die bereits installierten Pakete und die
ursprüngliche VM-Konfiguration. Vor dem Neustart wurden nur im Testgast die
Abschlussdateien gesichert und zurückgesetzt.

* Der zuerst gestartete Dienst konnte den Streaming-Server aktivieren,
  während die Systemziele für den Mehrbenutzerbetrieb und die grafische
  Oberfläche noch warteten. Die Portprüfung benutzte einen eigenen Zähler.
* Der Testhost bestätigte sechs Fortschrittsmeldungen und um 23:34:02 UTC
  genau einen Abschluss mit HTTP 200. Zwei Sekunden später waren die drei
  Dateien für Abschluss, bestätigten Callback und Neustart vorhanden.
* Der Gast startete selbstständig neu. Um 23:36 UTC lief der Streaming-Server
  ohne Dienstneustarts. Chrome zeigte den Plasma-Desktop über noVNC erneut
  mit 1920 × 1080 Pixeln an. Der authentifizierte Abruf des App-Katalogs auf
  dem Gast lieferte HTTP 200 und den Eintrag `Desktop`.

## VM-Lebenszyklus und Snapshots auf dem isolierten Testhost

Die API-Tests liefen ausschließlich im frisch installierten Labor. VM 299
blieb währenddessen aktiv. Der [Testablauf](../../tests/e2e/README.md)
verwendete eine eigene kurzlebige VM 300. Weder der Name des Hosts noch
eine feste VM-Nummer bestimmen, welche Maschine der Test löschen darf.

1. Ohne ersten Start enthielt der Provider bereits einen Inventareintrag.
   Es gab jedoch noch keine Libvirt-Domäne und keine virtuelle Platte. Der
   Provider meldete fälschlich einen erfolgreichen Snapshot. Die neue
   Prüfung meldet in diesem Fall einen fehlgeschlagenen Job. Der Test
   erzeugt die Platte durch einen echten Start und stoppt die VM wieder.
2. Die API verwarf den Namen im optionalen JSON-Body des Snapshot-Auftrags.
   Beide Anfragen eines Tages konnten dadurch denselben Auftrag erhalten.
   Die korrigierte API übernimmt den Namen und verwendet ihn auch beim
   Abgleich wiederholter Anfragen. Der Provider speichert einen
   Wiederherstellungspunkt erst nach Erfolg.
3. Die erste Löschung der gestoppten VM mit Snapshot scheiterte mit HTTP 400.
   Das anschließende Entfernen der Domäne samt Snapshot-Metadaten lieferte
   um 23:52 UTC HTTP 200. Die zugehörige Platte und die persönliche
   Installations-ISO verschwanden. Die gemeinsame Ubuntu-ISO blieb mit
   derselben Inode-Nummer und 3 407 020 032 Bytes erhalten.
4. Eine erneute Anlage, Start, Stopp, Snapshot und Löschung bestanden mit
   allen neun Live-Tests. Bei einer zusätzlichen Anlage um 23:55 UTC zeigten
   sowohl `virsh snapshot-list` als auch `qemu-img snapshot -l` beide
   angeforderten Namen. Ein DELETE auf den zweiten Snapshot lieferte
   HTTP 200. Beide Werkzeuge zeigten nur noch den ersten. Bislang entfernte
   der Provider lediglich die Libvirt-Metadaten. Nach dem Löschen der VM
   um 23:56 UTC blieben weder Testplatten noch Snapshot-XML zurück.

## Wiederholung auf leerer Platte am 13. Dezember

Der Lauf [49042991100](https://github.com/meinzeug/beagle-os/actions/runs/49042991100)
lieferte für `8dd4ec4` die Server-ISO mit 761 137 152 Bytes und SHA-256
`5a5bcbe5d1641a8a11037a2b53c3a85711009031bd069263cd0c88c6420160ae`.
Die unveränderte ISO startete auf einer neuen virtuellen UEFI-Maschine
mit vier CPUs, 9 GiB RAM und einer leeren, dynamisch belegten Platte
von 112 GiB. Ein getrenntes, schreibgeschütztes Seed-Medium lieferte die
Testkonfiguration. Der Test verwendete verschachteltes KVM und
`cache=unsafe` auf der wegwerfbaren Testplatte. Er belegt keinen Schutz
gegen Stromausfall.

| Zeit in UTC | Beobachtung |
|---|---|
| 00:17:57 | Installer akzeptiert den Seed nach Prüfung der Gerätekennung |
| 00:28:11 | Neustart allein von der installierten Platte |
| 00:29:10 | Erste Anmeldung und Onboarding in Chrome erfolgreich |
| 00:29 bis 00:36 | Chrome fordert das Ubuntu-Medium mit HTTP 202 an. Genau ein Erstellungsaufruf für VM 299 liefert HTTP 201. Die VM läuft mit 4 GiB und zwei CPUs. |
| 01:00:33 | Cloud-init beginnt die letzte Phase im Gast. Auf der Konsole startet der Dienst für die Ubuntu-Ersteinrichtung. |

Während der Host die 3 405 469 696 Bytes große Ubuntu-ISO kopierte und
bearbeitete, brach der Browser mehrere Statusabfragen ab. Nginx
protokollierte HTTP 499. Nach der Kopie folgte um 00:35:47 UTC HTTP 200.
Das Dashboard nahm die Abfrage desselben Auftrags wieder auf.

Ein separater Test auf dem frischen Host verglich den alten und den
korrigierten Job-Handler mit je einer privaten Statusdatei. Eine echte
exklusive Dateisperre verzögerte das Speichern. Der alte Handler gab
die Antwort erst nach Freigabe der Sperre nach zwei Sekunden zurück.
Mit `8c2e6ab` konnte der Eigentümer den Fortschritt schon während der
Sperre lesen. Ein anderer Testnutzer erhielt in beiden Varianten HTTP 403.
Der abgeschlossene Auftrag blieb nach dem Neuladen erhalten. Der Versuch
prüft die Sperre im Handler, die Laufzeit des gesamten HTTPS-Aufrufs
unter hoher Plattenlast bleibt davon abhängig, welche anderen Dienste
ebenfalls auf die Platte warten.

### Ersteinrichtung ohne Eingriff und Kontrolle nach dem Neustart

Die unveränderte VM 299 auf diesem zweiten Host meldete alle sechs
Fortschrittsstufen und den Abschluss selbstständig. Die Uhrzeiten gelten
für den 13. Dezember 2026 in UTC.

| Zeit | Beobachtung |
|---|---|
| 01:01:21, 01:02:12, 01:12:25, 01:19:18, 01:53:37, 02:00:19 | Der Manager quittierte jede Fortschrittsmeldung mit HTTP 200. |
| 02:00:28 | Der Abschluss wurde mit HTTP 200 angenommen. `ubuntu-firstboot.done` wurde erstellt. |
| 02:00:29 | `ubuntu-firstboot-callback.done` wurde erstellt. |
| 02:00:47 bis 02:02:35 | Das Journal zeigt das Ende des ersten und den Beginn des nächsten Starts. Der Gast startete selbstständig neu. |
| Nach der Anmeldung | Plasma auf X11, Streaming-Server, dessen Überwachungsdienst und NetBridge liefen. |

Der Hostcheck meldete 40 erfolgreiche Prüfungen und zwei Warnungen
zu den noch nicht veröffentlichten Ersatzdownloads. Alle neun
Integrationstests gegen die laufende API bestanden in 15,96 Sekunden.
Die gesondert angelegte VM 300 wurde mitsamt dem Testsnapshot entfernt.
Die Bestandskontrolle zeigte anschließend ausschließlich die laufende
VM 299.

Der erfolgreiche Abschluss allein reichte für die Desktopabnahme nicht
aus. Erst nach diesem unveränderten Durchlauf wurden die folgenden
Befunde im isolierten Gast untersucht und dort einzeln korrigiert.

* Plasma konnte in `~/.local/share` keine Benutzerdaten schreiben.
  Der Ordner gehörte root. Die Ersteinrichtung legt ihn jetzt ausdrücklich
  für den Desktopbenutzer an. Danach funktionierte die Sitzungsmigration.
* Eine fehlende CA für das selbst signierte Zertifikat verhinderte
  Aktionsabruf und Versionsprüfung trotz hinterlegtem Schlüsselabdruck.
  Die Ausnahme greift nur mit expliziter Freigabe und passendem
  Schlüsselabdruck. Ein lokaler HTTPS-Test mit falschem Schlüssel
  lieferte curl-Fehler 90. Ohne Freigabe oder ohne hinterlegten Schlüssel
  blieb die Zertifikatsprüfung aktiv und lieferte Fehler 60.
* Der Audiotimer konnte vor der ersten Anmeldung fehlschlagen. Bei
  fehlender Audiositzung beendet er den Versuch ohne Fehler. Bei der
  nächsten Ausführung hat das weitergeleitete Mikrofon Vorrang.
* Zwei abgebrochene Snap-Downloads blieben trotz anschließend erfolgreicher
  Paketinstallation unbemerkt. Thunderbird beendete sich mit Status 3.
  Nach dem Nachladen von `gnome-46-2404` und `mesa-2404` waren alle
  fünf benötigten Verbindungen vorhanden. Thunderbird 162.0 startete
  unter dem normalen Desktopbenutzer.

Chrome öffnete die noVNC-Konsole über die VM-Karte im Dashboard.
Der virtuelle Monitor hatte 1920 × 1080 Pixel. Der Test startete KCalc
per Tastatur und klickte mit der Maus `299 + 1 =` an. Der
[Rechner zeigte 300 an](evidence/r1-clean-install/2026-12-13/rechner-299.png).
Anschließend öffnete sich der
[Einrichtungsdialog von Thunderbird](evidence/r1-clean-install/2026-12-13/mail-299.png).
Es wurden keine E-Mail-Zugangsdaten eingegeben.

Die Änderungen aus `4d1bce6` umfassen zusätzlich die Serialisierung
gleichzeitiger Statusänderungen durch den Desktop und die beiden
Gasttimer. Die Tests reproduzierten vorher sowohl den Verlust von
Statusfeldern als auch das Überschreiben des letzten Paketfehlers bei
einer fehlgeschlagenen Aktionsabfrage. Danach bestanden alle 187
betroffenen Tests.

### Wiederholung auf einer zweiten, leeren Desktopplatte

Am 13. Dezember wurden auf demselben isolierten Testhost die drei
Provisionierungsdateien aus `4d1bce6` nach einem Prüfsummenvergleich
eingespielt. VM 299 blieb ausgeschaltet. Über Chrome entstand um 02:31 UTC
die neue VM 301 mit zwei virtuellen CPUs, 4 GiB RAM und 40 GiB Platte.
Die Medienvorbereitung lieferte HTTP 202 und das Anlegen der VM HTTP 201.
Das Ubuntu-Abbild war bereits im Cache. Das ist eine frische
Desktopinstallation auf dem zuvor installierten Testhost.

Der Manager meldete um 03:38 UTC den Abschluss. Nach dem Neustart zeigten
System- und Benutzerinstanz von systemd keine fehlgeschlagenen Dienste.
`~/.local/share` gehörte dem Desktopbenutzer. Streaming-Server, Mikrofonbrücke,
USB-Attach und NetBridge liefen. Thunderbird hatte die benötigten Snap-
Verbindungen einschließlich GTK und Mesa. Das Profil und die Pakete
mussten in diesem Gast vor dem Anwendungstest nicht repariert werden.

* In der noVNC-Konsole zeigte [KCalc das Ergebnis 301](evidence/r1-clean-install/2026-12-13/rechner-301.png)
  nach der Eingabe `300 + 1 =`. Anschließend erschien die
  [Einrichtung von Thunderbird](evidence/r1-clean-install/2026-12-13/mail-301.png).
  Die Bilder zeigen ausschließlich den Testdesktop.
* Mit zwei VM-Karten verdeckte die benachbarte Karte einen Teil des
  Konsolenmenüs. Nach `e0d6bfc` erreichte Chrome beide Untermenüs in
  Listen- und Kachelansicht bei hellem und dunklem Design. Beim
  Konsolentest wurde das korrigierte CSS gezielt im Testbrowser geladen.
* Der erste Aufruf von KRunner überschritt unter hoher Plattenlast um
  03:51:11 UTC die fünf Sekunden der Plasma-Unit. Der nächste Aufruf
  gelang. `daa2dd7` erhöht ausschließlich die Startfrist auf 30 Sekunden.
  Nach Einspielen der Unit-Ergänzung in VM 301 bestätigte systemd um
  04:36:06 UTC die neuen 30 Sekunden, die bisherigen fünf Sekunden zum
  Beenden und einen erfolgreichen Dienstneustart.

### Anmeldung des Streaming-Dienstes und Paketwechsel

Die Statusprüfung des Gast-Updaters war bereits erfolgreich. Der separate
Streaming-Dienst konnte seine Richtlinie vom privaten Manager weiterhin
nicht lesen. Das Zertifikat enthielt den Labornamen und die Loopback-Adresse.
Die konfigurierte Adresse des Managers war eine andere IP. Der mit dem
Installationsprofil ausgelieferte öffentliche Schlüssel stimmte. Ein
Kontrollabruf mit diesem Schlüssel lieferte HTTP 200 einschließlich der
Richtlinie. `b34ff56` übergibt den Schlüssel auch an den Streaming-Dienst.

Der Pakettest in VM 301 zeigte eine zweite, unabhängige Ursache. APT sah
zwei verschiedene Binärdateien unter derselben Debian-Version
`sunshine 0.1.0` und wollte das vorhandene Programm behalten. Die Simulation
mit `--reinstall` schlug genau eine Neuinstallation und keine Entfernung
vor. Nach Prüfung des SHA-256 wurde die Installation zweimal mit dem
verifizierten lokalen Paket wiederholt. Beide Male stimmten die installierte
Datei und die ausführbare Datei des laufenden Prozesses byteweise mit dem
jeweiligen Paketinhalt überein.

| Paket | Beobachtung im HTTPS-Log des Testmanagers in UTC |
|---|---|
| `9bb65dc` | Ab 04:38:22 Registrierung mit HTTP 201 und sieben Konfigurationsabrufe mit HTTP 200 bis 04:44:24. |
| [`162512a`](https://github.com/meinzeug/beagle-stream-server/actions/runs/49067166762) | Um 04:44:45 erfolgte ein Aufruf während des Dienstwechsels mit Status 499. Nach dem expliziten Start um 04:44:52 Registrierung mit HTTP 201, dann HTTP 200 um 04:44:52, 04:45:52 und 04:46:52. |

Die Anfragen enthielten keinen Token in der URL. Der registrierte Gast
verwendete eine Konfigurationsdatei mit Modus 0600. Die nativen
Integrationstests prüfen auch die Ablehnung eines falschen Schlüssels.
Für die beiden nachfolgenden Builds wurden die Zuordnung der Git-Tags
zum gebauten Commit und die Prüfsummen der Downloads separat kontrolliert.
Frühere Tags können auf den Standardbranch zeigen und sollten anhand des
jeweiligen Buildprotokolls eingeordnet werden.

| Komponente | Commit | SHA-256 des veröffentlichten Downloads |
|---|---|---|
| Streaming-Server, Ubuntu 24.04 | `162512a161d84ddff53524da5241a19847d80e45` | `8b45f37ecdd19e781329e249f1d3b387f45f24e4131ef920fdefb51f48853760` |
| [Streaming-Client, AppImage](https://github.com/meinzeug/beagle-stream-client/actions/runs/49067172265) | `9008de2739e9883e44d47f157b6b72b997b0370c` | `c74c67da3a57de0e2fbc42b4548a620874156156291fe55ec6f226cfff11deb3` |

Der Paketwechsel, der neue Manager-Schlüssel für den Dienst und die
angepasste KRunner-Frist wurden nach dem ersten Start im Labor angewandt.
Eine weitere unveränderte Erstinstallation prüft, ob die Auslieferung
dieser drei Änderungen zusammen funktioniert.

### Frischer Host mit dem Hauptzweig am 13. Dezember

Der [Build von `30d619d`](https://github.com/meinzeug/beagle-os/actions/runs/49077193204)
lieferte die Server-ISO der Version 8.3.20 mit 764 143 616 Bytes und
SHA-256 `e398d3cc6268932a950692da37584c36f86794e5cd03b8cc254ac65bba62a819`.
Das unveränderte Image startete um 06:51:15 UTC per UEFI in einem
isolierten KVM-Gast mit einer leeren 112-GiB-Platte. Das separate
Seed-Medium enthielt die Antworten für die unbeaufsichtigte Installation.

Über 1 750 Sekunden summierte Wartezeit für Schreibbarrieren in der
verschachtelten Testplatte führten zu einem Wechsel auf eine
temporäre qcow2-Schicht mit `cache.no-flush=on`. Nach dem automatischen
Neustart um 07:27:47 UTC wurden die geschlossene Platte und ihre
Metadaten geprüft und synchronisiert. Um 07:28:13 UTC startete der
Testhost nur mit der installierten Platte und den UEFI-Variablen.
Für die Last durch die nächste Installation erhielt diese virtuelle
Platte ab 07:33:53 UTC eine weitere temporäre Schicht. Die Einstellungen
von VM 100 und des physischen Hosts blieben unverändert. Damit ist der
reguläre Kaltstart geprüft. Eine Aussage zum Verhalten bei Stromausfall
lässt dieser Aufbau nicht zu.

Der Host meldete `30d619d` und verfügte über `/dev/kvm`. Chrome
schloss die Ersteinrichtung ab und erhielt HTTP 200 für Anmeldung,
Inventar, Gesundheit und Virtualisierung. Das Inventar war leer.
Um 07:30:52 UTC folgte auf eine zweite erfolgreiche Anmeldung unter
hoher Last ein Timeout der Profilabfrage. Das Anmeldefenster blieb
geöffnet. Bis dahin gab es keinen Auftrag zum Anlegen einer VM.
Beim nächsten Versuch lud der Host die Ubuntu-ISO und beantwortete
den einzigen Erstellungsauftrag für VM 302 um 07:38:39 UTC mit HTTP
201. Der Browser überstand dabei vorübergehende Zeitüberschreitungen
beim Abrufen des Medienjobs. Um 07:56:32 UTC bestätigte Libvirt die
laufende VM ohne beide Installationsmedien. Die API wechselte zu
`firstboot`.

**Prüfungen im Browser**

- `97f7488` liefert die effektiven Berechtigungen bei der Anmeldung.
  Der Chrome-Test hält die Inventarantwort zurück. Nach gültiger
  Anmeldung schließt sich der Dialog sofort. Ein ungeprüfter Token
  erhält keinen Zugriff. Ein verspätetes 401 einer alten Sitzung
  beendet die neue Sitzung nicht. Eine nach dem Abmelden eintreffende
  VM-Liste öffnet das Dashboard nicht erneut.
- Mit der neuen Oberfläche im Browser und dem unveränderten Server
  wurde die erste Antwort auf `/auth/me` im Test durch HTTP 504 ersetzt.
  Die Anmeldung blieb aktiv. Nach Neuladen lieferten Benutzerprofil,
  Inventar und Systemstatus jeweils 200. Die Abmeldung lieferte 200.
- Die [ursprüngliche Übersicht](evidence/r1-clean-install/2026-12-13/dashboard-302.png)
  zählte VM 302, ließ ihren Installationszustand aber in der Zusammenfassung
  aus. Die [korrigierte Übersicht](evidence/r1-clean-install/2026-12-13/installation-302.png)
  zeigte während der Ersteinrichtung „1 wird installiert“.
- Die Erneuerung ausschließlich per Cookie lieferte über `/api/v1/auth`
  HTTP 200, über `/beagle-api/api/v1/auth` dagegen 400. Ein temporärer
  lokaler Nginx mit beiden Originalblöcken aus `05a539d` leitete den
  Test zum selben Host weiter. Mit den getrennten Cookie-Pfaden
  bestanden Anmeldung, Erneuerung und Abmeldung je zweimal mit 200.
  Playwright prüfte `Secure`, `HttpOnly`, `SameSite=Strict` und das
  Löschen nach Abmeldung.

**Abgleich der Webzugänge**

Am 13. Dezember um 08:09:21 UTC bestätigten zwei HTTPS-Anfragen ohne
bestehende Sitzung auf srv1 den unpassenden Cookie-Pfad am Dashboard.
Die Anpassung beschränkte sich auf den Authentifizierungsblock der
vorgeschalteten Nginx-Instanz. Die alte Konfiguration wurde vorab
gesichert. `nginx -t` bestand vor und nach der Anpassung. Nach dem
Neuladen bestätigten die öffentlichen Anfragen um 08:10:24 UTC
`/api/v1/auth` und `/beagle-api/api/v1/auth` jeweils separat mit
`Max-Age=0`. Keine Benutzersitzung wurde beendet. VM 100 blieb aktiv.

Die beiden Tests `test-login-flow-smoke.py` und
`test-session-cookie-flags-smoke.py` liefen mit temporären Zugangsdaten
durch denselben isolierten Testproxy gegen den frisch installierten
Host. Alle vier Kombinationen prüften die Antwort und hoben die eigene
Sitzung wieder auf. Die lokalen Gegenproben mit verweigertem Login,
falschem Pfad, unvollständigen Attributen, ungültiger Laufzeit und
fehlender Löschung wurden jeweils als Fehler erkannt. Der lokale
Integrationstest von `01b1506` verwendete die Authentifizierungsdienste
und Weboberfläche aus dem Repository, einen eigenen TLS-Proxy und ein
leeres Testinventar. Chrome bestätigte Ersteinrichtung, Berechtigungen,
leeres Inventar, Cookie und Abmeldung. Der separate HTTP-Test bestätigte
die Übereinstimmung von Anmeldung und Benutzerprofil.

**Abschluss der Installation von VM 302**

Am 13. Dezember um 08:43:56 UTC meldete das Inventar
`completed / complete`. Nach dem automatischen Neustart waren die
beiden Bestätigungsdateien vorhanden. Plasma, NetBridge und Stream-Server
liefen. Chrome öffnete die Konsole über das Dashboard, empfing ein Bild
mit 1920 × 1080 und startete KCalc per Tastatur. Der Gast bestätigte
den Prozess. VM 302 wurde über ihren Gastagenten heruntergefahren.

**WireGuard beim ersten Start**

Der unveränderte Host `30d619d` erreichte 40 erfolgreiche Prüfungen
und zwei Warnungen zum Ersatzdownload. Trotzdem fehlte das Gateway.
Bei der Installation im chroot wurde die Einrichtung übersprungen.
Der erste reguläre Start holte nur Gastnetz, Rückrufadresse und Speicher
nach. Die neue Prüfung meldete am 13. Dezember um 08:40:18 UTC den
fehlenden Zugang.

`1b29b0c` bereitet die Initialisierung im installierten System vor.
Die bestehende Systemd-Unit läuft vor dem Broker und stellt bei weiteren
Starts die Weiterleitung wieder her. Die Firewall wird beim erstmaligen
Einrichten gemäß Installationsvorgabe angepasst. Eine explizite
Deaktivierung bleibt erhalten.

Auf dem isolierten Testhost wurde die geänderte Unit mit einer
temporären Konfiguration geprüft. Der erste Versuch in `/run` wurde
wegen `noexec` abgelehnt. Mit ausführbarem Testpfad unter `/opt`
bestätigte der Prüfer um 08:43:40 UTC Identität, UDP-Port, Weiterleitung
und NAT. Erneutes Anwenden ließ Interface-Index und Konfiguration
unverändert. Der bereits gestartete Testmanager las die Einstellungen
nach seinem Neustart ein. Ein kompletter ISO-Neubau mit dieser
Änderung und der Nachweis eines frischen Streams bis zum Client
stehen noch aus. Der zusätzliche lokale Installationsversuch mit dem
Profil von VM 302 wurde beim Aufräumen vor dem Kaltstart beendet.
