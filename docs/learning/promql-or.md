# Why `a or b` can return only `a`

In step 4g-1c, the check asked Prometheus for
`probe_success{probe="k3s-api"} or probe_http_status_code{probe="k3s-api"}` and got only
`probe_success`.

## What `or` does

`or` is a set operator. It returns every series of the left side, then the series of the right
side whose labels match no series of the left side. To compare labels, PromQL leaves the metric
name out. The two probe metrics carry the same labels (`job`, `instance`, `probe`, …), so the
right side matched the left one and was dropped.

`promtool test rules` (3.13.5) shows it: with both series present, `probe_success or
probe_http_status_code` returns one sample.

## How to ask for two metrics at once

Select on the name itself, which keeps each series:

```promql
{__name__=~"probe_success|probe_http_status_code", probe="k3s-api"}
```

## Why the check still proved a 401

The blackbox module `k3s_api` accepts only `valid_status_codes: [401]`. A probe succeeds only if
the status is in that list, so `probe_success 1` means that the API answered 401.
