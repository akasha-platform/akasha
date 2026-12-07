---
status: accepted
date: 2026-11-28
decision-makers: dhuy21
---

# TLS of the OpenStack APIs from OpenBao's PKI, on two VIPs

## Context and Problem Statement

Kolla-Ansible puts every OpenStack API behind HAProxy on `os-ctl01`; keepalived holds the
virtual addresses (VIPs) HAProxy listens on. Without TLS, Keystone's passwords and tokens
cross `br-mgmt` in clear text. Open question B4 asked whether the APIs get one VIP or two
(the architecture overview reserved `10.10.0.100` and `10.10.0.101`). Step 4 of P2 decides it, and how HAProxy
gets its certificate, before the first deployment (step 5).

What Kolla does, read in the source of the pinned commit `d9658dc` (VERIFIED):
* **One VIP** (`kolla_external_vip_address` equal to `kolla_internal_vip_address`, the
  default): HAProxy has no external frontend (`haproxy_enable_external_vip`), and the public
  endpoints are served on the internal VIP. TLS then follows `kolla_enable_tls_internal`.
* **Two VIPs:** HAProxy serves the internal endpoints on one and the public endpoints on the
  other. Both default to the interface `network_interface` (`mgmt`).
* **The internal VIP also carries MariaDB** (`database_address` is the internal FQDN, port
  3306).
* **Certificates:**
  * HAProxy reads one PEM file per VIP: `haproxy-internal.pem` and `haproxy.pem`, each with
    the certificate, its chain and the private key;
  * Kolla copies them from `kolla_certificates_dir` on the deployment host (the bastion) to
    `/etc/kolla/haproxy/` on the controller (`roles/loadbalancer/tasks/copy-certs.yml`);
  * `kolla_certificates_dir` is only read on the deployment host, as a source of copies;
  * with `kolla_copy_ca_into_containers`, the files in `<kolla_certificates_dir>/ca/` go into
    every container's trust store (`roles/service-cert-copy`).
* **`kolla-ansible certificates`** makes its own test CA and writes unencrypted keys. It is
  not used (ADR-0052).

Who calls the APIs:
* **On `br-mgmt`:** the OpenStack services themselves, the bastion (Kolla, the `openstack`
  CLI, OpenTofu at P3), and the laptop through the tailnet.
* **On `br-ext`, from P4:** the K3s VMs, through the OpenStack cloud provider and Cinder's CSI
  driver. The router keeps `ext` → `mgmt` closed until a rule is decided (ADR-0037).

## Decision Drivers

* A K3s VM, or anything on `br-ext`, must never reach MariaDB or an internal-only endpoint.
* Every API call is encrypted and its server authenticated by the lab's root CA (ADR-0044).
* The private key never reaches git or a disk of the laptop or the bastion, like Kolla's
  passwords (ADR-0052).
* Kolla's standard flow, so that upgrades and Kolla's own documentation still apply.
* The operator on the bastion gets no new power to mint certificates.

## Considered Options

* **VIPs:**
  * **two: internal `10.10.0.100`, external `10.10.0.101`**;
  * one: `10.10.0.100` for everything.
* **Where TLS is on:**
  * **between clients and both VIPs**;
  * on the external VIP only;
  * on both VIPs and between HAProxy and the services (back-end TLS).
* **The certificate's key:**
  * **issued by OpenBao's PKI, kept in OpenBao KV, copied to the bastion's tmpfs for a Kolla
    run**, as StackHPC does with its encrypted `haproxy-internal.pem`;
  * generated on `os-ctl01`, never leaving it: OpenBao signs a CSR, and Kolla is told the
    certificates are managed outside it (`kolla_externally_managed_cert`);
  * ACME from OpenBao through Kolla's `letsencrypt` containers, renewed on its own.
* **Who issues it:**
  * **the admin, from the laptop through the tunnel**;
  * the operator on the bastion, through a narrow PKI role.
* **How long it lives:**
  * **one year, with a warning 30 days before**;
  * 90 days.

## Decision Outcome

Chosen by the owner on 2026-11-28 (the options in bold). It answers open question B4.

