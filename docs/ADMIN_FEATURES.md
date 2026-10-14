# Administration features

This page covers the admin-only tabs under **Settings**, plus the related security and deployment notes. Every endpoint below requires an administrator. Each change is written to the audit log (the `audit_logs` table and `app.log`) without any secret values.

- [Python Packages](#python-packages)
- [Roles & Collections](#roles--collections)
- [Credentials & Files](#credentials--files)
- [Operation log and jobs](#operation-log-and-jobs)
- [Network & DNS](#network--dns)
- [Playbook runs: inventory and Operation Mode](#playbook-runs-inventory-and-operation-mode)
- [Security model](#security-model)
- [Deployment notes (Docker / LXC)](#deployment-notes-docker--lxc)

---

## Python Packages

**Settings → Python Packages** manages the packages of the Python interpreter that runs `ansible-playbook`. This is the interpreter Ansible modules and collections import from, such as `oci` for `oracle.oci`.

- **List / search** the installed packages. **Check for updates** lists outdated packages; the result is cached for 10 minutes.
- **Install**, **upgrade** or **uninstall** a package. You can give a name with an optional version specifier, for example `oci==2.160.0` or `requests>=2.31`.
- pip always runs as `<interpreter> -m pip …` with an argument list, never through a shell. Names and versions are validated, and URLs, paths, extra index options and other pip flags are rejected.
- An install can run for up to 15 minutes. It runs as a background job and its output streams into the Operation log.

API: `GET /api/admin/packages/environments`, `GET /api/admin/packages`, `GET /api/admin/packages/outdated`, `POST /api/admin/packages/install`, `POST /api/admin/packages/uninstall`.

## Roles & Collections

**Settings → Roles & Collections** installs Ansible Galaxy content.

- **Install target.** This is where the UI installs roles and collections.
  - *Shared* (the default) is `BASE_PATH/galaxy/roles` and `BASE_PATH/galaxy/collections`.
  - *User* is `~/.ansible/roles` and `~/.ansible/collections`.
- Playbook runs search these paths automatically. `ansible.cfg` and environment paths come first, then the UI target, then Ansible's defaults. A role installed here can be used by the very next run.
- **Roles** must be named `namespace.role`, with an optional version. **Collections** must be named `namespace.collection`, with an optional version.
- Only content inside the install target can be removed from the UI. Content provided by the system or by `ansible.cfg` is listed read-only.

API: `GET /api/admin/galaxy/overview`, `PUT /api/admin/galaxy/target`, `GET /api/admin/galaxy/roles`, `POST /api/admin/galaxy/roles/install`, `POST /api/admin/galaxy/roles/remove`, `GET /api/admin/galaxy/collections`, `POST /api/admin/galaxy/collections/install`, `POST /api/admin/galaxy/collections/remove`.

## Credentials & Files

**Settings → Credentials & Files** is a small file manager for SSH keys, OCI configs and similar files. It can only reach the allowlisted roots below.

| Root | Path | Notes |
|------|------|-------|
| `app` — Application secret store | `$DB_DIR/secrets` | Recommended. Private (0700) and kept in the data volume. |
| `oci` — OCI CLI/SDK directory | `~/.oci` | *Privileged*: writes need explicit confirmation. |
| `ssh` — SSH directory | `~/.ssh` | *Privileged*: writes need explicit confirmation. |

More roots can be added with the `CREDENTIAL_EXTRA_ROOTS` environment variable, which takes a JSON list:

```bash
CREDENTIAL_EXTRA_ROOTS='[{"id":"kube","label":"Kube configs","path":"/srv/kube","privileged":true}]'
```

Rules enforced on the server:

- Paths are relative to a root. Absolute paths, `..`, hidden traversal and symlinks are refused. Every path component is opened with `O_NOFOLLOW` relative to the root's directory handle.
- Uploads and edits are limited to 1 MB, and the editor only shows files up to 256 KB. Folders can be nested at most 6 levels deep.
- Allowed permissions are `0600`, `0400`, `0640` and `0644` for files, and `0700`, `0750` and `0755` for folders. New files default to `0600`.
- Private-key contents are never returned in a listing. Viewing or downloading a private key needs an extra confirmation. Deleting a file requires typing its name.

### Using saved keys in playbooks

Keys stored here (in the `app`, `ssh` and `oci` roots, up to 3 folders deep) appear in the **Saved** list of `public_key` / `private_key` fields on the playbook page. Users who can run playbooks see their names and fingerprints, but cannot read private keys. At run time the server reads the file and either passes its text or writes it to a 0600 temporary file for the run.

### OCI setup wizard

The wizard writes `~/.oci/config` (or a config in the secret store) from:

- tenancy, user and region;
- an uploaded or existing API key.

It works out the key fingerprint for you. **Validate** checks the config without printing the key. You can also save the config path that playbooks should use: the OCI playbook config (`GET/PUT /api/admin/credentials/oci/playbook-config`) sets `OCI_CONFIG_FILE` for runs.

## Network & DNS

**Settings → Network & DNS** edits the DNS resolver of the container the app runs in (`/etc/resolv.conf`). New playbook runs, pip installs and Galaxy downloads use it.

- **DNS servers:** up to 3, IPv4 or IPv6, asked in order. There are presets for Cloudflare, Google and Quad9.
- **Search domains:** up to 6. They are appended to short names (`web01` → `web01.example.com`).
- **Options:** rotate, EDNS0, single-request-reopen, TCP, timeout, attempts and ndots. Options the UI can't set but the server allows (`trust-ad`, `no-aaaa`, …) are kept. Any other option already in the file is removed on the next apply; the page says so before you apply.
- **Test before applying:** *Test servers* asks each server directly and shows its answer and time, next to the current system resolver.
- **Applying:** the new servers are tested first. If none of them resolves the test name, applying needs a typed confirmation, so a typo can't silently break DNS for every run.
- **Backups:** the previous file is backed up (`$DB_DIR/backups/resolv`, last 10), and *Previous versions* restores one. Every change is written to the audit log.

**Keep these settings** saves the settings in the data volume (`$DB_DIR/network/dns.json`). Ansible UI re-applies them every time it starts, including after Docker re-creates the container (`docker compose up`, image rebuilds) or Proxmox rewrites the file. On Proxmox it also creates `/etc/.pve-ignore.resolv.conf`.

Without it, how long a change lasts depends on where the app runs; the banner at the top of the tab says which applies:

| Where | What happens to the change |
|------|-----------------------------|
| Proxmox LXC | Proxmox rewrites the file from the CT's DNS settings (`pct set <id> --nameserver …`) on every start. Tick **Keep after container restart** to create `/etc/.pve-ignore.resolv.conf`, which stops that. Otherwise, change DNS in the CT's Proxmox settings. |
| Docker | Docker manages the file. Changes survive a restart but not a re-create. Either tick **Keep these settings**, or set `dns:` in `docker-compose.yml`. Keep `127.0.0.11` (Docker's internal resolver) first only if the app must resolve other containers by name; it forwards to the `dns:` servers, so a dead server there slows every lookup. |
| systemd-resolved | The file is a symlink to the resolved stub and is not edited here; use `resolvectl` / `resolved.conf`. |
| Host / VM | Changes are permanent. |

Security:
- Only the resolver file is written; its path is fixed and can't be changed through the API.
- Input is limited to IP addresses, domain names and an allow-list of options, so nothing else can be injected into the file.
- The API is admin only: `GET/PUT /api/admin/network/dns`, `POST /api/admin/network/dns/test`, `POST /api/admin/network/dns/restore`.

## Operation log and jobs

Package and Galaxy operations run as background **jobs**. The **Operation log** button (in each tab) opens a floating window that can be moved and minimised. It works even when nothing is running, and it shows:

- live output (Server-Sent Events, resumed after reconnects);
- the job's status;
- a **Cancel** button;
- recent jobs.

The last 50 jobs are kept.

API: `GET /api/admin/jobs`, `GET /api/admin/jobs/{id}`, `GET /api/admin/jobs/{id}/stream`, `POST /api/admin/jobs/{id}/cancel`.

## Playbook runs: inventory and Operation Mode

These settings are not admin-only, but they are worth knowing when you prepare playbooks.

**Inventory source and file.** In *Run Settings*, choose **Source** first and then the inventory **file**:

- **Playbook**: files inside the playbook directory.
- **Master**: files next to the configured master inventory.

The server lists only files that parse as an INI or YAML inventory. Runs and schedules send the choice as `inventory_file`, and the server accepts it only if it is one of the discovered files. Any other value fails the run before Ansible starts, so an invalid path can never silently fall back to Ansible's implicit localhost. To provide several environments, put the files in the playbook directory, for example `inventory.ini` and `envs/staging.yml`. They will show up in the list.

**Operation Mode.** A select named `operation_mode` (or the field named in `metadata.mode_field`) is shown as a separate bar of buttons above the other variables. To limit a field to certain modes, open the field in the **Form Builder** and use **Visibility rules → Show in Operation Mode**. This saves a rule like:

```yaml
dependencies:
  - {action: show, source_field: operation_mode, operator: in, value: [create, update]}
```

Fields hidden by a rule are disabled and are not sent to the playbook.

## Security model

- **No root and no sudo.** The web app runs as an unprivileged user. Packages go into the app's own Python environment and Galaxy content into `BASE_PATH/galaxy` or the user's `~/.ansible`.
- **No general command execution.** Only fixed commands are run (`python -m pip`, `ansible-galaxy`, `ansible-playbook`). They are built as argument lists from validated input and never passed through a shell.
- **No arbitrary paths.** File access is limited to the allowlisted roots, and inventory files must be discovered by the server.
- **Secrets stay hidden.**
  - Password and secret variables are masked in the browser.
  - Extra-vars are redacted in history, status logs, API responses and audit entries.
  - Secret values are scrubbed from live output and log files, even when a task echoes them.
  - Private keys are never written to application logs or sent to the browser console.
- **RBAC.** The admin tabs and endpoints require the admin role. Execution streams, logs and cancellation are limited to the user who started the run, or to an admin.

## Deployment notes (Docker / LXC)

- **Read-only `~/.oci` mount.** If the OCI directory is bind-mounted read-only (as in the Proxmox LXC deployment, where `/root/.oci` is a read-only bind of the host's secret folder), the Credentials tab shows it as read-only. Store new files in the *Application secret store*, or make the mount writable on the host.
- **IPv6 timeouts.** If pip or Galaxy downloads hang in a container without IPv6, prefer IPv4 by adding `precedence ::ffff:0:0/96 100` to `/etc/gai.conf`.
- **Docker under AppArmor.** Some Docker and AppArmor combinations block `socketpair()`, which asyncio subprocesses need, so playbook runs fail with `PermissionError`. Possible fixes:
  - run the container with a profile that allows it (`security_opt: [apparmor=unconfined]` or a custom profile);
  - use the LXC deployment.
- **Restarts.** Runs that are interrupted by a restart are marked `server_restart` in history when the app starts again. Their process groups are terminated on a clean shutdown.
