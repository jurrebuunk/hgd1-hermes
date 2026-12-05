---
name: homelab
description: Use for anything about Jurre's homelab hgd1 - hosts, k3s/Kubernetes, Flux, Ceph, S3, network, VLANs, firewall, DNS, domains (buunk.org, lan.buunk.org), WARP/Cloudflare, Keycloak, Postgres, the apps running on it, deploys, addresses or credentials' locations. Read the live docs before answering or acting.
version: 1.0.0
author: hgd1-hermes
---

# The hgd1 homelab

Jurre's homelab at site **hgd1** is documented in three sites, each covering only what its repo owns. They are public and kept up to date, so **fetch the page you need instead of answering from memory**. Fetch the raw markdown (cleanest to read):

```sh
curl -fsSL https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/hosted-applications.md
```

You run on this cluster yourself: your pod is in namespace `hermes-bitch` on k3s, managed by Flux from the repo `hgd1-hermes`.

## Where to look

- **Something is broken:** that site's `operate/troubleshooting.md`, then the relevant concept page.
- **An address, port, VLAN or hostname:** `reference/addresses.md` (cluster or network), `reference/routes.md` (k8s, public hostnames).
- **What runs where, and its version:** k8s `reference/hosted-applications.md`, cluster `reference/host-services.md`.
- **Which repo owns what:** cluster `reference/repositories.md`.
- **How to change something:** the `how-to/` pages; for the router or switch, the network `operate/` pages.
- **Where a credential lives:** each site's `reference/credentials.md` (locations only; secrets are never in the docs).

The list below is from 2026-12-05. A page may have moved or been added since: if a link gives 404, or you don't find a topic, read the site's sitemap.xml. A site URL `https://jurrebuunk.github.io/<repo>/<path>/` is the markdown file `docs/<path>.md` (or `docs/<path>/index.md` for a section).

## Rules from the docs

- `inventory.nix` in `nix-hgd1-cluster` is the source of truth for hosts and addresses; if the docs disagree with it, the docs are wrong.
- A change on k3s is a commit: Flux applies `main` within minutes. Never `kubectl apply` something Flux owns.
- Secrets never go in Git unencrypted (sops) or in the docs.
- When you tell Jurre something from the docs, link the page on the site (not the raw URL).

## Pages

### Cluster: `nix-hgd1-cluster`

The three NixOS hosts hgd1-hv01..03, Ceph, S3 (s3.lan.buunk.org), the microVMs, the k3s nodes, monitoring (mon.lan.buunk.org), remote access over Cloudflare WARP, the Platform API (clusterd, api.lan.buunk.org) and the labctl CLI.

Site: https://jurrebuunk.github.io/nix-hgd1-cluster/ · pages list: https://jurrebuunk.github.io/nix-hgd1-cluster/sitemap.xml

