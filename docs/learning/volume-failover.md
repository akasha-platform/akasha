# Why a pod with a volume stays stuck when its worker dies

A Cinder volume of type `ReadWriteOnce` is attached to one VM at a time, like a USB disk plugged into
one computer. In step 4g-2b the worker holding it lost its power (`poweroff -ff`).

## What Kubernetes does by itself

1. After about 45 s it marks the node `NotReady`.
2. 5 minutes later it evicts the pod and starts a new one on the other worker.
3. The new pod needs the disk, which is still "plugged into" the dead worker. Kubernetes unplugs a
   disk only once no pod needs it there, and the old pod still looks like it runs: its last news,
   sent before the power went, said so, and nobody on the dead node can say otherwise.

So the new pod waits as long as the dead worker is off: 12 minutes in the test, forever in a real
outage at night. The "6 minutes" often quoted applies only once the old pod is known to be stopped.

## The taint `out-of-service`

A person (or a program) who **knows** the VM is off says so with a taint on the node:

```bash
kubectl taint nodes k3s-worker-1 node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
```

Kubernetes then deletes the old pod for good and unplugs the disk at once; Nova moves it to the
other worker. In the test the new pod was ready 25 s later, and no line of data was lost.

## When it is dangerous

If the VM is not really off (it hangs, or restarts), the disk is taken away while it may still
write: the filesystem can break. So the runbook checks first that Nova says `SHUTOFF`, and stops a
hung VM before the taint. Once the VM is back and `Ready`, the taint is removed by hand.

Doing this automatically, as production teams do, is open question B34.
