# Mehrhost-Abnahme am 12. Dezember 2026

## Verschachtelte Hardwarevirtualisierung

Auf dem physischen AMD-Host `srv1` meldete `systemd-detect-virt` den Wert `none`. Das Kernelmodul `kvm_amd` hatte Nested Virtualization aktiviert. Ein erster Linux-Gast startete in seinem eigenen QEMU-Prozess einen zweiten Linux-Gast. Beide Prozesse verlangten explizit `-accel kvm -cpu host`. Der innere Gast erreichte seinen eigenen Init-Prozess und fuhr herunter. VM100 lief nach beiden Durchläufen weiter.

Zum Wiederholen als Root auf einem Debian-x86-64-Host mit aktivierter Verschachtelung:

```sh
bash scripts/test-nested-kvm-smoke.sh
```

Der Test nutzt den laufenden Hostkernel, zwei temporäre Initramfs-Images und insgesamt 768 MiB Gast-RAM für L1. Beide Gäste laufen ohne virtuelle Festplatte und ohne Netzwerk. Die serielle Ausgabe des zweiten Durchlaufs enthielt:

```text
BEAGLE_NESTED_L1_KVM_READY
BEAGLE_NESTED_L2_BOOT_OK
NESTED_KVM_SMOKE=PASS driver=kvm_amd kernel=6.12.118+deb13-amd64
```

## Installation, Cluster und Wiederherstellung

Die zwei separaten CPX22 in Helsinki hatten jeweils 2 vCPUs und 4 GiB RAM. Host A startete das veröffentlichte Beagle-Installimage 8.3.19 aus Hetzner Rescue mit `installimage` von der eigenen Platte. Der SHA-256 des Installarchivs war `54438ee70fad341d18301fb53b62b9ecbb6512225df890835e11875a11304d18`. Der Erststart schrieb die Abschlussmarke. Der R1-Collector meldete vor den Clusterkorrekturen `ssh_exit_code=0`, `remote_version=8.3.19` und `check_beagle_host_ok=true`. Der Login mit dem beim Erststart erzeugten Administratorkonto lieferte im Browser HTTP 200. Der separate Installationspfad über den unveränderten Server-ISO-Kandidaten bestand anschließend auf einer leeren UEFI-Platte. [ISO-Abnahme](server-iso-abnahme-2026-12-12.md) Host B erhielt die Hostinstallation aus dem Tag v8.3.19 auf Debian 13.

| Prüfung | Beobachtung |
|---|---|
| Clusterbeitritt | Mit der Korrektur im Dienstzustandsverzeichnis gelang der HTTPS-Beitritt. Beide Hosts meldeten zwei Online-Mitglieder. Bei `cluster.ping` bestätigte jeder Host das Clientzertifikat des anderen über den privaten WireGuard-Pfad. |
| Ausfallerkennung | Bei gestoppter Control Plane und weiterlaufendem nginx wechselte der Peer von `online` zu `unreachable` und nach Dienststart zurück zu `online`. Beim anschließenden Abschalten von Host B über die Provider-API lief die zuvor auf A migrierte VM weiter. Das konfigurierte Mindestquorum war eins. Fencing blieb inaktiv. |
| VM-Disk | Das VM-Backup der gestoppten CirrOS-VM 296 auf B lief durch die reguläre API und die Jobqueue. Das Prüfskript übertrug das Archiv nach A und prüfte Archiv und extrahierte qcow2-Datei mit SHA-256. Der Gast erreichte auf A im Snapshot-Modus den seriellen Login-Prompt. Der Hash der VM-Disk war auf beiden Hosts `7d6355852aeb6dbcd191bcda7cd74f1536cfe5cbf8a10495a7283a8396e4b75b`. |
| Live-Migration | Der Produktendpunkt verschob die laufende Test-VM 297 samt lokaler Disk von B nach A. Auf A meldete libvirt `running`, auf B war die Domain entfernt. Die API von B ordnete die VM A zu. Im lokalen VM-Inventar von A fehlte sie. Die beiden Cloud-Hosts verwendeten für ihre Gäste QEMU-Softwareemulation. |
| Drain, Scheduler und Handover | Ein Drain auf dem leeren Mitglied lief mit null verschobenen VMs durch. Die Scheduler-API lieferte zwei Knoteneinträge und noch keine 24-Stunden-Prognose. Der Broker-Test meldete den Zielwechsel nach 0,42 s. Ein befüllter Drain, die Vorhersage unter Dauerlast und ein fortgesetzter Stream nach Wechsel des VM-Hosts bleiben offen. |

