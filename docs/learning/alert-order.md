# Why some alerts wait longer than others

When the link from the home node to the lab breaks, every check of the lab fails at once: the
node exporters, the OpenStack exporter, the probe of K3s' API. Without care, Discord would receive
a dozen messages for one cause.

## Inhibition

Alertmanager can drop an alert while another one is firing ("inhibition"). The rules say, for
example: while `LabUnreachable` fires, drop every `TargetDown` of the lab and `K3sApiDown`. One
message, the cause, instead of a dozen symptoms.

## The catch: the cause must fire first

Alertmanager only drops an alert if the cause is already firing when the symptom arrives. Each
rule has a `for`: how long its condition must stay true before it fires.

| Alert | `for` | Fires, after the link breaks at minute 2 |
|---|---|---|
| `InsaUnreachable` | 1 min | minute 3 |
| `LabUnreachable` | 2 min | minute 4 |
| `K3sApiDown` | 3 min | minute 5 |
| `TargetDown` | 5 min | minute 7 |

With `K3sApiDown` at 2 minutes, it would fire at minute 4 on the same evaluation as
`LabUnreachable`: which one reaches Alertmanager first is luck. At 3 minutes, the cause always
leads. `rules_test.yml` checks this order with `promtool test rules`, so a change of one `for`
that breaks it fails the role before Prometheus loads it.

## Why 401 counts as "up"

K3s' API refuses requests without a token (`--anonymous-auth=false`) and answers 401 before it
looks at the path. The home node keeps no token of the cluster, so the probe proves two things: the
API process answers, and it shows a certificate signed by K3s' CA for `k8s.akasha.internal`. It
cannot prove that the API is ready; the node exporters and the kubectl checks of the runbooks
cover the rest.
