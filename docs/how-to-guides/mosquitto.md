# Mosquitto

An MQTT broker in the `mosquitto` namespace. Home Assistant reaches it over the
ClusterIP on 1883; LAN devices reach it over a LoadBalancer VIP on 8883 with a
Let's Encrypt certificate.

| Thing | Lives in |
| --- | --- |
| Image pin | `apps/mosquitto/values.yaml` (`containers.main.image.tag`) |
| Broker config and ACLs | `apps/mosquitto/templates/configmap.yaml` |
| Credentials | `platform/global-secrets/files/secret-generator/config.yaml` (`mosquitto.users`) |
| Certificate | `apps/mosquitto/templates/certificate.yaml` |
| State | PVC `mosquitto`, mounted at `/mosquitto/data` |
| Backups | not backed up — see below |
| Cluster address | `mosquitto.mosquitto.svc.cluster.local:1883` |
| LAN address | `mqtt.malford.io:8883` (`192.168.5.231`) |

There is no ArgoCD `Application` to maintain — the `root` ApplicationSet
generates one from the existence of `apps/mosquitto/`.

## Why it is not part of the Home Assistant chart

HA's `matter-server` is a separate controller in the HA release, and Mosquitto
could have been a third. It is not, for two reasons:

- The HA release sets `hostNetwork: true` on every pod it owns. A broker there
  would bind `:1883` on whichever of `metal0v2`/`metal1v2` it landed on, so its
  address would move. Devices hold a configured broker address; it has to be
  stable.
- A message bus is shared infrastructure. Keeping it separate means scrypted,
  ledfx or Node-RED can use it without coupling to HA's release lifecycle.

## Two listeners, two services

| Service | Type | Port | Reached by |
| --- | --- | --- | --- |
| `mosquitto` | ClusterIP | 1883 | in-cluster clients |
| `mosquitto-tls` | LoadBalancer `192.168.5.231` | 8883 | LAN devices |

Splitting them is deliberate: a single LoadBalancer carrying both ports would
publish a cleartext listener to every VLAN that can route to `192.168.5.0/24`.

The VIP's A record comes from the `external-dns.alpha.kubernetes.io/hostname`
annotation on `mosquitto-tls` — external-dns runs with `--source=service`. Like
`ha.malford.io`, `mqtt.malford.io` is a public record pointing at a private
address, which is what lets `letsencrypt-prod` issue for it over DNS-01 without
anything being exposed to the internet.

## Users and ACLs

Passwords are generated into the `mosquitto.users` secret and never committed.
`mosquitto` rejects plaintext password files, so the `init-passwd` init
container hashes them with `mosquitto_passwd` into an emptyDir on every start.

Read one back:

```bash
kubectl get secret mosquitto.users -n global-secrets \
  -o jsonpath='{.data.lgtv}' | base64 -d
```

ACLs are in the `aclfile` key of `apps/mosquitto/templates/configmap.yaml`.
`homeassistant` has read/write on `homeassistant/#` and `lgtv/#`; `lgtv` is
scoped to publishing its own telemetry and discovery branch and reading only
`lgtv/command/#`. Adding a client means adding both a generator entry and an
ACL block.

## Certificate renewal

`mosquitto` re-reads `certfile`/`keyfile` on `SIGHUP`, not when the file
changes, and this cluster has no reloader controller. The `cert-reload` sidecar
hashes `/certs/tls.crt` every five minutes and signals `mosquitto` when it
moves — `shareProcessNamespace: true` is what lets it do that.

cert-manager renews at day 60 of 90, so a broken reload has a 30-day grace
window before clients start failing TLS. If the sidecar ever has to go, replace
it with something that restarts the pod; do not leave the renewal unowned.

## Backups

The data PVC is listed in `system/volsync-backups/values.yaml` with
`enabled: false`. It holds retained messages and queued sessions only, and
clients republish both on reconnect. Flip `enabled` if that stops being true.

## Connecting Home Assistant

This is the one step that cannot be declared. HA moved MQTT broker settings to
a config flow in 2022.6, so `configuration.yaml` cannot express them.

Settings → Devices & Services → Add Integration → MQTT:

| Field | Value |
| --- | --- |
| Broker | `mosquitto.mosquitto.svc.cluster.local` |
| Port | `1883` |
| Username | `homeassistant` |
| Password | from `mosquitto.users` |

HA runs with `hostNetwork` and `dnsPolicy: ClusterFirstWithHostNet`, so cluster
DNS resolves normally.

## Connecting the LG TV (Glasshouse)

Glasshouse runs on the TV and publishes under `lgtv/`, so HA picks the TV up
through MQTT discovery — no YAML entities. In the Glasshouse dashboard, under
"Let Home Assistant see this TV":

| Field | Value |
| --- | --- |
| Host | `mqtt.malford.io` |
| Port | `8883` |
| TLS | on |
| Username | `lgtv` |
| Password | from `mosquitto.users` |

Glasshouse restarts when you press Connect. The TV sits on the clients VLAN, so
the gateway needs to allow `192.168.3.0/24` → `192.168.5.231:8883`. Nothing
else needs opening: MQTT is a direct TCP connection to a configured address, so
the mDNS proxy is not involved.

Older sets may not trust the Let's Encrypt chain. If certificate validation
fails, copy the ISRG root to `/var/lib/tvweb/mqtt-ca.pem` on the TV and restart
Glasshouse.

## Checking it

```bash
# Watch everything the TV publishes
mosquitto_sub -h mqtt.malford.io -p 8883 --capath /etc/ssl/certs \
  -u lgtv -P "$(kubectl get secret mosquitto.users -n global-secrets \
  -o jsonpath='{.data.lgtv}' | base64 -d)" -t 'lgtv/#' -v
```

The same command without `-u`/`-P` must be refused — `allow_anonymous` is off.