* **Addresses and names** (Unbound on the router, A and PTR records, role `router_dns`):
  * `api-int.akasha.internal` → `10.10.0.100`, the internal VIP: the services, the bastion,
    MariaDB;
  * `api.akasha.internal` → `10.10.0.101`, the external VIP: the public endpoints only.

  Both VIPs live on `mgmt` of `os-ctl01`; keepalived holds both.
* **Kolla** (`infra/kolla/globals.d/`):
  * `kolla_internal_vip_address`, `kolla_external_vip_address`, `kolla_internal_fqdn`,
    `kolla_external_fqdn` as above;
  * `kolla_enable_tls_internal: true`, `kolla_enable_tls_external: true`; back-end TLS stays
    off. With one controller, HAProxy and the services are on the same VM;
  * `kolla_copy_ca_into_containers: true` and
    `openstack_cacert: /etc/ssl/certs/ca-certificates.crt` (Debian's bundle in the
    containers);
  * `kolla_certificates_dir: /run/akasha-kolla/certificates`, on the tmpfs of ADR-0052. With
    no copy there, Kolla's copy tasks fail and nothing is deployed without TLS.
* **The certificate:**
  * one certificate from the PKI role `server` (ADR-0046):
    * names `api.akasha.internal` (common name) and `api-int.akasha.internal`;
    * IP addresses `10.10.0.100` and `10.10.0.101`;
    * EC P-256, one year;

    It serves both VIPs: `haproxy.pem` and `haproxy-internal.pem` have the same content.
  * **Issued by the admin from the laptop**, through the tunnel of runbook `openbao-pki.md`,
    once a year. OpenBao's answer is piped straight into a KV v2 secret
    `kv/kolla/tls/haproxy` (the certificate, the issuing CA, the key, the expiry). The key
    passes through the laptop's memory only, never its disk.
  * **The operator** may read `kv/kolla/tls/*`, nothing else there: no create, no update. It
    gets no PKI permission.
* **`akasha-kolla-passwords read`** also writes, on the tmpfs:
  * `certificates/haproxy.pem` and `certificates/haproxy-internal.pem`: the certificate, the
    intermediate and the key, mode `0600`;
  * `certificates/ca/akasha-root-ca.crt`: the public root from `infra/pki/`.

  Before writing them, it checks four things:
  * the chain verifies against the root;
  * the key matches the certificate;
  * the certificate holds both names and both addresses;
  * the certificate has not expired. Below 30 days it warns; once expired it refuses.

  `clean` already empties the tmpfs.
* **Renewal**, before the warning becomes a refusal:
  * the admin issues a new certificate into the same secret, a new KV version;
  * then a Kolla run puts it in HAProxy (`read`, then
    `kolla-ansible reconfigure -t loadbalancer`).
* **Unchanged:**
  * the router's `ext` → `mgmt` stays closed. A rule from `br-ext` to `10.10.0.101` on the API
    ports only is proposed at P4, when the K3s VMs need it;
  * the laptop does not trust the root (ADR-0047). The `openstack` CLI runs on the bastion,
    which does.

### Consequences

* Good, because nothing on `br-ext` will ever need a path to `10.10.0.100`: MariaDB and the
  internal endpoints stay on `br-mgmt` only, whatever rule P4 opens.
* Good, because every API call, between services too, is HTTPS, checked against the lab's
  root.
* Good, because the key follows the passwords' path: OpenBao, then the bastion's tmpfs for a
  run. The design and its checks already exist (ADR-0052).
* Good, because it is Kolla's standard flow: Kolla copies the files and restarts HAProxy
  when they change.
* Bad, because the key also lives on `os-ctl01`'s disk (`/etc/kolla/haproxy/`), where HAProxy
  reads it. Every option has this.
* Bad, because one certificate serves both VIPs: its key opens both. They are on the same VM
  anyway.
* Bad, because the operator can read the key; root on the bastion during a run could copy it,
  as it could the passwords (ADR-0052).
* Bad, because renewal is by hand once a year. The helper's warning and refusal make a
  forgotten renewal visible at the next Kolla run, not when clients fail.
