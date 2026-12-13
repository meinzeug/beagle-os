"""Preserve Beagle provider ownership across a libvirt migration and interrupted RPCs."""
from __future__ import annotations

import ipaddress
import logging
import re
import threading
import uuid
from contextlib import contextmanager

from cluster_rpc import ClusterRpcError, ClusterRpcService

LOG = logging.getLogger(__name__)


class StreamRouteUnavailable(RuntimeError):
    """The broker cannot positively identify a live destination yet."""


def _route_fields(route):
    # This RPC is an address lookup. Never serialize a VM profile, tokens or
    # credentials, even when a profile builder gains new fields.
    host = route["stream_host"]
    local = ipaddress.IPv4Address(str(route["beagle_stream_client_local_host"]))
    port = str(route["beagle_stream_client_port"])
    if local.is_loopback or local.is_unspecified or local.is_link_local or local.is_multicast:
        raise ValueError("Invalid guest address")
    if not isinstance(host, str) or not host or len(host) > 253 or "%" in host:
        raise ValueError("Invalid stream host")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                   for label in host.removesuffix(".").split(".")):
            raise ValueError("Invalid stream host") from None
    else:
        if address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast:
            raise ValueError("Invalid stream host")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) < 65535:
        raise ValueError("Invalid stream port")
    return {"stream_host": host, "beagle_stream_client_local_host": str(local),
            "beagle_stream_client_port": str(int(port))}