- [hgd1 Cluster](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/index.md) `index.md`
- [Get started](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/get-started/index.md) `get-started/index.md`
- [Get access](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/get-started/access.md) `get-started/access.md`
- [Your first change](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/get-started/first-change.md) `get-started/first-change.md`
- [Tour of the repo](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/get-started/repository.md) `get-started/repository.md`
- [Architecture](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/index.md) `concepts/index.md`
- [Platform API](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/api.md) `concepts/api.md`
- [Ceph](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/ceph.md) `concepts/ceph.md`
- [Hosts](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/hosts.md) `concepts/hosts.md`
- [k3s](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/k3s.md) `concepts/k3s.md`
- [Monitoring](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/monitoring.md) `concepts/monitoring.md`
- [Host network](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/network.md) `concepts/network.md`
- [Remote access](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/remote-access.md) `concepts/remote-access.md`
- [S3 endpoint](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/s3.md) `concepts/s3.md`
- [VMs](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/concepts/vms.md) `concepts/vms.md`
- [How-to guides](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/index.md) `how-to/index.md`
- [Create an S3 user](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/create-s3-user.md) `how-to/create-s3-user.md`
- [Deploy a change](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/deploy.md) `how-to/deploy.md`
- [Manage secrets](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/manage-secrets.md) `how-to/manage-secrets.md`
- [Manage VMs](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/manage-vms.md) `how-to/manage-vms.md`
- [Restart k3s nodes](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/restart-k3s-nodes.md) `how-to/restart-k3s-nodes.md`
- [Roll back](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/roll-back.md) `how-to/roll-back.md`
- [Update dependencies](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/update-dependencies.md) `how-to/update-dependencies.md`
- [Use the CLI](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/how-to/use-the-cli.md) `how-to/use-the-cli.md`
- [Operate](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/operate/index.md) `operate/index.md`
- [Disaster recovery](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/operate/disaster-recovery.md) `operate/disaster-recovery.md`
- [Disk replacement](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/operate/disk-replacement.md) `operate/disk-replacement.md`
- [Host maintenance](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/operate/host-maintenance.md) `operate/host-maintenance.md`
- [Troubleshooting](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/operate/troubleshooting.md) `operate/troubleshooting.md`
- [Reference](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/index.md) `reference/index.md`
- [Addresses](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/addresses.md) `reference/addresses.md`
- [API reference](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/api.md) `reference/api.md`
- [CLI reference](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/cli.md) `reference/cli.md`
- [Credentials](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/credentials.md) `reference/credentials.md`
- [Files](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/files.md) `reference/files.md`
- [Firewall](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/firewall.md) `reference/firewall.md`
- [Glossary](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/glossary.md) `reference/glossary.md`
- [Host services](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/host-services.md) `reference/host-services.md`
- [Inventory fields](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/inventory.md) `reference/inventory.md`
- [Repositories](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/repositories.md) `reference/repositories.md`
- [Roadmap](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/roadmap.md) `reference/roadmap.md`
- [Scripts](https://raw.githubusercontent.com/jurrebuunk/nix-hgd1-cluster/main/docs/reference/scripts.md) `reference/scripts.md`

### Kubernetes: `hgd1-k8s`

What runs on k3s: Flux GitOps, public access (tunnel hgd1-apps), internal apps over WARP (tunnel hgd1-internal), Postgres (CloudNativePG), Keycloak (auth.buunk.org), monitoring of pods, and how an app gets onto the cluster; plus the list of hosted applications.

Site: https://jurrebuunk.github.io/hgd1-k8s/ · pages list: https://jurrebuunk.github.io/hgd1-k8s/sitemap.xml

- [hgd1 Kubernetes](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/index.md) `index.md`
- [Get started](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/get-started/index.md) `get-started/index.md`
- [Get access](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/get-started/access.md) `get-started/access.md`
- [Your first change](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/get-started/first-change.md) `get-started/first-change.md`
- [Tour of the repo](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/get-started/repository.md) `get-started/repository.md`
- [Concepts](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/index.md) `concepts/index.md`
- [GitOps](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/gitops.md) `concepts/gitops.md`
- [Internal access](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/internal-access.md) `concepts/internal-access.md`
- [Keycloak](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/keycloak.md) `concepts/keycloak.md`
- [Monitoring](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/monitoring.md) `concepts/monitoring.md`
- [Postgres](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/postgres.md) `concepts/postgres.md`
- [Public access](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/public-access.md) `concepts/public-access.md`
- [Web UI](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/concepts/web-ui.md) `concepts/web-ui.md`
- [How-to guides](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/index.md) `how-to/index.md`
- [Add a database](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/add-a-database.md) `how-to/add-a-database.md`
- [Build an app](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/build-an-app.md) `how-to/build-an-app.md`
- [Manage secrets](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/manage-secrets.md) `how-to/manage-secrets.md`
- [Publish an app](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/publish-an-app.md) `how-to/publish-an-app.md`
- [Publish an internal app](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/how-to/publish-an-internal-app.md) `how-to/publish-an-internal-app.md`
- [Operate](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/operate/index.md) `operate/index.md`
- [Troubleshooting](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/operate/troubleshooting.md) `operate/troubleshooting.md`
- [Reference](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/index.md) `reference/index.md`
- [Components](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/components.md) `reference/components.md`
- [Credentials](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/credentials.md) `reference/credentials.md`
- [Glossary](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/glossary.md) `reference/glossary.md`
- [Hosted applications](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/hosted-applications.md) `reference/hosted-applications.md`
- [reference/roadmap.md](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/roadmap.md) `reference/roadmap.md`
- [Routes and apps](https://raw.githubusercontent.com/jurrebuunk/hgd1-k8s/main/docs/reference/routes.md) `reference/routes.md`

### Network: `hgd1-network`

The OPNsense router hgd1-fw01, the Aruba switch hgd1-sw01, the VLANs (10 mgmt, 20 infra, 30 storage, 40 k8s, 100 users), the firewall between them, DNS (Unbound) and NTP.

Site: https://jurrebuunk.github.io/hgd1-network/ · pages list: https://jurrebuunk.github.io/hgd1-network/sitemap.xml

- [hgd1 Network](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/index.md) `index.md`
- [Get started](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/get-started/index.md) `get-started/index.md`
- [Get access](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/get-started/access.md) `get-started/access.md`
- [Your first change](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/get-started/first-change.md) `get-started/first-change.md`
- [Tour of the repo](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/get-started/repository.md) `get-started/repository.md`
- [Concepts](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/concepts/index.md) `concepts/index.md`
- [Network design](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/concepts/design.md) `concepts/design.md`
- [DNS and time](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/concepts/dns-and-time.md) `concepts/dns-and-time.md`
- [How-to guides](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/how-to/index.md) `how-to/index.md`
- [Add a DNS override](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/how-to/add-dns-override.md) `how-to/add-dns-override.md`
- [Add a firewall rule](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/how-to/add-firewall-rule.md) `how-to/add-firewall-rule.md`
- [Change a switch port](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/how-to/change-switch-port.md) `how-to/change-switch-port.md`
- [Operate](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/operate/index.md) `operate/index.md`
- [Rebuild the network](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/operate/rebuild.md) `operate/rebuild.md`
- [Router and switch](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/operate/router-and-switch.md) `operate/router-and-switch.md`
- [Troubleshooting](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/operate/troubleshooting.md) `operate/troubleshooting.md`
- [Reference](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/index.md) `reference/index.md`
- [Addresses](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/addresses.md) `reference/addresses.md`
- [Credentials](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/credentials.md) `reference/credentials.md`
- [Firewall](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/firewall.md) `reference/firewall.md`
- [Glossary](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/glossary.md) `reference/glossary.md`
- [reference/roadmap.md](https://raw.githubusercontent.com/jurrebuunk/hgd1-network/main/docs/reference/roadmap.md) `reference/roadmap.md`
