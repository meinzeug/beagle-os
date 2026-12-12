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

Die zwei separaten CPX22 in Helsinki hatten jeweils 2 vCPUs und 4 GiB RAM. Host A startete das veröffentlichte Beagle-Installimage 8.3.19 aus Hetzner Rescue mit `installimage` von der eigenen Platte. Der SHA-256 des Installarchivs war `54438ee70fad341d18301fb53b62b9ecbb6512225df890835e11875a11304d18`. Der Erststart schrieb die Abschlussmarke. Der R1-Collector meldete vor den Clusterkorrekturen `ssh_exit_code=0`, `remote_version=8.3.19` und `check_beagle_host_ok=true`. Der Login mit dem beim Erststart erzeugten Administratorkonto lieferte im Browser HTTP 200. Der separate Installationspfad über die Server-ISO bleibt offen. Host B erhielt die Hostinstallation aus dem Tag v8.3.19 auf Debian 13.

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