## Nativer Desktopstream und Latenz

Der veröffentlichte Beagle Stream Server auf B erfasste einen bewegten X11-Desktop und kodierte ihn mit libx264. Der veröffentlichte Beagle Stream Client auf A dekodierte H.264 in Software. Der Test verwendete 1280 × 720, 30 fps und ein Client-Bitratenlimit von 4 Mbit/s. Acht Aufnahmen des Clientdisplays ergaben acht unterschiedliche Bildprüfsummen. Das Audiogerät war virtuell.

Für jeden Messpunkt schickte der Client einen Farbwechsel an ein Fenster auf B. A maß mit derselben monotonen Uhr vom Senden des Befehls bis zum Erkennen der neuen Farbe im dekodierten Clientbild. Der Steuerkanal lief für beide Medienpfade über dieselbe WireGuard-Verbindung. Nach zwei Aufwärmwechseln folgten je 30 Messungen. Die Zeit umfasst Steuerweg, Bildaufnahme, Kodierung, Transport, Dekodierung und Beobachtung im virtuellen Display. Ein physischer Monitor gehörte nicht zum Aufbau.

| Lauf | Medienpfad | Median | 95. Perzentil |
|---|---|---:|---:|
| 1 | WireGuard | 42,61 ms | 57,41 ms |
| 2 | Direkt | 37,31 ms | 48,35 ms |
| 3 | WireGuard | 33,41 ms | 50,14 ms |
| 4 | Direkt | 35,48 ms | 53,97 ms |

Der Ping-Test umfasste pro Richtung und Pfad 100 Antworten. A → B ergab direkt 0,334 ms Median und im Tunnel 0,506 ms. B → A ergab direkt 0,272 ms und im Tunnel 0,464 ms. Der zusätzliche Median verfehlte in beiden Richtungen das Ziel von 0,01 ms. Die Streuung der Desktopmessung lässt keine Aussage auf 0,1 ms Genauigkeit zu.

Beide Testserver, beide primären IPv4-Adressen, die Lab-Firewall und der Lab-SSH-Schlüssel wurden gelöscht. Eine Einzelabfrage jeder Ressourcen-ID ergab anschließend HTTP 404. Der Hardwaretest nutzte den bestehenden Dedicated Server. Für diesen Durchlauf wurde kein Börsenserver bestellt.

## Nachtest des Zielinventars und Reparatur älterer Migrationen

Zwei weitere CPX22 in Helsinki führten dieselbe CirrOS-Test-VM 297 mit libvirt
und QEMU aus. Beide Control Planes nutzten aktuelle Programmdateien auf einer
Installation mit den veröffentlichten 8.3.19-Artefakten. Die Gast-CPU lief auf
diesen Cloud-Hosts mit Softwareemulation. Die Abnahme erfasste die normalen
VM- und Cluster-Endpunkte über den authentifizierten Dashboard-Zugang.

Beim Umzug auf eine leere Zielablage beantwortete libvirt die inkrementelle
Kopie mit `pre-creation of storage target for incremental storage migration
... is not supported`. Der Operatorpfad wechselte anschließend auf
`--copy-storage-all`. Bei der Wiederholung fiel außerdem eine Besonderheit
des Labors auf. Der Release-Updater hatte die Kandidatenprogramme durch die
installierte Version ersetzt. Der Gast lief bereits auf A, während nur B den
Standort gespeichert hatte. Für die weiteren Versuche blieben beide Testhosts
auf dem Kandidatenstand. Die Prüfsummen der geladenen Programmdateien wurden
vor dem Start der Dienste verglichen.

