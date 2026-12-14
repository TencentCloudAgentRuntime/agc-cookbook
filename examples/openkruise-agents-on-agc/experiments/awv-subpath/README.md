# Two sandboxes sharing one AWV

[简体中文](README_zh.md) · [Main guide](../../README.md)

Tested on AGC on 2026-12-14 with one 1 GiB RWO AWV and AWV CSI 0.0.16. Kubernetes `subPath` selects a directory. Node placement still applies to the whole volume.

| Test | Observation |
| --- | --- |
| Ordinary Cube Pods, different subdirectories, same node | A became ready. The second CSI publish for B returned `AlreadyExists`. |
| Ordinary Cube Pods on different nodes | B stayed unready for 32 seconds. After B’s deletion request and A’s release, the pending publish proceeded. The 45.039 s placement wait reflected the controlled release timing. |
| One mount and a broker on a single node | Each warm Cube wrote 24 rows to its own same-named file. B performed 31 synchronous writes during A’s 6.198 s release. |
| Both released, volume back at `RemoteReady` | A new Cube on another node mounted the volume. Both hashes and all 145 B rows matched. |

In the broker experiment the privileged helper kept the full mount active for B after A released its directory. Moving the disk required all consumers to finish. No simultaneous multi-node writes to one AWV were demonstrated.

Use [one AWV per Agent](../../dynamic-awv/README.md) for independent placement with a shared template. Use [CFS directories](../../cfs-subpath/README.md) for concurrent access to the same filesystem from multiple nodes.
