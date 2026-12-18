# One headless KVM guest on insa (ADR-0033, ADR-0034): thin qcow2 overlay on a base image,
# cloud-init NoCloud seed, virtio NICs on host bridges, serial console only (a VGA adapter
# without any display), free page reporting.
#
# provider dmacvicar/libvirt 0.9.9 caveats handled here (open question A23):
# - the cloud-init ISO lives in the laptop's temp directory; when it disappears the provider
#   drops libvirt_cloudinit_disk from state and plans to recreate it (local only). The volumes
#   built from content ignore `create`, so that never replaces a disk or stops the VM.
# - every change of the domain is applied by shutdown, undefine, define and start: after an
#   apply, a second plan must show no change.
# - `autostart` is never managed here (changing it redefines the VM; the boot policy is in the
#   runbook, ADR-0033).

locals {
  meta_data = "instance-id: ${var.name}\nlocal-hostname: ${var.name}\n"
}

resource "libvirt_volume" "root" {
  name     = "${var.name}-root.qcow2"
  pool     = var.pool
  capacity = var.disk_gib * 1024 * 1024 * 1024

  target = {
    format = { type = "qcow2" }
    # Created 0600 root:root by default, which QEMU cannot open (provider issue #1379). The
    # overlay holds the VM's data, its SSH host keys included: private to QEMU's user, never
    # readable by other users of the school's host. Owner and group must be the ones libvirt
    # sets while the VM runs (qemu.conf user and group): any difference is a plan diff that
    # the provider cannot apply (volumes do not support update).
    permissions = {
      owner = tostring(var.qemu_uid)
      group = tostring(var.qemu_gid)
      mode  = "0600"
    }
  }

  backing_store = {
    path   = var.base_volume_path
    format = { type = "qcow2" }
  }
}

resource "libvirt_cloudinit_disk" "seed" {
  name           = "${var.name}-seed"
  user_data      = var.user_data
  meta_data      = local.meta_data
  network_config = var.network_config
}

resource "libvirt_volume" "seed" {
  name = "${var.name}-seed.iso"
  pool = var.pool

  target = {
    format = { type = "iso" } # "raw" makes libvirt detect iso and the apply fail (provider #1378)
  }

  create = {
    content = { url = libvirt_cloudinit_disk.seed.path }
  }

  lifecycle {
    # The ISO path is a local temporary file (A23); the seed is read once at first boot.
    ignore_changes = [create]
  }
}

resource "libvirt_domain" "this" {
  name        = var.name
  type        = "kvm"
  memory      = var.memory_mib
  memory_unit = "MiB"
  vcpu        = var.vcpus
  running     = true
  on_crash    = "restart"

  cpu = {
    mode = "host-passthrough"
    # Only when asked: a topology the guest sees, matching the host's sibling threads.
    topology = var.cpu_threads == null ? null : {
      sockets = 1
      dies    = 1
      cores   = var.vcpus / var.cpu_threads
      threads = var.cpu_threads
    }
  }

  cpu_tune = {
    vcpu_pin = [
      for i in range(var.vcpus) : {
        vcpu    = i
        cpu_set = var.vcpu_cpus == null ? var.cpu_set : tostring(var.vcpu_cpus[i])
      }
    ]
    emulator_pin = { cpu_set = coalesce(var.emulator_cpu_set, var.cpu_set) }
  }

  os = {
    type         = "hvm"
    type_arch    = "x86_64"
    type_machine = "q35"
  }

  features = {
    acpi = true # needed for a graceful shutdown
  }

  resource = { partition = var.partition }

  devices = {
    # vda: root overlay; vdb: optional data disk (a volume owned by the caller, ADR-0038);
    # then an optional raw block device of the host (ADR-0041); sda: cloud-init seed.
    disks = concat([
      {
        # Disks are referenced by file path, not as pool volumes: virt-aa-helper only adds
        # local file/block/dir sources to the VM's AppArmor profile and skips `volume` sources
        # (libvirt 11.3.0 add_file_path() + virStorageSourceIsLocalStorage()), so QEMU could
        # not open a volume-type disk (third start failure, 2026-11-21).
        source = { file = { file = libvirt_volume.root.path } }
        target = { dev = "vda", bus = "virtio" }
        driver = { name = "qemu", type = "qcow2", discard = "unmap" }
        # Declared, not probed: without it virt-aa-helper opens the overlay to find its backing
        # file, which its AppArmor profile forbids outside /var/lib/libvirt/images/; the error is
        # ignored, the base image is left out of the VM's profile and QEMU cannot open it
        # (libvirt 11.3.0 src/security/virt-aa-helper.c get_files(); first apply, 2026-11-21).
        backing_store = {
          format = { type = "qcow2" }
          source = { file = { file = var.base_volume_path } }
        }
      }],
      [for path in compact([var.data_disk_path]) : {
        source = { file = { file = path } }
        target = { dev = "vdb", bus = "virtio" }
        driver = { name = "qemu", type = "qcow2", discard = "unmap" }
      }],
      # A raw block device of the host: no host page cache (cache=none, io=native), discards
      # passed down to the LV.
      [for dev in compact([var.block_disk_path]) : {
        source = { block = { dev = dev } }
        target = { dev = var.data_disk_path == null ? "vdb" : "vdc", bus = "virtio" }
        serial = var.block_disk_serial
        driver = { name = "qemu", type = "raw", cache = "none", io = "native", discard = "unmap" }
      }],
      [{
        device    = "cdrom"
        read_only = true
        source    = { file = { file = libvirt_volume.seed.path } }
        target    = { dev = "sda", bus = "sata" }
      }],
    )

    interfaces = [
      for nic in var.interfaces : {
        mac    = { address = nic.mac }
        model  = { type = "virtio" }
        source = { bridge = { bridge = nic.bridge } }
        mtu    = nic.mtu == null ? null : { size = nic.mtu }
        # Frames with another source address are dropped on the host, at the VM's port (ADR-0073).
        filter_ref = nic.filter == null ? null : {
          filter     = nic.filter.name
          parameters = [for ip in nic.filter.ips : { name = "IP", value = ip }]
        }
      }
    ]

    # Headless: a serial console only (virsh console), no graphics, sound or USB.
    # The serial console is also written to a log on the host, so a boot can be read in full
    # (the console itself only shows what happens while someone is attached).
    serials = [{
      target = { port = 0 }
      log    = { file = "/var/log/libvirt/qemu/${var.name}-serial.log", append = "on" }
    }]

    # A VGA adapter but no `graphics`, so no display listener (ADR-0034): Debian's GRUB uses
    # gfxterm and resets the guest in a loop when there is no video device at all.
    videos = [{ model = { type = "vga" } }]

    controllers = [{ type = "usb", model = "none" }]

    # Lets on_crash act on a guest kernel panic (x86 gets no panic device by default).
    panics = [{ model = "isa" }]

    # Entropy from the host for the guest's early boot (key generation).
    rngs = [{ model = "virtio", backend = { random = "/dev/urandom" } }]

    mem_balloon = {
      model               = "virtio"
      free_page_reporting = "on"
      stats               = { period = 10 }
    }
  }

  update  = { shutdown = { timeout = 60 } }
  destroy = { shutdown = { timeout = 60 } }

  lifecycle {
    ignore_changes = [running] # the owner starts and stops VMs by hand after a host reboot
  }
}