| Prüfung | Beobachtung |
| --- | --- |
| Bestehende Fehlmigration | Alte Standortangabe auf B, laufende persistente Domäne auf A. Nach zweimaligem Aufruf der Registrierungsreparatur enthielt A genau einen lokalen Eintrag. Der Gast lief weiter. |
| Rückmigration A → B und erneuter Umzug B → A | Die Dashboard-API bestätigte die Live-Migrationen. Die Domänen-UUID blieb erhalten. Nur der jeweilige Zielhost hatte eine definierte Domäne. |
| Cluster-Inventar | Beide Hosts zählten nach jedem Umzug genau eine VM auf dem Ziel und null auf dem bisherigen Host. |
| Ressourcen und Bedienung | Name, 2048 MiB konfigurierte RAM-Zuteilung, zwei konfigurierte vCPUs und die Desktop-/Miet-Tags blieben erhalten. Der Zielhost bestätigte den Start für den laufenden Gast. Ein Startversuch am früheren Host endete mit HTTP 409. Dort entstand keine zweite Domäne. |

Bei einer Migration reserviert der Zielhost die VM-ID vor dem Aufruf von
libvirt. Die Registrierung wird erst sichtbar, wenn eine persistente Domäne mit
genau dem erwarteten Namen und der erwarteten UUID existiert. Die beiden Hosts
speichern ihre Übergabe auf Disk. Nach einem Dienstneustart kann der Abgleich
fortgesetzt werden. Der frühere Host behält die Standortangabe für das
Dashboard und sperrt lokale Änderungen für diesen Gast.

### Bereits migrierten Gast im Zielinventar wiederherstellen

Auf dem Zielhost mit `virsh domuuid beagle-<VMID>` die UUID des laufenden
oder ausgeschalteten persistenten Gastes ablesen. Der bisherige Host muss
bereits den Zielknoten in seiner VM-Konfiguration führen. Auf dem bisherigen
Host mit einer Dashboard-Sitzung mit `cluster:write` folgenden Endpunkt aufrufen.

```http
POST /api/v1/vms/<VMID>/migration-registration
Content-Type: application/json

{"target_node":"<Clustername des Ziels>","domain_uuid":"<auf dem Ziel abgelesene UUID>"}
```

Der Aufruf prüft die Anmeldung des Peers, die alte Standortangabe, das Fehlen
der Domäne an der Quelle und die Identität am Ziel. Bei Erfolg liefert er
`registration.registered=true`. Der Aufruf lässt sich mit derselben UUID
wiederholen. Anschließend auf beiden Hosts das VM-Inventar und die Zähler pro
Knoten prüfen.

## Wartung im Zwei-Host-Labor

Der Test verwendete zwei CPX22 mit je eigener libvirt-Instanz und lokaler
qcow2-Platte. Auf beiden Systemen hieß der lokale Provider-Knoten
`beagle-0`. Das Dashboard adressiert Wartungsaufträge mit dem eindeutigen
Mitgliedsnamen. Das betroffene Mitglied führt sie aus und meldet seinen
Wartungsstatus im Cluster-Inventar. Während eines laufenden Drains sperrt
es konkurrierende Wartungsänderungen.

| Bedienweg | Beobachtung |
| --- | --- |
| Vorschau und Wartung auf A, Richtlinie `fail_over` | Vorschau für VM 297 mit Ziel B. Die Live-Migration übertrug die lokale Platte. Danach lief die persistente Domäne auf B. Beide Inventare zählten genau eine VM. |
| Wartung auf A über B beenden | Beide API-Aufrufe, einschließlich der Wiederholung, gaben den Knoten wieder frei. Beide Inventare bestätigten den Status. |
| Wartung von B über das Dashboard-API auf A, Richtlinie `restart` | Nach der Verlagerung meldete A `power=reboot_requested`. Nur A besaß die persistente Domäne. Beide Inventare bestätigten dieselbe UUID-Zuordnung. |
| Wartung von B im Browser beenden | Ein Benutzer mit Cluster-Berechtigung meldete sich auf A an. Die Schaltfläche für B wechselte von **Wartung beenden** auf **Wartung starten**. Die nächste Vorschau benannte das richtige Mitglied. |
| Ziel vor dem Umzug unerreichbar | Bei gestoppter Control Plane auf B blieb VM 297 auf A in Betrieb. Der Migrationsaufruf gab HTTP 409 zurück. Nach dem Wiederanlauf von B zählte das Inventar eine VM. |