* Neutral: one more address on `br-mgmt`, and one more frontend per API in HAProxy, with
  memory use near zero (INFERRED; measured with the rest in step 6).

### Confirmation

Step 4c, before any deployment:
* the router answers for both names, forward and reverse;
* the operator can read `kv/kolla/tls/haproxy` and can neither write it nor issue a
  certificate;
* `read` writes the three files on the tmpfs, and its checks pass. With a certificate that
  expires soon, or one of the wrong names, the checks fail (tested in a container);
* `clean` leaves the tmpfs empty.

Step 5, after the deployment:
* `openstack endpoint list` shows `https://api-int.akasha.internal:…` for the internal
  endpoints and `https://api.akasha.internal:…` for the public ones;
* `curl --cacert infra/pki/akasha-root-ca.crt` succeeds on both VIPs, and fails without
  `--cacert`;
* nothing listens on `10.10.0.101:3306`.

### Implementation (2026-11-28)

Code from PRs #95 and #96; applied on the lab on 2026-11-28. The checks before deployment
passed; those after it wait for step 5.

* **Stack `openbao`**, from the laptop through the tunnel:
  * the plan showed the policy `kolla-tls` and an in-place update of `operator_user`; the apply
    reported `1 added, 1 changed, 0 destroyed`, and a second plan was empty;
  * read back as admin: `kolla-tls` holds one rule, and the operator has `token_policies`
    `["operator","kolla-passwords","kolla-tls"]`, with its address binding and TTL unchanged.
* **The certificate**, issued by the admin in the same session, with the laptop's swap off:
  * written to `kv/kolla/tls/haproxy`, version 1, then `max_versions` 2;
  * `CN=api.akasha.internal`, issued by the akasha intermediate, with
    `DNS:api.akasha.internal, DNS:api-int.akasha.internal, IP:10.10.0.101, IP:10.10.0.100`;
  * valid until 2027-11-28;
  * the key never showed on the screen.
* **DNS** (`router.yml --tags dns`):
  * the dry run's diff added exactly the four records;
  * the first run reported `changed=2` (the file and Unbound's restart), the second
    `changed=0`;
  * from the bastion, both names and both addresses resolve forward and back.
* **The bastion** (`bastion.yml --tags toolchain,kolla_passwords`):
  * the first run reported `changed=2` (checkout `591a816` and the helper), the second
    `changed=0`;
  * the root-owned anchor `/usr/local/share/ca-certificates/akasha-root-ca.crt` has the same
    SHA-256 as `infra/pki/akasha-root-ca.crt`.
* **`read`:** it gave 107 passwords and "the APIs' certificate valid until 2027-11-28 (365
  days)". On the tmpfs, as `akasha`, mode `600`, are the six certificate files:
  * `haproxy.pem` holds the certificate and the intermediate, and is identical to
    `haproxy-internal.pem`;
  * `proxysql-cert.pem` verifies against the root through `proxysql-ca.pem`;
  * both keys match their certificates;
  * `ca/akasha-root-ca.crt` is the `lab_trust` copy.

  `clean` left the tmpfs empty.
* **Waiting for step 5,** the Confirmation items after deployment: HTTPS on both VIPs, the
  catalog's endpoints, ProxySQL's TLS, `OS_CACERT`, and nothing on `10.10.0.101:3306`.

### Implementation (2026-11-29): after the deployment

Checked after `kolla-ansible deploy` (ADR-0054, step 5e), in a Kolla session on the bastion
and from the laptop. Every Confirmation item after deployment passed.

* **The catalog:** each of the six services (Keystone, Nova, Neutron, Glance, Cinder,
  Placement) has an `internal` endpoint on `https://api-int.akasha.internal:<port>` and a
  `public` one on `https://api.akasha.internal:<port>`. There is no `admin` endpoint: Kolla
  no longer registers them (release note `drop-admin-endpoints`, VERIFIED).
* **The CLI over HTTPS:** the `openstack` CLI, with `clouds.yaml` from `read`, worked on the
  internal endpoint (cloud `kolla-admin-internal`) and on the public one (`kolla-admin`, a
  token issued). So the system CA bundle that `read` names is enough for `OS_CACERT`.
