# Troubleshooting & Diagnostics Guide

This manual addresses the most common issues encountered when running **Forgejo** with **PostgreSQL 18** on Gentoo Linux and provides clear step-by-step procedures and commands for diagnosing and resolving them.

---

## 1. Network & Port Conflicts

### 1.1. Port 3000 or 2222 Already in Use
* **Symptom:** When starting the stack, Podman displays:  
  `Error: rootlessport: bind: address already in use`
* **Diagnosis:**  
  Check which host process is occupying the requested port:
  ```bash
  ss -tlpn | grep -E ':(3000|2222)'
  ```
* **Solution:**  
  Edit the `.env` file and set available ports:
  ```bash
  FORGEJO_HTTP_PORT=3001
  FORGEJO_SSH_PORT=2223
  ```
  Restart the stack:
  ```bash
  ./manage.py restart
  ```

---

## 2. PostgreSQL Database & Authentication

### 2.1. Forgejo Crash Loop ("Up 1 second") due to Database Password Desynchronization
* **Symptom:**  
  The `forgejo-db` container stays running, but `forgejo-app` keeps restarting every couple of seconds:
  ```text
  CONTAINER ID  IMAGE                                         STATUS
  dabd687bc5a8  docker.io/library/postgres:18                 Up 2 minutes (healthy)
  6d1e15bdfbd7  codeberg.org/forgejo/forgejo:17.0.2-rootless  Up 1 second
  ```
  Inspecting logs with `./manage.py logs server` reveals:
  ```text
  [FATAL] Failed to initialize ORM engine: dial tcp 127.0.0.1:5432: connect: connection refused
  # Or:
  pq: password authentication failed for user "forgejo"
  ```
* **Root Cause:**  
  The `./postgres` directory already contains a previously initialized PostgreSQL cluster with an earlier password, but the `.env` file specifies a different `POSTGRES_PASSWORD` (e.g. newly generated after re-running `setup.py`). Official PostgreSQL container images **ignore** the `POSTGRES_PASSWORD` environment variable once a database cluster has already been initialized.
* **Quick Solution:**  
  Run the automated credential synchronization tool:
  ```bash
  ./manage.py sync-db-password
  ```
  The interactive tool detects the mismatch and allows you to:
  1. Update the password inside the live PostgreSQL cluster via `ALTER USER`.
  2. Or synchronize the `.env` file to match the working database password.
  After synchronization, restart the stack:
  ```bash
  ./manage.py restart
  ```

### 2.2. Forgejo Cannot Connect to Local Database (Connection Refused)
* **Diagnosis:**  
  Check if the PostgreSQL container is responding to health checks:
  ```bash
  ./manage.py podman ps | grep forgejo-db
  ./manage.py podman exec -it forgejo-db pg_isready -U forgejo -d forgejo
  ```
* **Solution:**  
  Inspect PostgreSQL logs:
  ```bash
  ./manage.py logs db
  ```
  If volume permissions are incorrect, fix them automatically:
  ```bash
  ./manage.py fix-permissions
  ```

### 2.3. SSH Tunnel Failure for Remote PostgreSQL
* **Symptom:** `scripts/tunnel-db.sh` fails to establish a connection or drops intermittently.
* **Diagnosis:**  
  Check the control socket status:
  ```bash
  ./scripts/tunnel-db.sh status
  ```
  Test the SSH connection manually with verbose output:
  ```bash
  ssh -vvv -i /root/.ssh/id_ed25519 -p 22 root@remote-db.example.com
  ```
* **Solution:**  
  1. Verify the public key is present in `~/.ssh/authorized_keys` on the remote host.
  2. Ensure local port 5432 is not occupied by a native PostgreSQL instance on Gentoo (`/etc/init.d/postgresql stop`).

---

## 3. Rootless User Namespaces & "Container Not Found"

### 3.1. Error: `no container with name or ID "forgejo-app" found`
* **Symptom:**  
  Running administrative commands (e.g. creating an administrator or querying Podman) fails with:
  ```text
  [ ✖ ] Failed to create administrator: Error: no container with name or ID "forgejo-app" found
  ```