Zum Wiederholen eine entbehrliche VM mit beschreibbarer lokaler Platte und
HA-Richtlinie auswählen. Die UUID vor und nach jedem Umzug mit
`virsh domuuid` prüfen. Im Cluster-Panel die Wartung des Quellknotens
öffnen, VM und Ziel in der Vorschau prüfen und den Auftrag ausführen.
Nach Abschluss den Knoten über **Wartung beenden** wieder freigeben.
Ein Neustartauftrag bei laufendem Gast bezeichnet die Annahme durch
libvirt. Die Abnahme von Fencing nach einem physischen Hostverlust und
der Wiederanlauf aus repliziertem Speicher bleiben offen.

## Ausgeschaltete VM über gemeinsamen Speicher verlagern

Auf einer ausgeschalteten VM gab libvirt beim bisherigen Aufruf
`domain is not running` zurück. Bei `live=false` ermittelt Beagle jetzt den
tatsächlichen Domänenzustand. Für eine ausgeschaltete VM mit gemeinsamem
Dateispeicher prüfen beide Mitglieder vor der Offline-Migration die Dateien
aller belegten Laufwerke einschließlich ihrer qcow2-Basisdateien. Export,
Dateisystemtyp, Pfad, Inode und Größe müssen übereinstimmen. Ein leerer
CD-Einschub benötigt keine Datei. Für lokale Platten steht Backup und Restore
zur Verfügung.

Die ausgeschaltete CirrOS-VM 297 wechselte mit `copy_storage=false` über einen
auf beiden Mitgliedern eingehängten NFSv4-Export von A nach B und zurück.
In beiden Richtungen blieb sie aus, die UUID blieb erhalten und das
Cluster-Inventar verwies ausschließlich auf den neuen Besitzer. Vor dem
Start war der SHA-256 auf beiden Hosts
`f9ba910fb388f0b0f7412f39f52977d5c329b5801edec4946639e3efab33a11b`.
Eine gleichnamige lokale Datei bei ausgehängtem Export auf dem Ziel führte
zu HTTP 409. Die Quelle behielt die ausgeschaltete VM. Nach dem erneuten
Einhängen und der Rückmigration startete der Gast auf A vom Export bis zum
seriellen CirrOS-Login.

## Desktopwechsel bei konkurrierendem Verkehr

Zwei veröffentlichte Beagle-Stream-Binärdateien übertrugen einen X11-Desktop
mit H.264 in Software, 1280 × 720 und 30 Bildern/s über WireGuard. Der
Server zeigte im Hintergrund einen bewegten Videotest und im Vordergrund
abwechselnd zwei Textfenster. Auf dem Empfänger lief die Messung direkt
am dekodierten Bildschirm. Nach elf Sekunden Warmlauf pro Verbindung
wurden 14 Fensterwechsel ausgelöst. Die zweite Reihe lief in umgekehrter
Reihenfolge der Laststufen. Alle 168 Farbwechsel kamen an.

Der begrenzte Pfad hatte 6 Mbit/s, 8 ms zusätzliche Verzögerung in
Senderichtung und einen konkurrierenden UDP-Strom mit 4 Mbit/s. Die
Vergleichsläufe verwendeten 32 Mbit/s ohne diesen Verkehr. Die Tabelle
zeigt je 28 Wechsel pro Bedingung. Die Zeit läuft vom Umschaltbefehl
auf dem Empfänger bis zum erkannten Farbwechsel. SSIM vergleicht den
Luminanzkanal des Textbereichs mit der bekannten Vorlage in 8 × 8 Pixel
großen Blöcken. Ein Wert von 1 bedeutet Übereinstimmung.

| Pfad | Video-Sollrate | Median bis Bildwechsel | SSIM nach 150 ms | SSIM nach 500 ms | SSIM nach 1,25 s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frei | 4 Mbit/s | 47 ms | 0,952 | 0,976 | 0,980 |
| Belegt | 4 Mbit/s | 207 ms | −0,031 | 0,885 | 0,890 |
| Belegt | 2,5 Mbit/s | 116 ms | 0,804 | 0,959 | 0,969 |
| Belegt | 2 Mbit/s | 59 ms | 0,872 | 0,949 | 0,960 |
| Belegt | 1,5 Mbit/s | 61 ms | 0,849 | 0,927 | 0,949 |
| Wieder frei | 4 Mbit/s | 48 ms | 0,958 | 0,976 | 0,978 |