* **MariaDB:** `10.10.0.100:3306` answers and `10.10.0.101:3306` is closed. ProxySQL's
  STARTTLS on `api-int.akasha.internal:3306` presents `CN=api.akasha.internal`, issued by the
  akasha intermediate, and verifies against the root (`Verify return code: 0`).
* **From the laptop,** which does not trust the root (ADR-0047):
  * `curl --cacert infra/pki/akasha-root-ca.crt` gets Keystone's `v3.14` on both names;
  * without `--cacert`, curl refuses the certificate (error 60);
  * the laptop does not use the lab's DNS, so the names are given with `curl --resolve
    <name>:5000:<VIP>`. The runbook has the commands.

## Updates

* 2026-11-28, from the independent review of the code (P2 step 4b), with the owner's choices:
  * **MariaDB's TLS.** With internal TLS, Kolla also turns on TLS between the services and
    ProxySQL on the internal VIP (`database_enable_tls_internal`, VERIFIED in
    `group_vars/all/database.yml`). Without its files the first deployment stops. The owner
    chose to keep it on, with the same certificate. `read` also writes
    `proxysql-cert.pem` (the certificate), `proxysql-key.pem` and `proxysql-ca.pem` (the
    intermediate, as Kolla's release note `fix-proxysql-database-internal-tls` asks).
    Checked at step 5.
  * **Where the key lives on `os-ctl01`:** `/etc/kolla/haproxy/` and `/etc/kolla/proxysql/`,
    and the Docker volumes `letsencrypt_certificates`, which HAProxy always mounts, and
    `proxysql`. A rotation or a retirement of the controller covers all four.
  * **The KV secret** holds three fields: `certificate`, `issuing_ca`, `private_key` (not the
    expiry, which the certificate holds). It keeps two versions (`max_versions`): the current
    one and the one before, to go back. The operator can read every kept version.
  * **Expiry:** `read` warns from 30 days and refuses below 7 days, which stops every Kolla
    run until the admin issues a new certificate.
  * **Revocation is not enough.** No client in the lab fetches CRLs. After a leak, the
    certificate is replaced everywhere and the leaked KV version destroyed; it is also revoked,
    for the record.
  * **The laptop's swap** is off while the admin issues the certificate, as for the root CA's
    ceremonies (ADR-0044).
  * **Trust anchor:** `read` checks against the root-owned copy installed by `lab_trust`,
    not the toolchain user's checkout.
  * **Clients:** `kolla_admin_openrc_cacert` points to the system bundle, so that
    `admin-openrc.sh` and `clouds.yaml` carry the CA. Python's requests on the bastion would
    otherwise use certifi.
  * **Never `kolla-ansible --diff`:** Ansible would print the key and the passwords.
* 2026-12-07: the nodes' host firewall ([ADR-0065](0065-openstack-node-firewall.md)) drops 3306
  from the bastion: the Confirmation's ProxySQL checks (3306 closed on `.101`, STARTTLS on
  `api-int.akasha.internal:3306`) now run on `os-ctl01` (runbook `openstack-deploy.md`, section
  4), against Kolla's copy of the root.

## More Information

* Kolla-Ansible 2026.1, TLS: https://docs.openstack.org/kolla-ansible/2026.1/admin/tls.html
* The pinned commit's source: `ansible/group_vars/all/common.yml` (VIPs, FQDNs,
  `kolla_same_external_internal_vip`), `ansible/group_vars/all/haproxy.yml`,
  `ansible/roles/loadbalancer/tasks/copy-certs.yml`, `ansible/roles/service-cert-copy/`,
  `ansible/roles/letsencrypt/`.
* StackHPC, OpenBao for internal PKI with Kayobe:
  https://stackhpc-kayobe-config.readthedocs.io/en/stackhpc-2025.1/configuration/openbao.html
* Related: ADR-0006 (V1b topology), ADR-0037 (router), ADR-0044 (root CA), ADR-0046 (PKI role
  `server`), ADR-0047 (trust), ADR-0052 (tmpfs and helper).
