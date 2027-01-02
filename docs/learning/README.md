# Learning notes

Short explanations of how the lab works, written from the owner's questions: one topic per file,
plain words, an example. They explain; the decisions and their reasons are in the
[ADRs](../adr/README.md), the commands in the [runbooks](../runbooks/README.md).

| Note | Answers |
|---|---|
| [network-path.md](network-path.md) | How does a command typed on the laptop reach `os-ctl01`? What is `tailscale0`? |
| [credentials.md](credentials.md) | Which key opens what? Who holds the temporary token, and for how long? |
| [opentofu.md](opentofu.md) | Which files does `tofu` read? What is in a plan file? What is the state? |
| [firewalls.md](firewalls.md) | Why two firewalls on one path? What happens when a rule set locks us out? |
| [kubernetes-basics.md](kubernetes-basics.md) | What is a cluster? A manifest, a chart, Helm? Why so many pods? Why programs that talk to OpenStack? What is a volume, a StorageClass? How does a connection from the laptop reach a pod? |
| [k3s-vms.md](k3s-vms.md) | What are the server and the workers? Why a floating IP? Where are the disks? What happens during an upgrade? |
| [backups.md](backups.md) | K3s already takes snapshots of etcd: what is restic for? How does a restore work? Why two tokens? |
| [nested-swap-panic.md](nested-swap-panic.md) | Why did a compute panic? What are swap and async page faults? Why does a VM inside a VM matter? |
| [alert-order.md](alert-order.md) | Why does one cause send one message, not a dozen? Why do alerts wait different times? Why is a 401 a good answer? |
| [volume-failover.md](volume-failover.md) | Why does a pod with a volume stay stuck when its worker dies? What does the `out-of-service` taint do, and when is it dangerous? |
| [hung-node.md](hung-node.md) | What changes when a node hangs instead of dying? Who notices it, and when? Why is its clock late afterwards? |
| [live-migration.md](live-migration.md) | How does a running VM move to another computer? What stops, and for how long? Why may only the admin do it? |
| [promql-or.md](promql-or.md) | Why did `a or b` return only `a`? How to ask Prometheus for two metrics at once? |