Bei 4 Mbit/s zeigte der Empfänger nach 150 ms häufig noch das vorherige
Textfenster. Die 2,5-Mbit/s-Stufe lieferte nach dem Einschwingen die höchste
Textähnlichkeit unter Last. Bei fortbestehender Überlast gibt es im
automatischen Profil anschließend eine Stufe mit 2 Mbit/s. Für andere
Auflösungen und Hardwaredecoder gelten diese Messwerte als Vergleichsfall.

## Sitzungsziel nach einer Migration am 13. Dezember

Ein zurückgebliebener Eintrag in der VM-Beschreibung konnte den Stream
nach einer bestätigten Migration wieder an den ursprünglichen Host
lenken. Ohne Registrierung des Streamservers verwendete die Konfigurations-API
außerdem den Standardport, selbst wenn das Profil einen anderen Port vorgab.
Beim Rückweg konnte eine alte Reservierung unter `beagle-0` den Port der
eigenen VM sperren.

Der Ausgangshost fragt seit `43b618c` das aktuelle Ziel über den
Cluster-RPC ab. Der Zielhost vergleicht den Absender des TLS-Zertifikats,
die VM-ID, die Domänen-UUID und die Übergabe-ID mit der gespeicherten
Registrierung. Er prüft die persistente, laufende Domäne und liest die
aktuelle Gastadresse über libvirt. Die Antwort enthält Streamhost, lokale
Gastadresse und Port. Bei einer laufenden Weitergabe, einer fehlenden
Bestätigung oder einem Portkonflikt meldet der Broker HTTP 503. Eine
fehlende vorgeschriebene VPN-Verbindung liefert weiterhin HTTP 403.

Seit `6dc1a63` ersetzt der Thinclient beim Zielwechsel die gespeicherten
Adressen und behält die UUID und das Zertifikat des gekoppelten Desktops.
Eine Ablehnung des Managers beendet diesen Verbindungsversuch. Ohne
Antwort kann der bisherige Offline-Pfad greifen. Der direkte Modus
fragt weiterhin kein Sitzungsziel beim Broker ab.

### Prüfungen und Grenzen

- Zwei getrennte Inventare mit SQLite und kontrollierten libvirt-Antworten
  prüften A → B → A, eine verlorene Bestätigung, konkurrierende Übergaben,
  eine veraltete Antwort, ein fehlendes Gastnetz und Portkonflikte.
- Beim Test über HTTPS auf Loopback stellte die lokale Test-CA echte
  Zertifikate aus. Die Registrierung und die Adressabfrage mit einem
  aktuellen Mitglied gelangen. Ein gültiges Zertifikat eines entfernten
  Mitglieds reichte für die Adressabfrage nicht aus.
- Die Shell-Tests führten den Broker-Parser und die Änderung der
  Kopplungsdatei mit synthetischen Zielen aus. Sie prüften unter anderem
  ungültige Antworten, einen Client ohne Kopplungsdatei und das
  Zurückweisen einer fremden VM-ID.
- `python3 -m pytest -q tests` bestand für `6dc1a63` mit 2 571 Tests.
  Neun Tests für laufende Systeme waren in diesem Lauf deaktiviert.

## Bildübertragung nach Live-Migration am 13. Dezember

Ein einzelner Launcher stellte das Bild auf dem neuen Host in zwei
Versuchen selbstständig wieder her. Die X-Sitzung des Clients, die
Boot-ID des Gasts, die Server-UUID und das gekoppelte Zertifikat blieben
jeweils erhalten. Die unterbrochene Videoverbindung musste der Client
neu aufbauen. Es gab weder einen manuellen Verbindungsaufbau noch eine
erneute Kopplung.

| Bedingung | QEMU-Migration | Gastpause | Bis zum ersten neuen Bild | Farbmuster vor / nach |
|---|---:|---:|---:|---:|
| Xvfb und Xfwm4, Ziel sofort bestätigt | 1,928 s | 22 ms | 20,07 s | 4/4 und 4/4 |
| Xvfb ohne Fenstermanager, einmal HTTP 503 | 1,825 s | 24 ms | 27,43 s | 4/4 und 4/4 |

