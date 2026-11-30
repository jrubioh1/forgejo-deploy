# Deploying Forgejo and PostgreSQL on Gentoo Linux (Hardened / OpenRC)

This guide documents deploying **Forgejo** and **PostgreSQL** on **Gentoo Linux** using **Podman**, **OpenRC**, and the automated orchestration tools included in this repository.

---

## 1. Prerequisites on Gentoo

Install the required packages from Portage:

```bash
# Container runtime and utilities
emerge --ask app-containers/podman app-containers/podman-compose dev-vcs/git app-crypt/gnupg openssl

# (Optional) If using Apache as a Reverse Proxy
emerge --ask www-servers/apache
```

> **Note on SELinux (Gentoo Hardened):**  
> If your kernel has active SELinux (`id -Z` displays a SELinux context), the `:Z` flag on the volumes in `compose.yaml` automatically re-labels the `data/` and `postgres/` directories with the `container_file_t` type.

---

## 2. Interactive Setup and Deployment (`setup.py` / `setup.sh`)

1. Clone the repository on your Gentoo server (to any directory of your choice, e.g. your home directory or `/srv/forgejo-deploy`):
   ```bash
   git clone https://github.com/jrubioh1/forgejo-deploy.git
   cd forgejo-deploy
   ```

2. Run the interactive setup assistant (choose language Spanish or English):
   ```bash
   ./setup.sh
   # Or directly: python3 setup.py --en
   ```

3. The installer guides you through key architectural choices:
   - **Web Access Mode:**
     - **Option 1 (Direct):** Listens on `0.0.0.0:3000`. Direct access at `http://SERVER_IP:3000/`. No reverse proxy needed.
     - **Option 2 (Apache):** Listens on `127.0.0.1:3000`. Prompts for your public domain (e.g. `git.yourdomain.com`).
   - **PostgreSQL Database Mode:**
     - **Option 1 (Local):** Deploys a local PostgreSQL 18 container on this server with automated secure password generation.
     - **Option 2 (Host / Existing SSH Tunnel):** Connects to PostgreSQL already available on the host at `host.containers.internal:5432`.
     - **Option 3 (Remote on another server):** Connects via direct IP or creates a managed SSH tunnel.
   - **Security & OpenRC User (Rootless Podman):**
     - **Option 1 (Recommended):** Creates a dedicated unprivileged system user without login (`forgejo`) with `/sbin/nologin` and subordinate UID/GID ranges in `/etc/subuid` and `/etc/subgid`.
     - **Option 2:** Uses an existing unprivileged user on the system.

---

## 3. Security Model: Privilege Dropping in OpenRC

Even though OpenRC starts as `root` (PID 1) during system boot:
1. **Privilege Dropping:** `/etc/init.d/forgejo` reads configuration from `/etc/conf.d/forgejo` and immediately drops execution to the configured unprivileged user (`forgejo`) using `runuser`.
2. **True Rootless Podman:** The entire container stack runs 100% in user space, with user namespaces and storage in `~/.local/share/containers/storage`.
3. **Hardening in `compose.yaml`:**
   - `security_opt: ["no-new-privileges:true"]`: Prevents privilege escalation via internal SUID binaries.
   - `cap_drop: ["ALL"]`: Drops all Linux kernel capabilities for the Forgejo service.
4. **SELinux Confinement:** Persistent volumes are isolated under SELinux MLS/MCS categories (`container_file_t`).

---

## 4. Managing the OpenRC Service

Once installed by `setup.sh`:

```bash
# Start the stack
rc-service forgejo start

# Stop the stack (30-second graceful timeout for WAL flush)
rc-service forgejo stop

# Quick status check
rc-service forgejo status

# Detailed container health status
rc-service forgejo status_detail

# Enable service at system boot
rc-update add forgejo default
```

Alternatively, you can manage the stack with the unified CLI:

```bash
./manage.py start
./manage.py stop
./manage.py status
./manage.py logs server
```

---

## 5. Clean Reversal, Uninstallation, and Data Purge