class MigrationRegistrationService:
    def __init__(self, *, provider, membership, credentials, invalidate, persist_location,
                 request=ClusterRpcService.request_json, in_maintenance=lambda node: False,
                 confirm_location=None, stream_route=None):
        self.provider = provider
        self.membership = membership
        self.credentials = credentials
        self.invalidate = invalidate
        self.persist_location = persist_location
        self.request = request
        self.in_maintenance = in_maintenance
        self.confirm_location = confirm_location
        self.stream_route = stream_route
        self._lock = threading.Lock()
        self._timer = None

    def _peer(self, name):
        return next((m for m in self.membership.remote_members() if m.get("name") == name), None)

    def _confirmed_arrival(self, vmid, source, target, migration_id):
        self.invalidate(vmid, target)
        if self.confirm_location:
            self.confirm_location(vmid, (source,), target, migration_id)

    def _confirmed_departure(self, identity, source):
        # A local VM can be registered under the provider node (beagle-0)
        # or the cluster member name. Keep the durable departure pending
        # until both the pool and the broker have acknowledged the move.
        vmid, target = identity["vmid"], identity["target"]
        if self.confirm_location:
            member = (self.membership.local_member() or {}).get("name")
            sources = tuple(node for node in {source, member} if node and node != target)
            self.confirm_location(vmid, sources, target, identity["migration_id"])
        self.provider.settle_departure(vmid, identity["migration_id"], forwarded=True)

    def _notify(self, identity, operation, **data):
        member = self._peer(identity["target"])
        credentials = self.credentials()
        if not member or not credentials:
            raise RuntimeError("Migration requires the destination member and cluster RPC credentials")
        cert, key, ca = credentials
        return self.request(
            url=member["rpc_url"], ca_cert_path=ca, cert_path=cert, key_path=key,
            method="cluster.vm.migration-registration",
            params={**identity, "operation": operation, **data},
            timeout=4 if operation == "stream-route" else 15,
        )["result"]

    def _destination_route(self, vmid, source, target, domain_uuid, migration_id):
        if not self.stream_route:
            raise RuntimeError("Stream address lookup is unavailable")
        return _route_fields(self.provider.registered_stream_route(
            vmid, source, target, domain_uuid, migration_id, self.stream_route,
        ))

    def stream_profile(self, vm, local_profile):
        """Locate an enrolled desktop without forwarding credentials or following stale redirects."""
        if not hasattr(self.provider, "departure"):
            return local_profile(vm)
        try:
            departure = self.provider.departure(vm.vmid)
            if departure:
                if (departure.get("forwarded") is not True or departure.get("target") != vm.node
                        or departure.get("vmid") != vm.vmid):
                    raise StreamRouteUnavailable("Migration has not been acknowledged")
                identity = {k: departure[k] for k in ("vmid", "domain_uuid", "migration_id", "target")}
                profile = _route_fields(self._notify(identity, "stream-route"))
            else:
                config = self.provider.get_vm_config(vm.node, vm.vmid)
                receipt = config.get("beagle-migration-registration")
                if receipt is None:
                    profile = local_profile(vm)
                else:
                    profile = self._destination_route(
                        vm.vmid, receipt["source"], vm.node, receipt["uuid"], receipt["migration_id"],
                    )
            if self.provider.departure(vm.vmid) != departure:
                raise StreamRouteUnavailable("Desktop moved during route lookup")
            return profile
        except StreamRouteUnavailable:
            raise
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            raise StreamRouteUnavailable("Desktop route is not confirmed") from exc

    def receive(self, params, peer):
        target = (self.membership.local_member() or {}).get("name")
        source = peer.common_name
        if not target or not source or not self._peer(source):
            raise ValueError("Migration sender must be a current remote cluster member")
        if params.get("target") != target:
            raise ValueError("Migration is addressed to a different cluster member")
        operation = params.get("operation")
        vmid = int(params["vmid"])
        domain_uuid = str(uuid.UUID(params["domain_uuid"]))
        migration_id = str(uuid.UUID(params["migration_id"]))
        if operation == "stream-route":
            return self._destination_route(vmid, source, target, domain_uuid, migration_id)
        if operation == "restart-guest":
            result = self.provider.request_registered_restart(vmid, source, target, domain_uuid, migration_id)
            self.invalidate(vmid, target)
            return {"power": result}
        if operation == "verify-shared-storage":
            if (vmid, source, domain_uuid, migration_id) not in self.provider.pending_migrations():
                raise RuntimeError("Storage verification requires the matching incoming migration")
            files = params.get("files")
            if not isinstance(files, list) or not all(
                isinstance(item, dict) and self.provider.shared_file_identity(item["path"]) == item for item in files
            ):
                raise RuntimeError("Source and destination do not see the same shared disk files")
            return {"verified": True}
        if operation == "inspect-repair":
            receipt = self.provider.inspect_migration_repair(vmid, source, target, domain_uuid)
            return {"migration_id": receipt}
        if operation == "stage" and self.in_maintenance(target):
            raise RuntimeError(f"Destination {target} is in maintenance")
        if operation in {"stage", "repair"}:
            self.provider.stage_migration(source, target, params, repair=operation == "repair")
            self.schedule_recovery()
            if operation == "stage":
                return {"staged": True}
            operation = "finish"
        if operation == "source-status":
            # A staged request can outlive a lost reply. Only release such an
            # offer when the original owner confirms an idle matching domain.
            departure = self.provider.departure(vmid)
            inactive = not departure and self.provider.migration_source_state(vmid, domain_uuid) == "idle"
            return {"released": inactive}
        if operation not in {"finish", "cancel"}:
            raise ValueError("Unknown migration registration operation")
        committed = self.provider.finish_migration(vmid, source=source, domain_uuid=domain_uuid,
                                                  migration_id=migration_id, cancel=operation == "cancel")
        if committed:
            self._confirmed_arrival(vmid, source, target, migration_id)
        return {"committed": committed, "reserved": self.provider.has_incoming_migration(vmid)}

    def schedule_recovery(self):
        with self._lock:
            if self._timer is not None:
                return
            if not any(self.provider.pending_migrations()) and not any(self.provider.pending_departures()):
                return
            self._timer = threading.Timer(30, self._recover)
            self._timer.daemon = True
            self._timer.start()

    def _recover_incoming(self, vmid, source, domain_uuid, migration_id):
        offer = dict(source=source, domain_uuid=domain_uuid, migration_id=migration_id)
        if self.provider.finish_migration(vmid, **offer):
            target = (self.membership.local_member() or {}).get("name", "")
            self._confirmed_arrival(vmid, source, target, migration_id)
            return
        identity = dict(vmid=vmid, target=source, domain_uuid=domain_uuid, migration_id=migration_id)
        if self._notify(identity, "source-status").get("released"):
            self.provider.finish_migration(vmid, cancel=True, **offer)

    def _reconcile_departure(self, departure):
        vmid = departure["vmid"]
        target = departure["target"]
        identity = {k: departure[k] for k in ("vmid", "domain_uuid", "migration_id", "target")}
        state = self.provider.migration_source_state(vmid, identity["domain_uuid"])
        if state not in {"absent", "idle"}:
            return
        result = self._notify(identity, "finish" if state == "absent" else "cancel")
        if state == "absent" and departure.get("repair") and not result.get("committed"):
            data = self.provider.prior_migration_registration(vmid, target, identity["domain_uuid"])
            result = self._notify(identity, "repair", record=data["record"], config=data["config"])
        if result.get("committed") and state == "absent":
            self.persist_location(vmid, departure["source"], target)
            self._confirmed_departure(identity, departure["source"])
            self.invalidate(vmid, departure["source"])
            self.invalidate(vmid, target)
        elif state == "idle" and not result.get("committed") and not result["reserved"]:
            self.provider.settle_departure(vmid, identity["migration_id"], forwarded=False)

    def _recover(self):
        try:
            for offer in self.provider.pending_migrations():
                try:
                    self._recover_incoming(*offer)
                except (OSError, ValueError, RuntimeError):
                    LOG.warning("Incoming registration for VM %d is pending", offer[0])
            for departure in self.provider.pending_departures():
                vmid = departure["vmid"]
                try:
                    with self.provider.registration_lock(vmid, outgoing=True, blocking=False):
                        if self.provider.departure(vmid) == departure:
                            self._reconcile_departure(departure)
                except BlockingIOError:
                    continue  # The worker still owns the live migration.
                except (OSError, ValueError, RuntimeError):
                    LOG.warning("Outgoing registration for VM %d is pending", vmid)
        finally:
            with self._lock:
                self._timer = None
            self.schedule_recovery()

    def verify_offline_storage(self, vmid: int, target: str) -> None:
        departure = self.provider.departure(vmid)
        if not departure or departure["target"] != target:
            raise RuntimeError("Offline migration requires a registered destination")
        files = self.provider.offline_shared_files(vmid)
        identity = {k: departure[k] for k in ("vmid", "target", "domain_uuid", "migration_id")}
        if not self._notify(identity, "verify-shared-storage", files=files).get("verified"):
            raise RuntimeError("The destination did not confirm the stopped VM storage")

    def restart_at_destination(self, vmid: int, source: str, target: str, *, relocate):
        departure = self.provider.departure(vmid)
        if not departure:
            if not self._peer(target) or not self.provider._libvirt_domain_exists(vmid):
                raise RuntimeError("Recovery requires a source domain that can be moved or a verified destination registration")
            relocate(vmid, target, False, False, "ha-manager")
            departure = self.provider.departure(vmid)
        if not departure or not departure["forwarded"] or departure["target"] != target:
            raise RuntimeError("Destination ownership has not been confirmed. Check fencing and storage before recovery.")
        identity = {k: departure[k] for k in ("vmid", "target", "domain_uuid", "migration_id")}
        return {"vmid": vmid, "source_node": source, "target_node": target, **self._notify(identity, "restart-guest")}

    def repair(self, vmid: int, target: str, expected_uuid: str):
        domain_uuid = str(uuid.UUID(expected_uuid))
        if not self._peer(target):
            raise ValueError("The recorded destination must be a remote cluster member")
        with self.provider.registration_lock(vmid, outgoing=True):
            self.provider.prior_migration_registration(vmid, target, domain_uuid)
            previous = self.provider.departure(vmid)
            if previous and (previous["target"] != target or previous["domain_uuid"] != domain_uuid):
                raise ValueError("A different outgoing migration is already recorded")
            identity = dict(vmid=vmid, target=target, domain_uuid=domain_uuid,
                            migration_id=previous["migration_id"] if previous else str(uuid.uuid4()))
            verified = self._notify(identity, "inspect-repair")
            if verified.get("migration_id"):
                if previous and previous["migration_id"] != verified["migration_id"]:
                    raise ValueError("The two hosts have different migration receipts")
                identity["migration_id"] = verified["migration_id"]
            if not previous:
                self.provider.record_departure(identity, target, repair=True)
            try:
                self._reconcile_departure(self.provider.departure(vmid))
                if not self.provider.departure(vmid).get("forwarded"):
                    raise RuntimeError("Destination did not confirm the registered domain")
            finally:
                self.schedule_recovery()
            return {"vmid": vmid, "target_node": target, "domain_uuid": domain_uuid, "registered": True}

    @contextmanager
    def transfer(self, vmid, source, target):
        local = self.membership.local_member() or {}
        if not local:
            yield
            return
        if target == local.get("name"):
            raise ValueError("Migration destination is the local cluster member")
        with self.provider.registration_lock(vmid, outgoing=True):
            registration = self.provider.migration_registration(vmid)
            if registration["record"]["node"] != source:
                raise RuntimeError("The VM source changed before migration")
            identity = dict(vmid=vmid, domain_uuid=registration["domain_uuid"],
                            migration_id=str(uuid.uuid4()), target=target)
            self.provider.record_departure(identity, source)
            try:
                reply = self._notify(identity, "stage", record=registration["record"], config=registration["config"])
                if not reply.get("staged"):
                    raise RuntimeError("Destination did not stage the VM registration")
            except Exception:
                # The guest has not moved. Its destination can query source-status
                # if it received the offer but its reply never reached us.
                self.provider.settle_departure(vmid, identity["migration_id"], forwarded=False)
                raise
            try:
                yield
            except Exception:
                try:
                    self._reconcile_departure(self.provider.departure(vmid))
                except (OSError, ValueError, RuntimeError):
                    LOG.warning("Registration of VM %d will be reconciled", vmid)
                raise
            else:
                try:
                    committed = self._notify(identity, "finish").get("committed")
                except ClusterRpcError as exc:
                    raise RuntimeError(f"VM {vmid} moved to {target}. Inventory confirmation is pending.") from exc
                if not committed:
                    raise RuntimeError(f"VM {vmid} moved to {target}. Waiting for its persistent domain.")
                self._confirmed_departure(identity, source)
            finally:
                self.schedule_recovery()