Die Bildzeit läuft ab dem Abschluss der Migration. Das erste Muster auf
dem Ziel erschien erst dort. Der Test las dazu eine Fläche von 30 × 30
Pixeln im dekodierten Bild aus. Die Messung schließt die Erkennung des
Abbruchs und den Verbindungsaufbau ein. Im ersten Versuch mit Xfwm4
vergingen rund 11,5 Sekunden bis zur Abfrage des Ziels. Im anderen
Versuch wartete der Launcher nach HTTP 503 zwei Sekunden und fragte
erneut nach. Erst nach HTTP 200 übernahm er das neue Ziel. Ohne
Fenstermanager kam beim Wechsel in den Vollbildmodus außerdem eine
Wartezeit von fünf Sekunden hinzu. Die beiden Läufe isolieren die
Auswirkung des HTTP-Fehlers deshalb nicht.

### Aufbau und Grenzen

- Der lokale KVM-Test nutzte zwei QEMU-Prozesse auf demselben Rechner
  und ein gemeinsames schreibgeschütztes Gast-Image. QMP übertrug
  den laufenden Gast einschließlich Arbeitsspeicher. Eigene
  Netzwerk-Namespaces, WireGuard und Portweiterleitungen trennten die
  Host-Netze. Der Gast behielt seine interne Adresse. Der Client
  wechselte von `10.77.42.2` auf `10.77.42.3`.
- Zwei isolierte Verwaltungsinstanzen nutzten eigene Datenbanken,
  mTLS-RPC und die authentifizierte Abfrage von `/api/v1/session/current`.
  Der Prüfaufbau ersetzte die libvirt-Steuerung durch den direkten
  QMP-Aufruf. Die separaten Cloud-Tests weiter oben deckten den
  produktiven Migrationsweg ab.
- Die Messung verwendete Launcher und Kopplungsverwaltung aus
  `7ea9e20`, den nativen Client `9008de2` und den Server `162512a`,
  H.264 mit 1280 × 720, 30 Bildern/s, 4 Mbit/s und Softwaredekodierung.
  Ein früherer Lauf konnte das Bild darstellen, hinterließ aber die
  interne Gastadresse als ungültiges Kopplungsziel. Der erneute
  Konfigurationscheck bestand nach der Korrektur auf beiden Hosts.
- Offen bleiben der kombinierte Test mit zwei physischen Hosts über
  das WAN, eine kürzere sichtbare Unterbrechung und die Abnahme mit
  Hardwaredekodierung.

### Wiederholte Wechsel derselben Sitzung

Ein einzelner Launcher erreichte am 13. Dezember um 06:00 UTC A → B → A
ohne Benutzereingriff. Die Rückkehr zum Bild dauerte 19,75 und 18,88 s.
Damit waren alle drei Startversuche verbraucht. Im vorherigen Stand blieb
dieser Zähler auch nach einer langen stabilen Sitzung unverändert.

Seit `70d39dc` beginnt die Erholungszeit beim ersten empfangenen
Videopaket. Eine Verlustwarnung unterbricht sie. Wenn die Bildübertragung
eine Minute lang ohne Verlustwarnung läuft, zählt der Launcher die
laufende Sitzung wieder als ersten Versuch. Fehler beim Verbindungsaufbau
und ein ausgehandeltes Videoformat allein setzen den Zähler nicht zurück.

Im nächsten Lauf wechselte derselbe KVM-Gast dreimal. Auf A und B liefen
getrennte QEMU-Prozesse, der Empfänger behielt dieselbe X-Sitzung und
denselben Launcher.

| Wechsel | Übertragung des Gasts | Gastpause | Bild nach dem Wechsel |
|---|---:|---:|---:|
| A → B | 1,886 s | 32 ms | 19,70 s |
| B → A | 2,522 s | 28 ms | 20,02 s |
| A → B | 2,336 s | 32 ms | 19,60 s |

Zwischen dem zweiten und dritten Wechsel wurden 23 weitere Muster in
70,69 s gesendet. Der Launcher protokollierte die Erholung bei 60 s im
dritten Versuch. Beim nächsten Wechsel startete er wieder Versuch zwei.
Alle 39 Farbmuster wurden am Empfänger dekodiert. Die vier Prüfungen von
Boot-ID, Server-UUID und Zertifikat stimmten überein. Beide Verwaltungs-
instanzen bestätigten nach jedem Wechsel den richtigen Zielknoten.
