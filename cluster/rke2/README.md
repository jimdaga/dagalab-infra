# RKE2 on Ubuntu

Three identical bare-metal nodes (Lenovo M920s: i7-9700, 30 GB RAM, 1 TB NVMe on dagakube01/03 since 2026-12, dagakube02 still a 512 GB SATA SSD until its NVMe arrives, Ubuntu 26.04 LTS), all servers: HA etcd, with workloads scheduled on all three. AppArmor stays enabled.

| Node | IP | NIC |
|------|----|-----|
| dagakube01.lab.internal | 192.168.3.11 | eno1 |
| dagakube02.lab.internal | 192.168.3.12 | eno1 |
| dagakube03.lab.internal | 192.168.3.13 | eno1 |

## Node prep (each node)

1. Install Ubuntu Server. Check that the root LV uses the whole disk; the installer defaults to 100 GB. If it doesn't:
   `sudo lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv`
2. Set the hostname, domain, and static IP: `sudo ./scripts/host-config.sh dagakube0N 192.168.3.1N` (from the repo root).
3. Run `sudo ./cluster/rke2/node-prep.sh`. It:
   - installs Longhorn and NFS prerequisites (open-iscsi, nfs-common, cryptsetup), enables iscsid, and loads `iscsi_tcp` / `dm_crypt`
   - disables multipathd (no SAN; it interferes with Longhorn devices)
   - disables ufw, which conflicts with Canal
   - turns swap off and removes `/swap.img`
   - raises inotify limits
   - pins the kernel to 7.0.0-38 (see [Kernel pin](#kernel-pin)); reboot afterwards

## Install

On Ubuntu, `get.rke2.io` installs the tarball to `/usr/local` and sets up the `rke2-server` systemd unit. The version is pinned in `RKE2_VERSION` below. Bump it deliberately, and keep `.tool-versions` kubectl within one minor version.

```bash
RKE2_VERSION=v1.36.5+rke2r1   # stable channel as of 2026-10

# dagakube01
sudo mkdir -p /etc/rancher/rke2 && sudo cp server-init.yaml /etc/rancher/rke2/config.yaml   # fill in token
curl -sfL https://get.rke2.io | sudo INSTALL_RKE2_VERSION=$RKE2_VERSION sh -
sudo systemctl enable --now rke2-server

# dagakube02, dagakube03 (after dagakube01 is Ready)
sudo mkdir -p /etc/rancher/rke2 && sudo cp server-join.yaml /etc/rancher/rke2/config.yaml   # fill in token + node-ip
curl -sfL https://get.rke2.io | sudo INSTALL_RKE2_VERSION=$RKE2_VERSION sh -
sudo systemctl enable --now rke2-server
```

The kubeconfig is `/etc/rancher/rke2/rke2.yaml` on dagakube01. On the bastion it lives at `~/.kube/config` (context `dagalab`) with `server: https://k8s.lab.internal:6443`, so moving to the kube-vip VIP later is only a DNS change.

## Notes

- RKE2 1.36+ installs **Traefik** by default. `rke2-traefik` and `rke2-traefik-crd` are disabled because envoy-gateway owns ingress and the Gateway API CRDs. Disabling the CRD chart after it has run leaves its CRDs behind; on a fresh cluster, delete the orphaned `*.traefik.io` / `gateway.networking.k8s.io` CRDs before installing envoy-gateway.
- Built: 2026-10-09 on v1.36.5+rke2r1, one 3-member etcd.

## Kernel pin

Since 2026-12-04 all nodes boot **7.0.0-38-generic**, with `linux-generic`, `linux-image-generic` and `linux-headers-generic` on `apt-mark hold`.

- **Why:** Ubuntu kernels from 7.0.0-42 crash .NET apps in containers: Jellyfin, ErsatzTV, Sonarr, Radarr, Prowlarr, Bazarr, Bookshelf.
  - **Symptoms:** pods exit 139, or the in-container s6 supervisor restarts the app silently. The node's kernel log shows `traps: .NET BGC[...] general protection fault ... in ld-musl-x86_64.so.1` (Alpine images) or `... in libc.so.6` (Debian images).
  - **Bug reports:** [Launchpad bug 2174483](https://bugs.launchpad.net/ubuntu/+source/linux/+bug/2174483); related: [dotnet/runtime#136603](https://github.com/dotnet/runtime/issues/136603).
  - **How it was found:** after the NVMe rebuilds, nodes on 7.0.0-44 logged dozens of these faults a day and Jellyfin restarted 89 times. A node on 7.0.0-38 logged none.
- **Effect:** apt still patches everything else, but no new kernel arrives, so kernel security fixes from 7.0.0-42 onwards are missing.
- **Applied by:** `node-prep.sh` on new nodes. To skip it: `PIN_KERNEL=none`.
- **Check:** `uname -r` on each node, and `apt-mark showhold`.
- **Count the faults:** `sudo journalctl -k --since -24h | grep -c 'general protection'`.
- **Removing it once a fixed kernel ships** (check the Launchpad bug), one node at a time:
  1. Drain the node.
  2. `sudo apt-mark unhold linux-generic linux-image-generic linux-headers-generic && sudo apt-get full-upgrade`
  3. Set `GRUB_DEFAULT=0` in `/etc/default/grub`, then `sudo update-grub`.
  4. Reboot, uncordon, and watch the fault count for a day.
  5. Do the remaining nodes, then drop the pin from `node-prep.sh`, this section and CLAUDE.md.