The system provides two distinct uninstallation modes:

### 5.1. Standard Safe Uninstallation (Preserves Data)
If you wish to remove system services and accounts while keeping all repositories, databases, and configuration safe:

```bash
./manage.py uninstall
# Or:
./setup.sh --revert
```

The standard rollback process:
1. Gracefully stops running containers and the `forgejo` service.
2. Removes the service from OpenRC runlevels (`rc-update del forgejo default`).
3. Deletes `/etc/init.d/forgejo` and `/etc/conf.d/forgejo`.
4. Optionally purges the `forgejo` system user and its `/etc/subuid` and `/etc/subgid` entries.
5. **Data Protection:** Repository data in `./data`, database in `./postgres`, and `.env` are NEVER deleted by default.

### 5.2. Complete Environment Purge (`--purge`)
If you want to perform a full reset and erase everything to start from scratch:

```bash
./manage.py uninstall --purge
# Or:
./setup.py --revert --purge
```

> [!WARNING]
> This mode permanently and irreversibly deletes the `./data`, `./postgres`, and `.env` files. To prevent accidents, the wizard requires explicitly typing the confirmation keyword in uppercase: `DELETE` (or `ELIMINAR`).

---

## 6. First Access, Admin Creation & Password Recovery

Once the service is running:

1. Create the first admin user from the terminal:
   ```bash
   ./manage.py create-admin
   ```
   Enter the desired username (e.g. `administrator` or `forgejo-admin`; note that `admin` is reserved by Forgejo), email, and password.

2. **Password Recovery & Reset:**  
   If you ever lose or forget the administrator password:
   ```bash
   ./manage.py reset-admin-password [username]
   ```

3. Open your browser at `http://SERVER_IP:3000/` or `https://git.yourdomain.com/` and log in.

---

## 7. Data Migration from External Platforms

To migrate existing repositories, wikis, users, and issues from GitBucket:
```bash
./migrate.sh
# Or: python3 migrate.py --en
```
See the full migration guide at [`docs/en/MIGRATION_GITBUCKET.md`](MIGRATION_GITBUCKET.md).

---

## 8. Hot Zero-Downtime Upgrades (`manage.py upgrade`)

Forgejo automatically performs forward-only PostgreSQL schema migrations upon startup. To upgrade safely without risking database corruption or unexpected downtime:

```bash
./manage.py upgrade
# Or: python3 scripts/upgrade.py --en
```

The upgrade assistant automatically executes:
1. **Dynamic Version Discovery:** Queries Codeberg API and compares your current version against the latest stable releases.
2. **Strict Rootless Guarantee:** Enforces that every tag uses the `-rootless` container variant (e.g. `17.0.2-rootless`).
3. **Mandatory Backup:** Runs an automated snapshot into `./backups/` before touching any configuration. If backup fails, upgrade is aborted.
4. **Pre-Pull Image:** Downloads the new OCI image via `podman pull` with zero downtime while the current service continues running.
5. **Recreation & Schema Migration:** Atomically updates `FORGEJO_VERSION` in `.env` (preserving `.env.bak`), runs `podman-compose up -d`, and checks health status.

---

## 9. Advanced Configuration & `app.ini` File

The core Forgejo configuration file is stored directly on the host filesystem:
```bash
./data/custom/conf/app.ini
```

You can view paths, inspect, or edit `app.ini` with:
```bash
./manage.py config           # Show file paths and effective environment variables
./manage.py config --show    # Display app.ini in terminal
./manage.py config --edit    # Open app.ini in your system editor
```
After making changes, apply them with `./manage.py restart`.

---

## 10. Troubleshooting & System Diagnostics

For any operational issues:
* **System Diagnostic:** `./manage.py doctor`
* **Database Password Resynchronization:** `./manage.py sync-db-password`
* **Real-time Logs:** `./manage.py logs`
* **Troubleshooting Manual:** See the comprehensive [`docs/en/TROUBLESHOOTING.md`](TROUBLESHOOTING.md) guide.