* **Root Cause:**  
  In Rootless Podman, container storage (`storage-path`) is isolated per Linux user:
  - The `root` user inspects `/var/lib/containers/storage`.
  - The unprivileged service user (by default `forgejo`) stores containers under `~forgejo/.local/share/containers/storage`.
  Running `podman ps` directly as `root` or as your personal user does not see containers running in the service user's namespace.
* **Solution:**  
  Always use the unified `./manage.py` CLI, which automatically detects your current UID and redirects execution into the `FORGEJO_SERVICE_USER` namespace:
  ```bash
  ./manage.py podman ps -a
  ./manage.py create-admin
  ```
  If you must execute manual Podman commands as root:
  ```bash
  runuser -u forgejo -- podman ps -a
  ```

---

## 4. Administrator Account Management & Recovery

### 4.1. Forgotten Administrator Password
* **Symptom:** You cannot log in to Forgejo's web interface with your administrator account (e.g. `administrator`).
* **Solution:**  
  Reset the password directly from the host without requiring web interface access:
  ```bash
  ./manage.py reset-admin-password
  # Or targeting a specific username:
  ./manage.py reset-admin-password administrator
  ```
  Enter the new password securely. The update takes effect immediately.

### 4.2. Error: `CreateUser: name is reserved [name: admin]`
* **Symptom:**  
  Attempting to register the user `admin` fails with `Command error: CreateUser: name is reserved [name: admin]`.
* **Root Cause:**  
  In Forgejo and Gitea, `admin` is a hardcoded reserved keyword (`setting.ReservedUsernames`) because it conflicts with the web administration URL `/admin`. Forgejo does not allow accounts with reserved names (`admin`, `api`, `explore`, etc.).
* **Solution:**  
  Use an alternative username like `administrator`, `forgejo-admin`, or your personal username. `./manage.py create-admin` prevents this error and defaults to `administrator`.

---

## 5. File Permissions & SELinux on Gentoo Linux

### 5.1. Permission Errors on `./data` or `./postgres` (Permission Denied)
* **Diagnosis:**  
  In a Rootless Podman environment, volume directories on the host must be owned by the service user UID/GID (e.g. `forgejo`) with `0700` permissions.
  On Gentoo Hardened systems with active SELinux, check for AVC denials:
  ```bash
  ausearch -m avc -ts recent 2>/dev/null || true
  ```
* **Solution:**  
  Run the automated permission repair tool:
  ```bash
  ./manage.py fix-permissions
  ```
  If running SELinux, ensure container contexts are applied:
  ```bash
  chcon -R -t container_file_t ./data ./postgres
  ```

---

## 6. Complete Uninstallation & Data Purge

### 6.1. How to Completely Reset the Environment to Start Fresh?
* **Procedure:**  
  To permanently delete all repositories, databases, configuration files, and system integration:
  ```bash
  ./manage.py uninstall --purge
  # Or:
  ./setup.py --revert --purge
  ```
  The wizard requires explicit confirmation by typing the mandatory keyword `ELIMINAR` or `DELETE` to prevent accidental data loss.
* **Safe Uninstallation (Default):**  
  Running `./manage.py uninstall` without `--purge` removes the OpenRC service and stops containers, but keeps `./data`, `./postgres`, and `.env` **completely untouched**.

---

## 7. GitBucket Migration Issues

### 7.1. HTTP 401 or 403 when Calling Forgejo API
* **Root Cause:** The personal access token provided to `migrate_gitbucket.py` lacks adequate scopes.
* **Solution:**  
  Generate a new token from the `admin` account in **User Settings -> Applications** with `all` scopes, or at minimum:
  - `admin:read`, `admin:write`
  - `repo:read`, `repo:write`
  - `user:read`, `user:write`

### 7.2. Large Repositories Timeout During Push
* **Solution:**  
  Increase the timeout parameter in `scripts/migrate_gitbucket.py` or manually push the mirror over the local loopback:
  ```bash
  cd /path/to/gitbucket/repositories/owner/repo.git
  git push --mirror http://TOKEN@127.0.0.1:3000/owner/repo.git
  ```

---

## 8. Quick Log Inspection & Diagnostics

Diagnose stack health at any time:

```bash
# Complete system diagnostic (dependencies, permissions, runtime):
./manage.py doctor

# Real-time logs for all services:
./manage.py logs

# Forgejo application logs only:
./manage.py logs server

# PostgreSQL database logs only:
./manage.py logs db
```
