# How OpenTofu works here

## Which files it reads

All the `.tf` files of the **current directory**, as if they were one. Not the subdirectories, nor
the directories next to it: in `live/l3-k8s`, OpenTofu manages L3 only. The order comes from what
needs what (a VM refers to its port, so the port is created first), not from the files' names.

| Command | Does |
|---|---|
| `tofu plan -out=l3.plan` | compares code, state and reality; writes the plan; changes nothing |
| `tofu apply` | makes a **new** plan, asks `yes`, applies it |
| `tofu apply l3.plan` | applies exactly the plan that was reviewed; refuses it if the state moved since |

A second plan that says `No changes` proves that the lab matches the code.

## The state

OpenTofu's notebook: which object in OpenStack is which resource in the code. Without it, the next
run would create everything again. One notebook per layer, in AWS S3, encrypted before it leaves
the laptop, with a copy off AWS after every apply.

## Three conversations

```
                 ┌─► OpenBao on core    (SSH tunnel, 127.0.0.1:8200)   "open this data key"
laptop (tofu) ───┼─► OpenStack          (api.akasha.internal)          "create these VMs"
                 └─► AWS S3             (Internet, not through insa)   "keep this state"
```

| File | Tells it |
|---|---|
| `encryption.tf` | plans and states must be encrypted, with the key `tofu-l3` of OpenBao |
| `provider.tf` | where OpenStack is |
| `backend.tf` | the state is in S3 |

Addresses and secrets come from the terminal: `BAO_ADDR`, `BAO_TOKEN`, `OS_APPLICATION_CREDENTIAL_*`,
`AWS_PROFILE`. `AWS_PROFILE=akasha-l0` is the name of the owner's AWS user, not a layer: it reaches
the states of every layer.

## Inside an encrypted plan

A small **data key**, itself encrypted by OpenBao's key, and the content, encrypted by the data key.
OpenTofu sends only the small key to OpenBao, gets it back opened, and decrypts the content on the
laptop. OpenBao never sees the plan or the state.

Decisions: [ADR-0032](../adr/0032-ci-states-in-aws-s3.md),
[ADR-0067](../adr/0067-l2-state-bucket-encryption-and-credentials.md).
