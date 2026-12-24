# Encrypted storage on the VPS servers (G09)

Everything CITRAMAC keeps on a server's disk is in one LUKS2 container,
`/srv/citramac-vault.luks` (AES-256-XTS, Argon2id key derivation, which stays
128-bit strong against a quantum adversary):

| Directory | Holds |
|---|---|
| `/var/lib/rancher` | k3s state: Postgres data, Redis, Kubernetes Secrets, container images |
| `/var/lib/kubelet` | pod volumes |
| `/var/log/pods` | container logs |
| `/opt/citramac` | uploaded files, database dumps (auto-deploy's and hand-made), the checkout |

Each one is bind-mounted from `/srv/citramac-vault`, so k3s, nginx and
auto-deploy use the same paths as before.

## After every reboot

The key is a passphrase that is **not on the server**: a copied disk or a
provider snapshot is unreadable. After a reboot the site stays down until
someone unlocks it:

```
ssh root@<server>          # or the provider's console
citramac-vault open        # asks for the passphrase, then starts k3s
citramac-vault status
```

k3s and `citramac-autodeploy` carry a systemd condition that the four
directories are mounted, and k3s is not enabled at boot, so Postgres can never
start empty on the plain disk.

## Keys

- The passphrase is held by the owner, off the server. Losing it loses the
  data on that server; the off-server backups (`infra/vps/backup`) are encrypted
  to a separate key.
- Change it with `cryptsetup luksChangeKey /srv/citramac-vault.luks`.
- `/srv/citramac-vault.luks.header` is a header backup. With the passphrase it
  restores a damaged header. Keep a copy off the server. After changing the
  passphrase, take a new one (`cryptsetup luksHeaderBackup`), because the old
  backup still opens with the old passphrase.

## Setting up a server

```
apt-get install cryptsetup
citramac-autodeploy pause
citramac-vault setup 40G     # asks for the passphrase; copies the data in; restarts k3s
# check the site, record counts and uploaded files
citramac-vault purge-plain   # deletes the plain copies, overwrites free disk space
citramac-autodeploy resume
```

`setup` keeps the plain originals as `<dir>.plain` until `purge-plain`, which
is the rollback until then. `purge-plain` overwrites free space except a
10 GB margin for the other services on the server, so blocks in that margin
may still hold old plain data.

## Status

| Server | Encrypted | Plain copies purged |
|---|---|---|
| demo | 2026-12-09 | pending the owner storing the passphrase |
| live | not yet | — |
