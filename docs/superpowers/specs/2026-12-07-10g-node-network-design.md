# 10G node network (and Postgres placement): design

Date: 2026-12-07. Status: **planned, nothing bought yet.**

## Intent

What the user asked for:

- Future Postgres workloads on the cluster (backing the webserver). Is 2.5GbE enough, or is 10GbE fiber overkill?
- 10G is also wanted for its own sake: to play with and learn.

Conclusion reached with the user: go **10G SFP+ with a switch**, and make it the nodes' primary network. The reason is
not that Postgres needs the bandwidth (it doesn't). SFP+ costs about the same as 2.5GbE, teaches more, and replaces
the onboard NIC that hangs.

## Facts this is based on

- **The links are the bottleneck today, not the disks.** On 2026-12-07 dagakube02 was rebuilt on NVMe. Longhorn
  copied ~69 GB onto it in ~11 min:
  - eno1 received 112 MB/s on average, peaking at 123 MB/s, which is 1GbE line rate.
  - The NVMe was busy about 4.5% of the time.
  - n3's rebuild on 2026-12-03 (one source still on SATA) took the same time at the same rate. Every replica lands
    on the one rebuilding node, so its single 1GbE port caps any rebuild. How fast the source disks are hardly matters.
- **The onboard Intel I219-LM (`e1000e`) is flaky.** After a warm reboot it can hang ("Hardware Unit Hang"), and the
  node never gets on the network until it is power-cycled. This has happened on dagakube01 and dagakube03. That alone
  is reason to add a NIC.
- **What Postgres needs is latency, not bandwidth.**
  - A homelab webserver's database moves KB/s to a few MB/s.
  - Every commit waits for an fsync. On Longhorn that write goes to 3 replicas, 2 of them over the network.
  - Longhorn's own storage path adds far more latency than the wire does, so a faster NIC barely moves commit latency.
- **The NAS (DS420+) is 2× 1GbE.** Media/NFS traffic doesn't benefit: 10G between the nodes only speeds up
  node-to-node traffic (Longhorn, etcd, pod-to-pod, Postgres replication).

## Decision 1: Postgres placement (more important than the NIC)

Don't put Postgres on the 3-replica `longhorn` StorageClass *and* replicate it in Postgres. That writes every
change 9 times.

- **Use CloudNativePG** (operator; Argo CD app like the rest) with **node-local volumes**: one instance per node, and
  Postgres streaming replication handles HA. Two ways to get the volumes:
  - **Longhorn:** a dedicated StorageClass with `numberOfReplicas: 1` and `dataLocality: strict-local`.
  - **local-path-provisioner:** plain local volumes.
- **Network cost:** only the WAL replication stream crosses the network, which is small.
- **Latency:** commits get close to local NVMe latency. With synchronous replication they also wait one hop to the
  standby; decide sync vs. async when setting it up.
- **Backups:** CNPG's barman-cloud to S3 or the NAS. This also covers part of the README "Backups" TODO for that data.

## Decision 2: network hardware

Options compared (prices are rough, used market, late 2026):

| | 2.5GbE | 10G SFP+ (chosen) |
|---|---|---|
| Cards ×3 | Intel i226: ~$25 each | Mellanox/NVIDIA **ConnectX-4 Lx**: ~$30–50 each |
| Switch | 2.5G switch: ~$100–200 | **MikroTik CRS305** (4× SFP+: 3 nodes + 1 uplink, ~$150), or **UniFi USW-Aggregation** (8× SFP+, managed in the existing UniFi controller) |
| Cables | Cat6 | SFP+ **DAC** cables (~$15 each); fiber + SR optics also work |
| Rebuild of ~69 GB | ~4 min | ~1–2 min |

The total difference is small, so 2.5GbE was skipped.

Hardware notes:

- **SFP+ (DAC or fiber), not 10GBASE-T copper.** RJ45 10G cards and SFP+ RJ45 modules run hot. The M920s is a tiny
  case with little airflow.
- **ConnectX-4 Lx over ConnectX-3.** The 4 Lx draws less power and runs cooler, and its driver (`mlx5_core`) is in
  the stock Ubuntu kernel.
- **M920s slots take low-profile cards only.** Buy cards that come with a low-profile bracket. Check the riser/slot in
  your units before ordering.

## Decision 3: topology, a switch rather than a switchless mesh

Chosen: **a small SFP+ switch, and move the nodes' primary network onto 10G.**

- Each node gets one 10G port. The switch's 4th SFP+ port (or a 1G/2.5G RJ45 port) uplinks to the UCG, so the 10G
  ports sit on Lab VLAN 3 like everything else.
- Node IPs stay **192.168.3.11–13**: the address moves from `eno1` to the new interface. RKE2 `node-ip`, Canal,
  Longhorn, etcd and MetalLB then all use 10G with no extra configuration.
- The onboard I219 can be disabled in the BIOS, or left unconfigured as a spare. Either way, its hangs stop mattering.

Considered and not chosen: **switchless 3-node mesh.** Dual-port cards cabled in a triangle (n1–n2, n2–n3, n3–n1),
with no switch.

- **For:** cheaper, and a great routing exercise.
- **Against:**
  - Each node has a different address on each link, so it needs a loopback IP per node, static routes or OSPF
    (FRR), and RKE2/Canal pinned to the loopbacks.
  - Longhorn would either follow the node IP or need its "storage network" through Multus.
  - The nodes would still reach the LAN over the flaky I219.
  - A routing mistake can partition etcd.
- Worth revisiting purely as a learning project.

## Cutover plan (when the hardware arrives)

One node at a time, like the NVMe swaps (procedure in `cluster/rke2/README.md`):

1. Check the cluster is healthy, take an etcd snapshot to the NAS, and drain the node.
2. Power off, install the card, and cable it to the switch.
3. Boot, then move the static IP to the new interface:
   - `scripts/host-config.sh` defaults the interface to whichever one holds the default route (still `eno1` at this
     point), so run it with an override: `sudo IFACE=<new-if> ./scripts/host-config.sh dagakube0N 192.168.3.1N`.
   - Remove the `eno1` address from the old netplan file, so the IP isn't on two interfaces.
   - Update the node table in `cluster/rke2/README.md`, which lists `eno1`.
4. Check: link at 10000 Mb/s (`cat /sys/class/net/<if>/speed`), node Ready, Longhorn node ready, etcd healthy.
   Then uncordon.
5. After the last node: run an iperf3 pod-to-pod test, which should approach ~9.4 Gb/s. Compare the next Longhorn
   rebuild against the ~11 min baseline above.
6. Update the README Network section and the `lab-power-cycle` skill.
7. **Wake-on-LAN:** the NAS wakes the nodes by MAC, and the MACs are hard-coded in `NODES` in `nas/ups-wake.py`
   (currently the I219 MACs). ConnectX cards may not support WoL from soft-off. If they don't, keep WoL on the
   I219: leave it enabled in the BIOS and cabled, even if it's otherwise unused. If they do, update `NODES` and
   `nas/tests/test_ups_wake.py`, then redeploy the script to the NAS.

## Open questions

- Is it worth buying a switch with more SFP+ ports (USW-Aggregation) so a 10G NAS is possible later? The DS420+ has
  no PCIe slot, so that would need a new NAS.
- Should the I219 be dedicated to management/WoL, or disabled entirely?
- CNPG: which StorageClass option (Longhorn strict-local or local-path), and sync or async replication?
