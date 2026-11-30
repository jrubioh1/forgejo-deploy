#!/usr/bin/env python3
"""
manage.py - CLI Integral de Operaciones y Administración de Forgejo en Gentoo Linux.
            Unified Operations & Management CLI for Forgejo on Gentoo Linux.

Soporte Bilingüe / Bilingual Support: Español & English.
Cero dependencias externas / Zero third-party dependencies (Pure Python 3).
"""

from __future__ import annotations

import argparse
import getpass
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ==============================================================================
# ESTILOS VISUALES Y TERMINAL ANSI
# ==============================================================================
class UI:
    BOLD = "\033[1m"
    DIM = "\033[2m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    MAGENTA = "\033[35m"
    RESET = "\033[0m"

    lang: str = "es"

    @classmethod
    def ok(cls, msg: str) -> None:
        print(f" {cls.BOLD}{cls.GREEN}[ ✔ ]{cls.RESET} {msg}")

    @classmethod
    def info(cls, msg: str) -> None:
        print(f" {cls.BOLD}{cls.CYAN}[ ℹ ]{cls.RESET} {msg}")

    @classmethod
    def warn(cls, msg: str) -> None:
        print(f" {cls.BOLD}{cls.YELLOW}[ ⚠ ]{cls.RESET} {msg}")

    @classmethod
    def err(cls, msg: str) -> None:
        print(f" {cls.BOLD}{cls.RED}[ ✖ ]{cls.RESET} {msg}")

    @classmethod
    def header(cls, title: str) -> None:
        line = "─" * (len(title) + 6)
        print(f"\n{cls.BOLD}{cls.CYAN}┌{line}┐{cls.RESET}")
        print(f"{cls.BOLD}{cls.CYAN}│   {title}   │{cls.RESET}")
        print(f"{cls.BOLD}{cls.CYAN}└{line}┘{cls.RESET}\n")

    @classmethod
    def section(cls, title: str) -> None:
        print(f"\n{cls.BOLD}{cls.MAGENTA}── {title} ──────────────────────────────────────────{cls.RESET}")


# ==============================================================================
# CONFIGURACIÓN Y ENTORNO
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = BASE_DIR / "scripts"


def load_env() -> Dict[str, str]:
    """Carga variables desde el archivo .env sin dependencias externas."""
    env_file = BASE_DIR / ".env"
    env_vars: Dict[str, str] = {}
    if not env_file.exists():
        return env_vars
    try:
        content = env_file.read_text(encoding="utf-8")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip("'\"")
            env_vars[k.strip()] = v
    except OSError as e:
        UI.warn(f"No se pudo leer .env: {e}")
    return env_vars


def get_current_user() -> Tuple[str, int, int]:
    """Retorna (nombre_usuario, UID, GID) del proceso actual."""
    user = getpass.getuser()
    uid = os.geteuid()
    gid = os.getegid()
    return user, uid, gid


def get_service_user() -> str:
    """Detecta el usuario de ejecución del servicio (desde /etc/conf.d/forgejo o .env)."""
    conf_d = Path("/etc/conf.d/forgejo")
    if conf_d.exists():
        try:
            for line in conf_d.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("FORGEJO_USER="):
                    user = line.split("=", 1)[1].strip().strip("'\"")
                    if user:
                        return user
        except OSError:
            pass

    env = load_env()
    if env.get("FORGEJO_SERVICE_USER"):
        return env["FORGEJO_SERVICE_USER"]

    for d in [BASE_DIR / "data", BASE_DIR / "postgres"]:
        if d.exists():
            try:
                st = d.stat()
                return pwd.getpwuid(st.st_uid).pw_name
            except Exception:
                pass

    return getpass.getuser()


def get_execution_cmd(cmd: List[str]) -> List[str]:
    """Si el script se ejecuta como root pero el servicio pertenece a un usuario no privilegiado,
    envuelve el comando con runuser para operar sobre su almacenamiento rootless de Podman.
    Si se ejecuta como usuario no root diferente al usuario del servicio, eleva con sudo."""
    svc_user = get_service_user()
    current_uid = os.geteuid()

    if current_uid == 0:
        if svc_user != "root":
            try:
                pw = pwd.getpwnam(svc_user)
                runtime_dir = f"/run/user/{pw.pw_uid}"
                if not Path(runtime_dir).exists():
                    os.makedirs(runtime_dir, mode=0o700, exist_ok=True)
                    shutil.chown(runtime_dir, user=svc_user, group=svc_user)
                return [
                    "runuser", "-u", svc_user, "--", "env",
                    f"XDG_RUNTIME_DIR={runtime_dir}",
                    f"HOME={pw.pw_dir}",
                    f"USER={svc_user}",
                ] + cmd
            except (KeyError, OSError):
                pass
    else:
        current_user = getpass.getuser()
        if svc_user != current_user:
            sudo = shutil.which("sudo")
            if sudo:
                try:
                    pw = pwd.getpwnam(svc_user)
                    runtime_dir = f"/run/user/{pw.pw_uid}"
                    return [
                        sudo, "-u", svc_user, "env",
                        f"XDG_RUNTIME_DIR={runtime_dir}",
                        f"HOME={pw.pw_dir}",
                        f"USER={svc_user}",
                    ] + cmd
                except (KeyError, OSError):
                    pass
    return cmd


def run_cmd(cmd: List[str], check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    """Ejecuta un comando en el directorio base del proyecto con cambio transparente de usuario si aplica."""
    exec_cmd = get_execution_cmd(cmd)
    try:
        return subprocess.run(
            exec_cmd,
            cwd=str(BASE_DIR),
            check=check,
            capture_output=capture,
            text=True,
        )
    except FileNotFoundError:
        UI.err(f"Comando no encontrado en el sistema: '{exec_cmd[0]}'")
        sys.exit(127)
    except subprocess.CalledProcessError as e:
        if not capture:
            UI.err(f"El comando '{' '.join(exec_cmd)}' falló con código de salida {e.returncode}")
        raise


def run_privileged(cmd: List[str]) -> bool:
    """Ejecuta un comando con elevación de privilegios (sudo/doas) si no se es root."""
    if os.geteuid() == 0:
        res = subprocess.run(cmd, cwd=str(BASE_DIR))
        return res.returncode == 0
    sudo = shutil.which("sudo")
    if sudo:
        res = subprocess.run([sudo] + cmd, cwd=str(BASE_DIR))
        return res.returncode == 0
    doas = shutil.which("doas")
    if doas:
        res = subprocess.run([doas] + cmd, cwd=str(BASE_DIR))
        return res.returncode == 0
    UI.err("Se requieren privilegios de superusuario y no se encontró sudo ni doas.")
    return False


# ==============================================================================
# SUBCOMANDOS OPERATIVOS
# ==============================================================================
def check_volume_permissions(auto_warn: bool = True) -> bool:
    """Verifica si el usuario del servicio tiene acceso a data/ y postgres/."""
    svc_user = get_service_user()
    try:
        target_uid = pwd.getpwnam(svc_user).pw_uid
    except Exception:
        target_uid = os.geteuid()

    data_dir = BASE_DIR / "data"
    pg_dir = BASE_DIR / "postgres"
    issues: List[str] = []

    for d in [data_dir, pg_dir]:
        if not d.exists():
            continue
        try:
            st = d.stat()
            if st.st_uid != target_uid:
                issues.append(f"{d.name}/ (Dueño UID: {st.st_uid}, Requerido UID: {target_uid} [{svc_user}])")
        except OSError:
            issues.append(f"{d.name}/ (Permiso denegado)")

    if issues:
        # Si se ejecuta como root, auto-corregir inmediatamente
        if os.geteuid() == 0:
            UI.info(f"Ajustando automáticamente permisos de volúmenes para el usuario de servicio '{svc_user}'...")
            run_privileged(["chown", "-R", f"{svc_user}:{svc_user}", str(data_dir), str(pg_dir)])
            run_privileged(["chmod", "0700", str(data_dir), str(pg_dir)])
            return True

        if auto_warn:
            UI.err("¡Conflicto de permisos detectado en los volúmenes!")
            for issue in issues:
                print(f"    • {issue}")
            UI.warn("El servicio no podrá escribir en los datos. El arranque de Podman fallará.")
            UI.info("Para solucionarlo automáticamente ejecuta:")
            print(f"      {UI.BOLD}{UI.CYAN}./manage.py fix-permissions{UI.RESET}\n")
        return False
    return True


def cmd_fix_permissions(args: argparse.Namespace) -> None:
    """Ajusta la propiedad y permisos de ./data y ./postgres al usuario deseado."""
    target_user = args.user or get_service_user()
    UI.header("CORRECCIÓN DE PERMISOS DE VOLÚMENES PODMAN")
    UI.info(f"Asignando propiedad de './data' y './postgres' al usuario de servicio: {UI.BOLD}{target_user}{UI.RESET}")

    # Verificar que el usuario exista
    try:
        user_info = subprocess.run(["id", target_user], capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError:
        UI.err(f"El usuario '{target_user}' no existe en el sistema.")
        sys.exit(1)

    data_dir = BASE_DIR / "data"
    pg_dir = BASE_DIR / "postgres"

    # Crear directorios si no existen
    for d in [data_dir, pg_dir]:
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)

    success = run_privileged(["chown", "-R", f"{target_user}:{target_user}", str(data_dir), str(pg_dir)])
    if not success:
        UI.err("No se pudieron cambiar los propietarios con privilegios.")
        sys.exit(1)

    run_privileged(["chmod", "0700", str(data_dir), str(pg_dir)])

    # Ajustar .env para que target_user pueda leerlo
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        current_user = getpass.getuser()
        if target_user != current_user and target_user != "root":
            run_privileged(["chown", f"{current_user}:{target_user}", str(env_file)])
            run_privileged(["chmod", "0640", str(env_file)])
        else:
            run_privileged(["chmod", "0600", str(env_file)])

    # Si hay SELinux activo, aplicar contextos
    if shutil.which("chcon"):
        run_privileged(["chcon", "-Rt", "container_file_t", str(data_dir), str(pg_dir)])

    UI.ok("Permisos corregidos exitosamente.")
    print(f"  • {data_dir} -> {target_user}:{target_user} (0700)")
    print(f"  • {pg_dir} -> {target_user}:{target_user} (0700)")
    UI.info("Ahora puedes iniciar el stack con: ./manage.py start")


def wait_for_http_ready(url: str, timeout: int = 15) -> bool:
    """Espera activamente a que Forgejo responda HTTP 200/301/302 tras arrancar."""
    curl_bin = shutil.which("curl")
    if not curl_bin:
        return False
    start_time = time.time()
    sys.stdout.write(" Esperando inicialización del servidor Forgejo")
    sys.stdout.flush()
    while time.time() - start_time < timeout:
        res = subprocess.run(
            [curl_bin, "-s", "-o", "/dev/null", "-w", "%{http_code}", url],
            capture_output=True,
            text=True,
        )
        if res.stdout.strip() in ("200", "301", "302"):
            sys.stdout.write(" [Listo]\n")
            sys.stdout.flush()
            return True
        sys.stdout.write(".")
        sys.stdout.flush()
        time.sleep(1)
    sys.stdout.write(" [Iniciando en segundo plano]\n")
    sys.stdout.flush()
    return False


def cmd_start(args: argparse.Namespace) -> None:
    """Inicia el stack de contenedores de Forgejo."""
    env = load_env()
    if not (BASE_DIR / ".env").exists():
        UI.err("No se encontró el archivo .env. Ejecuta primero ./setup.sh para configurar el sistema.")
        sys.exit(1)

    if not check_volume_permissions(auto_warn=True):
        if not args.force:
            UI.err("Arranque cancelado para evitar errores de crun. Usa --force si deseas ignorar.")
            sys.exit(1)

    UI.info("Iniciando stack de Forgejo en Gentoo Linux...")

    # Limpiar posibles contenedores en estado fallido previo
    run_cmd(["podman", "rm", "-f", "forgejo-app", "forgejo-db"], check=False)

    # Túnel SSH si está habilitado
    if env.get("SSH_TUNNEL_ENABLED", "false").lower() == "true":
        tunnel_sh = SCRIPTS_DIR / "tunnel-db.sh"
        if tunnel_sh.exists():
            subprocess.run([str(tunnel_sh), "start"])

    # Ejecutar podman-compose up -d
    try:
        run_cmd(["podman-compose", "up", "-d"])
        UI.ok("Stack levantado exitosamente en segundo plano.")
    except subprocess.CalledProcessError:
        UI.err("Falló el arranque con podman-compose up -d.")
        sys.exit(1)

    # Espera activa para que el usuario no vea código 000 engañoso
    http_port = env.get("FORGEJO_HTTP_PORT", "3000")
    bind_ip = env.get("FORGEJO_BIND_IP", "0.0.0.0")
    test_ip = "127.0.0.1" if bind_ip in ("0.0.0.0", "127.0.0.1") else bind_ip
    test_url = f"http://{test_ip}:{http_port}/"
    is_ready = wait_for_http_ready(test_url, timeout=12)

    if not is_ready:
        chk = run_cmd(["podman", "ps", "-a", "--filter", "name=forgejo-app", "--format", "{{.Status}}"], check=False, capture=True)
        status_line = chk.stdout.strip().lower()
        if "restarting" in status_line or "up 1 second" in status_line or "up 2 second" in status_line:
            UI.err("¡Atención! 'forgejo-app' se está reiniciando constantemente (posible crash loop).")
            logs_chk = run_cmd(["podman", "logs", "--tail", "15", "forgejo-app"], check=False, capture=True)
            log_tail = (logs_chk.stderr + logs_chk.stdout).strip()
            if "password authentication failed" in log_tail.lower():
                UI.err("Causa detectada: La contraseña en .env no coincide con la base de datos PostgreSQL.")
                UI.info("Ejecuta: ./manage.py sync-db-password para corregirla automáticamente.")
            elif log_tail:
                UI.warn("Últimos registros de error de 'forgejo-app':")
                for l in log_tail.splitlines()[-4:]:
                    print(f"    {l}")

    # Mostrar estado detallado
    print("")
    cmd_status(args)


def cmd_down(args: argparse.Namespace) -> None:
    """Detiene y elimina los contenedores y la red de Forgejo sin tocar los datos."""
    UI.info("Deteniendo y eliminando contenedores y red de Forgejo...")
    env = load_env()
    try:
        run_cmd(["podman-compose", "down", "--timeout", "30"])
    except subprocess.CalledProcessError:
        pass
    run_cmd(["podman", "rm", "-f", "forgejo-app", "forgejo-db"], check=False)
    if env.get("SSH_TUNNEL_ENABLED", "false").lower() == "true":
        tunnel_sh = SCRIPTS_DIR / "tunnel-db.sh"
        if tunnel_sh.exists():
            subprocess.run([str(tunnel_sh), "stop"])
    UI.ok("Contenedores 'forgejo-app' y 'forgejo-db' eliminados. Puertos y memoria liberados.")
    UI.info("Tus repositorios y base de datos en ./data y ./postgres siguen 100% intactos.")


def cmd_stop(args: argparse.Namespace) -> None:
    """Detiene el stack con gracia de 30 segundos."""
    UI.info("Deteniendo stack de Forgejo ordenadamente (timeout: 30s)...")
    env = load_env()

    try:
        run_cmd(["podman-compose", "down", "--timeout", "30"])
        UI.ok("Stack de Forgejo detenido y recursos liberados.")
    except subprocess.CalledProcessError:
        UI.warn("podman-compose down reportó advertencias, forzando limpieza de contenedores...")
        run_cmd(["podman", "rm", "-f", "forgejo-app", "forgejo-db"], check=False)

    # Limpieza de seguridad
    run_cmd(["podman", "rm", "-f", "forgejo-app", "forgejo-db"], check=False)

    if env.get("SSH_TUNNEL_ENABLED", "false").lower() == "true":
        tunnel_sh = SCRIPTS_DIR / "tunnel-db.sh"
        if tunnel_sh.exists():
            subprocess.run([str(tunnel_sh), "stop"])


def cmd_restart(args: argparse.Namespace) -> None:
    """Reinicia el stack de contenedores."""
    cmd_stop(args)
    time.sleep(1)
    cmd_start(args)


def cmd_status(args: argparse.Namespace) -> None:
    """Muestra el estado detallado de los contenedores, base de datos y acceso web."""
    UI.header("ESTADO DEL SERVICIO FORGEJO EN GENTOO")
    env = load_env()

    UI.section("Contenedores Podman")
    try:
        run_cmd(["podman-compose", "ps"])
    except subprocess.CalledProcessError:
        UI.warn("No se pudo obtener el estado desde podman-compose.")

    # Comprobación de Base de Datos
    db_mode = env.get("DB_MODE", "local")
    if db_mode == "local":
        UI.section("Salud de PostgreSQL Local")
        res = run_cmd(["podman", "ps", "--format", "{{.Names}}"], check=False, capture=True)
        if "forgejo-db" in res.stdout:
            pg_user = env.get("POSTGRES_USER", "forgejo")
            pg_db = env.get("POSTGRES_DB", "forgejo")
            chk = run_cmd(
                ["podman", "exec", "-i", "forgejo-db", "pg_isready", "-U", pg_user, "-d", pg_db],
                check=False,
                capture=True,
            )
            if chk.returncode == 0:
                UI.ok("PostgreSQL respondiendo y listo para conexiones.")
            else:
                UI.warn("PostgreSQL está arrancando o no responde a pg_isready.")
        else:
            UI.err("El contenedor 'forgejo-db' no se encuentra en ejecución.")
    else:
        UI.section("Base de Datos Externa")
        UI.info(f"Modo DB_MODE=remote activo hacia: {env.get('FORGEJO_DB_HOST', 'desconocido')}")

    # Comprobación HTTP
    UI.section("Comprobación de Acceso HTTP")
    http_port = env.get("FORGEJO_HTTP_PORT", "3000")
    bind_ip = env.get("FORGEJO_BIND_IP", "0.0.0.0")
    test_ip = "127.0.0.1" if bind_ip in ("0.0.0.0", "127.0.0.1") else bind_ip
    test_url = f"http://{test_ip}:{http_port}/"

    curl_bin = shutil.which("curl")
    if curl_bin:
        curl_res = subprocess.run(
            [curl_bin, "-s", "-o", "/dev/null", "-w", "%{http_code}", test_url],
            capture_output=True,
            text=True,
        )
        code = curl_res.stdout.strip()
        if code in ("200", "301", "302"):
            UI.ok(f"Forgejo respondiendo en {test_url} (Código HTTP: {UI.BOLD}{UI.GREEN}{code}{UI.RESET})")
        else:
            UI.warn(f"Forgejo aún no responde en {test_url} (Código: {code or 'Sin respuesta'})")
    else:
        UI.info(f"Accede a Forgejo en: {test_url}")

    # Almacenamiento y Recursos OCI Podman
    UI.section("Almacenamiento y Recursos OCI (Usuario de Servicio)")
    run_cmd(["podman", "system", "df"], check=False)
    print("")


def cmd_logs(args: argparse.Namespace) -> None:
    """Muestra y sigue los registros de los contenedores."""
    cmd = ["podman-compose", "logs", "-f"]
    if args.service:
        cmd.append(args.service)
    try:
        run_cmd(cmd)
    except KeyboardInterrupt:
        print("\nSeguimiento de registros finalizado.")


def cmd_backup(args: argparse.Namespace) -> None:
    """Copia de seguridad consistente de base de datos y almacenamiento."""
    env = load_env()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = BASE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    UI.header("COPIA DE SEGURIDAD PREVENTIVA")
    UI.info(f"Directorio de respaldos: {backup_dir}")

    # 1. Backup de PostgreSQL
    if env.get("DB_MODE", "local") == "local":
        sql_file = backup_dir / f"db-forgejo-{timestamp}.sql.gz"
        UI.info(f"Exportando base de datos hacia: {UI.CYAN}{sql_file.name}{UI.RESET}")
        pg_user = env.get("POSTGRES_USER", "forgejo")
        pg_db = env.get("POSTGRES_DB", "forgejo")
        try:
            pg_dump_cmd = get_execution_cmd(
                ["podman", "exec", "-i", "forgejo-db", "pg_dump", "-U", pg_user, pg_db]
            )
            dump_proc = subprocess.Popen(
                pg_dump_cmd,
                stdout=subprocess.PIPE,
            )
            gzip_proc = subprocess.Popen(["gzip"], stdin=dump_proc.stdout, stdout=subprocess.PIPE)
            if dump_proc.stdout:
                dump_proc.stdout.close()
            with open(sql_file, "wb") as f:
                if gzip_proc.stdout:
                    shutil.copyfileobj(gzip_proc.stdout, f)
            gzip_proc.wait()
            dump_proc.wait()
            if dump_proc.returncode == 0 and gzip_proc.returncode == 0:
                UI.ok("Base de datos exportada y comprimida correctamente.")
            else:
                UI.err("Error durante el volcado de la base de datos.")
        except OSError as e:
            UI.err(f"Fallo al ejecutar pg_dump/gzip: {e}")
    else:
        UI.info("Base de datos remota: gestiona el respaldo en el servidor de base de datos central.")

    # 2. Backup de Repositorios y Datos
    data_file = backup_dir / f"data-forgejo-{timestamp}.tar.gz"
    UI.info(f"Empaquetando repositorios hacia: {UI.CYAN}{data_file.name}{UI.RESET}")
    try:
        tar_proc = subprocess.run(
            ["tar", "-czf", str(data_file), "-C", str(BASE_DIR), "data/"],
            capture_output=True,
            text=True,
        )
        if tar_proc.returncode == 0:
            UI.ok("Almacenamiento de Forgejo empaquetado correctamente.")
        else:
            UI.err(f"Error al empaquetar data/: {tar_proc.stderr}")
    except OSError as e:
        UI.err(f"Fallo al invocar tar: {e}")

    print("")
    UI.ok("Respaldo completado.")
    for f in backup_dir.glob(f"*{timestamp}*"):
        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  • {f.name} ({size_mb:.2f} MB)")


FORGEJO_RESERVED_USERNAMES = {
    "admin", "api", "assets", "attachments", "avatars", "captcha",
    "commits", "debug", "error", "explore", "ghost", "help", "install",
    "issues", "less", "login", "manifest.json", "metrics", "milestones",
    "new", "notifications", "org", "pulls", "raw", "repo", "repo-avatars",
    "robots.txt", "search", "serviceworker.js", "ssh", "stars",
    "swagger.v1.json", "user", "v2", "vendor"
}


def cmd_create_admin(args: argparse.Namespace) -> None:
    """Asistente interactivo para crear un usuario administrador de Forgejo."""
    UI.header("CREACIÓN O ACTUALIZACIÓN DE ADMINISTRADOR EN FORGEJO")

    # Verificar si el contenedor está corriendo
    chk_proc = run_cmd(["podman", "ps", "--format", "{{.Names}}"], check=False, capture=True)
    if "forgejo-app" not in chk_proc.stdout:
        UI.err("El contenedor 'forgejo-app' no está en ejecución.")
        UI.info("Asegúrate de iniciar el stack primero con: ./manage.py start")
        sys.exit(1)

    while True:
        username = input(" Nombre de usuario administrador [administrator]: ").strip() or "administrator"
        if not re.match(r"^[a-zA-Z0-9._-]+$", username):
            UI.err("El nombre de usuario solo puede contener letras, números, puntos, guiones y guiones bajos.")
            continue
        if username.lower() in FORGEJO_RESERVED_USERNAMES:
            UI.err(f"El nombre '{username}' está reservado por el sistema de Forgejo (colisiona con la ruta /{username.lower()}).")
            UI.info("Elige un nombre válido como 'administrator', 'forgejo-admin' o tu propio usuario.")
            continue
        break

    while True:
        email = input(f" Correo electrónico [{username}@local.domain]: ").strip() or f"{username}@local.domain"
        if "@" not in email or "." not in email.split("@")[-1]:
            UI.err("Formato de correo electrónico inválido. Introduce un email válido (ej. usuario@dominio.com).")
            continue
        break

    while True:
        password = getpass.getpass(" Contraseña para el administrador: ")
        if not password:
            UI.err("La contraseña no puede estar vacía.")
            continue
        if len(password) < 8:
            UI.warn("La contraseña tiene menos de 8 caracteres.")
            confirm_short = input(" ¿Deseas usar esta contraseña corta de todas formas? [s/N]: ").strip().lower()
            if confirm_short not in ("s", "si", "y", "yes"):
                continue
        password_confirm = getpass.getpass(" Confirma la contraseña: ")
        if password != password_confirm:
            UI.err("Las contraseñas no coinciden. Inténtalo de nuevo.")
            continue
        break

    UI.info("Registrando usuario en el contenedor de Forgejo...")
    cmd = [
        "podman", "exec", "-i", "forgejo-app",
        "forgejo", "admin", "user", "create",
        "--username", username,
        "--email", email,
        "--password", password,
        "--admin",
    ]
    res = run_cmd(cmd, check=False, capture=True)
    if res.returncode == 0:
        UI.ok(f"Administrador '{username}' creado exitosamente.")
        if res.stdout.strip():
            print(f"  {res.stdout.strip()}")
        return

    err_msg = (res.stderr + res.stdout).strip()
    if "already exists" in err_msg.lower():
        UI.warn(f"El usuario '{username}' ya existe en Forgejo.")
        choice = input(f" ¿Deseas restablecer y cambiar la contraseña de '{username}'? [S/n]: ").strip().lower()
        if choice in ("", "s", "y", "si", "yes"):
            change_cmd = [
                "podman", "exec", "-i", "forgejo-app",
                "forgejo", "admin", "user", "change-password",
                "--username", username,
                "--password", password,
            ]
            ch_res = run_cmd(change_cmd, check=False, capture=True)
            if ch_res.returncode == 0:
                UI.ok(f"Contraseña de '{username}' actualizada exitosamente.")
                if ch_res.stdout.strip():
                    print(f"  {ch_res.stdout.strip()}")
            else:
                UI.err(f"No se pudo actualizar la contraseña: {(ch_res.stderr + ch_res.stdout).strip()}")
                sys.exit(1)
        else:
            sys.exit(0)
    elif "name is reserved" in err_msg.lower():
        UI.err(f"Forgejo rechazó el nombre '{username}' por estar reservado en sus rutas internas.")
        UI.info("Ejecuta de nuevo el comando e introduce un nombre alternativo como 'administrator'.")
        sys.exit(1)
    else:
        UI.err(f"No se pudo crear el usuario administrador: {err_msg}")
        sys.exit(1)


def cmd_reset_admin_password(args: argparse.Namespace) -> None:
    """Restablece la contraseña de un usuario existente en Forgejo."""
    UI.header("RESTABLECER CONTRASEÑA EN FORGEJO")

    chk_proc = run_cmd(["podman", "ps", "--format", "{{.Names}}"], check=False, capture=True)
    if "forgejo-app" not in chk_proc.stdout:
        UI.err("El contenedor 'forgejo-app' no está en ejecución.")
        UI.info("Asegúrate de iniciar el stack primero con: ./manage.py start")
        sys.exit(1)

    default_user = getattr(args, "username", None) or "administrator"
    while True:
        raw_user = input(f" Nombre de usuario [{default_user}]: ").strip()
        username = raw_user or default_user
        if username.lower() in FORGEJO_RESERVED_USERNAMES:
            UI.err(f"El nombre '{username}' es una ruta reservada de Forgejo y no puede existir como usuario.")
            continue
        break

    while True:
        password = getpass.getpass(f" Nueva contraseña para '{username}': ")
        if not password:
            UI.err("La contraseña no puede estar vacía.")
            continue
        if len(password) < 8:
            UI.warn("La contraseña tiene menos de 8 caracteres.")
            confirm_short = input(" ¿Deseas usar esta contraseña corta de todas formas? [s/N]: ").strip().lower()
            if confirm_short not in ("s", "si", "y", "yes"):
                continue
        password_confirm = getpass.getpass(" Confirma la nueva contraseña: ")
        if password != password_confirm:
            UI.err("Las contraseñas no coinciden. Inténtalo de nuevo.")
            continue
        break

    UI.info(f"Actualizando contraseña para '{username}'...")
    change_cmd = [
        "podman", "exec", "-i", "forgejo-app",
        "forgejo", "admin", "user", "change-password",
        "--username", username,
        "--password", password,
    ]
    res = run_cmd(change_cmd, check=False, capture=True)
    if res.returncode == 0:
        UI.ok(f"Contraseña de '{username}' restablecida exitosamente.")
        if res.stdout.strip():
            print(f"  {res.stdout.strip()}")
    else:
        err_msg = (res.stderr + res.stdout).strip()
        if "user does not exist" in err_msg.lower():
            UI.err(f"El usuario '{username}' no existe en Forgejo.")
            UI.info("Si deseas darlo de alta, utiliza: ./manage.py create-admin")
        else:
            UI.err(f"No se pudo restablecer la contraseña: {err_msg}")
        sys.exit(1)


def cmd_sync_db_password(args: argparse.Namespace) -> None:
    """Sincroniza la contraseña de PostgreSQL en la BD con el valor de POSTGRES_PASSWORD en .env."""
    UI.header("SINCRONIZACIÓN DE CONTRASEÑA DE BASE DE DATOS")
    env = load_env()
    if env.get("DB_MODE", "local") != "local":
        UI.info("Modo DB_MODE remoto activo. Actualiza la contraseña en el servidor remoto.")
        return

    pg_user = env.get("POSTGRES_USER", "forgejo")
    pg_pass = env.get("POSTGRES_PASSWORD")
    if not pg_pass:
        UI.err("No se encontró POSTGRES_PASSWORD en .env.")
        sys.exit(1)

    chk_proc = run_cmd(["podman", "ps", "--format", "{{.Names}}"], check=False, capture=True)
    if "forgejo-db" not in chk_proc.stdout:
        UI.info("Iniciando contenedor 'forgejo-db' para sincronizar...")
        run_cmd(["podman-compose", "up", "-d", "db"], check=False)
        time.sleep(2)

    UI.info(f"Aplicando contraseña de .env al usuario '{pg_user}' dentro de PostgreSQL...")
    alter_sql = f"ALTER USER {pg_user} WITH PASSWORD '{pg_pass}';"
    sync_cmd = [
        "podman", "exec", "-i", "-u", "postgres", "forgejo-db",
        "psql", "-c", alter_sql,
    ]
    res = run_cmd(sync_cmd, check=False, capture=True)
    if res.returncode == 0:
        UI.ok("Contraseña de PostgreSQL sincronizada exitosamente con .env.")
        UI.info("Ahora puedes reiniciar el servicio con: ./manage.py restart")
    else:
        UI.err(f"Error ejecutando psql: {(res.stderr + res.stdout).strip()}")


def cmd_upgrade(args: argparse.Namespace) -> None:
    """Ejecuta el asistente interactivo de actualización en caliente."""
    upgrade_py = SCRIPTS_DIR / "upgrade.py"
    if not upgrade_py.exists():
        UI.err(f"No se encontró el script de actualización en: {upgrade_py}")
        sys.exit(1)
    subprocess.run([sys.executable, str(upgrade_py)] + (["--check"] if args.check else []))


def cmd_cli(args: argparse.Namespace) -> None:
    """Ejecuta comandos CLI directos dentro del contenedor de Forgejo."""
    if not args.cli_args:
        UI.err("Debes proporcionar al menos un comando o subcomando de Forgejo.")
        print("Ejemplo: ./manage.py cli -- help")
        sys.exit(1)
    cmd = ["podman", "exec", "-it", "forgejo-app", "forgejo"] + args.cli_args
    try:
        run_cmd(cmd, check=False)
    except subprocess.CalledProcessError:
        pass


def cmd_podman(args: argparse.Namespace) -> None:
    """Ejecuta cualquier comando Podman nativo en el espacio de almacenamiento del usuario forgejo."""
    if not args.podman_args:
        run_cmd(["podman", "ps", "-a"], check=False)
        return
    cmd = ["podman"] + args.podman_args
    try:
        run_cmd(cmd, check=False)
    except subprocess.CalledProcessError:
        pass


def cmd_prune(args: argparse.Namespace) -> None:
    """Limpia contenedores detenidos, redes huérfanas y capas sin usar."""
    UI.header("LIMPIEZA DE OBJETOS PODMAN HUÉRFANOS (PRUNE)")
    if args.all:
        UI.warn("Modo --all activo: también se eliminarán imágenes no usadas por contenedores activos.")
        confirm = input(" ¿Deseas continuar? [s/N]: ").strip().lower()
        if not (confirm.startswith("s") or confirm.startswith("y")):
            UI.info("Operación cancelada.")
            return
        cmd = ["podman", "system", "prune", "-a", "--force"]
    else:
        cmd = ["podman", "system", "prune", "--force"]

    UI.info("Ejecutando limpieza en el almacenamiento del usuario de servicio...")
    try:
        run_cmd(cmd, check=False)
        UI.ok("Limpieza completada exitosamente.")
    except subprocess.CalledProcessError as e:
        UI.err(f"Error durante prune: {e}")


def cmd_clean_images(args: argparse.Namespace) -> None:
    """Detiene contenedores y elimina las imágenes OCI de Forgejo y Postgres descargadas."""
    UI.header("LIMPIEZA DE IMÁGENES OCI (FORGEJO Y POSTGRESQL)")
    UI.warn("Esta acción eliminará las imágenes locales de Forgejo y PostgreSQL para liberar espacio (~1.5 GB).")
    UI.info("Tus datos y repositorios en ./data y ./postgres NO se verán afectados.")
    confirm = input(" ¿Deseas detener contenedores y eliminar las imágenes? [s/N]: ").strip().lower()
    if not (confirm.startswith("s") or confirm.startswith("y")):
        UI.info("Operación cancelada.")
        return

    # Detener contenedores primero
    run_cmd(["podman", "rm", "-f", "forgejo-app", "forgejo-db"], check=False)

    # Listar imágenes para borrar
    env = load_env()
    forgejo_ver = env.get("FORGEJO_VERSION", "17-rootless")
    images_to_remove = [
        f"codeberg.org/forgejo/forgejo:{forgejo_ver}",
        "docker.io/library/postgres:18",
    ]
    for img in images_to_remove:
        UI.info(f"Eliminando imagen: {img}")
        run_cmd(["podman", "rmi", "-f", img], check=False)

    # Limpieza residual
    run_cmd(["podman", "image", "prune", "-f"], check=False)
    UI.ok("Imágenes eliminadas y espacio liberado.")
    UI.info("La próxima vez que ejecutes './manage.py start', Podman volverá a descargarlas automáticamente.")


def cmd_config(args: argparse.Namespace) -> None:
    """Muestra información y ubicación de los archivos de configuración (.env y app.ini)."""
    UI.header("CONFIGURACIÓN DE FORGEJO (ENTORNO Y APP.INI)")
    env_file = BASE_DIR / ".env"
    ini_file = BASE_DIR / "data" / "custom" / "conf" / "app.ini"

    UI.section("1. Variables de Despliegue (.env)")
    print(f"  Ruta física en el host: {UI.BOLD}{UI.CYAN}{env_file}{UI.RESET}")
    print("  Gestiona: Puertos, IP de bind, tipo de base de datos, contraseñas y ROOT_URL.")
    print(f"  {UI.DIM}Nota: Las variables de .env tienen prioridad máxima al arrancar el contenedor.{UI.RESET}\n")

    UI.section("2. Archivo de Configuración de Forgejo (app.ini)")
    print(f"  Ruta física en el host: {UI.BOLD}{UI.CYAN}{ini_file}{UI.RESET}")
    print("  Gestiona: Registro público de usuarios, correo SMTP, límites LFS, OAuth2, cuotas, etc.")
    print(f"  {UI.DIM}Nota: Es un archivo en el host; puedes editarlo directamente con nano/vim.{UI.RESET}\n")

    if getattr(args, "edit", False):
        editor = os.environ.get("EDITOR") or shutil.which("nano") or shutil.which("vim") or "nano"
        subprocess.run([editor, str(ini_file)])
        UI.info("Recuerda reiniciar el servicio para aplicar cambios: ./manage.py restart")
    elif getattr(args, "show", False):
        if ini_file.exists():
            try:
                print(ini_file.read_text(encoding="utf-8"))
            except OSError as e:
                UI.err(f"No se pudo leer app.ini (comprueba permisos): {e}")
        else:
            UI.warn("app.ini aún no ha sido generado (inicia Forgejo una vez con './manage.py start').")
    else:
        print(f"  {UI.DIM}Para abrirlo en tu editor ejecuta:{UI.RESET} {UI.BOLD}{UI.CYAN}./manage.py config --edit{UI.RESET}")
        print(f"  {UI.DIM}Para ver el contenido actual:{UI.RESET}     {UI.BOLD}{UI.CYAN}./manage.py config --show{UI.RESET}\n")


def cmd_doctor(args: argparse.Namespace) -> None:
    """Ejecuta una batería completa de diagnósticos del entorno Gentoo y Rootless Podman."""
    UI.header("DIAGNÓSTICO DEL SISTEMA Y ENTORNO (DOCTOR)")
    current_user, current_uid, current_gid = get_current_user()
    UI.info(f"Usuario ejecutor: {current_user} (UID: {current_uid}, GID: {current_gid})")

    # 1. Comprobar cgroups v2
    cgroup_v2 = Path("/sys/fs/cgroup/cgroup.controllers").exists()
    if cgroup_v2:
        UI.ok("cgroups v2 activo en el kernel Gentoo.")
    else:
        UI.warn("cgroups v2 no detectado en /sys/fs/cgroup (puede limitar métricas en Podman).")

    # 2. Comprobar runtime crun
    crun_bin = shutil.which("crun")
    if crun_bin:
        crun_ver = subprocess.run([crun_bin, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
        UI.ok(f"Runtime OCI: {crun_ver}")
    else:
        UI.err("No se encontró el binario 'crun'.")

    # 3. Comprobar /etc/subuid y /etc/subgid
    has_subuid = False
    has_subgid = False
    for p, name in [("/etc/subuid", "subuid"), ("/etc/subgid", "subgid")]:
        f = Path(p)
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.startswith(f"{current_user}:") or line.startswith(f"{current_uid}:"):
                    if name == "subuid":
                        has_subuid = True
                    else:
                        has_subgid = True
    if has_subuid and has_subgid:
        UI.ok(f"Rangos de IDs subordinados configurados en /etc/subuid y /etc/subgid para {current_user}.")
    else:
        UI.warn(f"No se detectaron rangos subordinados completos para {current_user} en /etc/subuid o /etc/subgid.")

    # 4. Comprobar permisos en volúmenes
    perms_ok = check_volume_permissions(auto_warn=False)
    if perms_ok:
        UI.ok("Permisos de ./data y ./postgres correctos y accesibles por el usuario.")
    else:
        UI.err("Permisos de volúmenes incorrectos. Ejecuta: ./manage.py fix-permissions")

    # 5. Comprobar .env y variables clave
    env = load_env()
    if not env:
        UI.err("Archivo .env inexistente o vacío. Ejecuta ./setup.sh para configurarlo.")
    else:
        UI.ok("Archivo .env encontrado y cargado.")
        checks = [
            ("FORGEJO_VERSION", env.get("FORGEJO_VERSION")),
            ("POSTGRES_PASSWORD", "Configurado" if env.get("POSTGRES_PASSWORD") else None),
            ("PGDATA", env.get("PGDATA")),
            ("FORGEJO_HTTP_PORT", env.get("FORGEJO_HTTP_PORT")),
        ]
        for var_name, val in checks:
            if val:
                print(f"    • {var_name}: {val}")
            else:
                UI.warn(f"Variable {var_name} no definida en .env.")

    # 6. Comprobar daemon de podman
    pod_info = run_cmd(["podman", "info", "--format", "{{.Host.Security.Rootless}}"], check=False, capture=True)
    if pod_info.returncode == 0:
        is_rootless = pod_info.stdout.strip().lower() == "true"
        UI.ok(f"Podman funcionando en modo: {'Rootless (100% Seguro y Aislado)' if is_rootless else 'Root'}")
    else:
        UI.err("Podman no responde adecuadamente a 'podman info'.")

    # 7. Comprobar salud y autenticación en PostgreSQL (si es local)
    if env.get("DB_MODE", "local") == "local":
        ps_res = run_cmd(["podman", "ps", "--format", "{{.Names}}"], check=False, capture=True)
        if "forgejo-db" in ps_res.stdout:
            pg_user = env.get("POSTGRES_USER", "forgejo")
            pg_db = env.get("POSTGRES_DB", "forgejo")
            pg_pass = env.get("POSTGRES_PASSWORD", "")
            auth_cmd = [
                "podman", "exec", "-i",
                "-e", f"PGPASSWORD={pg_pass}",
                "forgejo-db",
                "psql", "-U", pg_user, "-d", pg_db, "-c", "SELECT 1;",
            ]
            auth_chk = run_cmd(auth_cmd, check=False, capture=True)
            if auth_chk.returncode == 0:
                UI.ok("Autenticación con PostgreSQL exitosa (credenciales de .env coinciden).")
            else:
                err_text = (auth_chk.stderr + auth_chk.stdout).strip()
                if "password authentication failed" in err_text.lower():
                    UI.err("¡Desincronización de contraseña detectada! PostgreSQL rechazó la contraseña de .env.")
                    UI.info("Para solucionarlo automáticamente ejecuta: ./manage.py sync-db-password")
                else:
                    UI.warn(f"Aviso en verificación de BD: {err_text}")
        else:
            UI.warn("El contenedor 'forgejo-db' no está en ejecución para validar la autenticación.")

    print("")


def cmd_install_cli(args: argparse.Namespace) -> None:
    """Instala el comando global 'forgejo' en /usr/local/bin/forgejo."""
    target_path = Path("/usr/local/bin/forgejo")
    manage_py = BASE_DIR / "manage.py"

    script_content = f"""#!/usr/bin/env bash
# ==============================================================================
# /usr/local/bin/forgejo - CLI global de administración de Forgejo en Gentoo
# ==============================================================================
set -euo pipefail
exec "{manage_py}" "$@"
"""
    UI.header("INSTALACIÓN DEL COMANDO GLOBAL 'forgejo'")
    if os.geteuid() == 0:
        try:
            target_path.write_text(script_content, encoding="utf-8")
            target_path.chmod(0o755)
            UI.ok(f"Comando global instalado exitosamente en: {target_path}")
            UI.info("Ahora puedes ejecutar desde cualquier lugar: 'forgejo status', 'forgejo logs', etc.")
        except OSError as e:
            UI.err(f"Error escribiendo en {target_path}: {e}")
    else:
        tmp_script = f"/tmp/forgejo_wrapper_{int(time.time())}.sh"
        try:
            Path(tmp_script).write_text(script_content, encoding="utf-8")
            Path(tmp_script).chmod(0o755)
            success = run_privileged(["cp", tmp_script, str(target_path)])
            run_privileged(["chmod", "0755", str(target_path)])
            try:
                os.remove(tmp_script)
            except OSError:
                pass
            if success:
                UI.ok(f"Comando global instalado exitosamente en: {target_path}")
                UI.info("Ahora puedes ejecutar desde cualquier lugar: 'forgejo status', 'forgejo logs', etc.")
            else:
                UI.err(f"No se pudo instalar en {target_path}. Requiere elevación de privilegios.")
        except OSError as e:
            UI.err(f"Error preparando instalador: {e}")


def cmd_uninstall(args: argparse.Namespace) -> None:
    """Desinstala el servicio OpenRC y revierte la configuración."""
    setup_py = BASE_DIR / "setup.py"
    if setup_py.exists():
        cmd = [sys.executable, str(setup_py), "--revert"]
        if getattr(args, "purge", False):
            cmd.append("--purge")
        subprocess.run(cmd)
    else:
        UI.err(f"No se encontró setup.py en {setup_py}")


# ==============================================================================
# PARSER PRINCIPAL DE ARGUMENTOS CLI
# ==============================================================================
def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="manage.py",
        description="CLI de Operaciones y Administración de Forgejo en Gentoo Linux (Podman Rootless).",
        epilog="Ejemplo: ./manage.py start  |  ./manage.py status  |  ./manage.py doctor",
    )

    subparsers = parser.add_subparsers(dest="command", help="Comandos disponibles / Available commands")

    # start
    p_start = subparsers.add_parser("start", help="Inicia los contenedores de Forgejo y Base de Datos")
    p_start.add_argument("-f", "--force", action="store_true", help="Ignora advertencias de permisos e intenta arrancar")

    # stop
    subparsers.add_parser("stop", help="Detiene los contenedores con gracia de 30 segundos")

    # down
    subparsers.add_parser("down", help="Detiene y elimina contenedores y redes OCI (datos en ./data y ./postgres intactos)")

    # restart
    subparsers.add_parser("restart", help="Reinicia limpiamente todos los servicios")

    # status
    subparsers.add_parser("status", help="Muestra el estado de contenedores, puertos y salud")

    # logs
    p_logs = subparsers.add_parser("logs", help="Muestra y sigue los registros de los contenedores en tiempo real")
    p_logs.add_argument("service", nargs="?", help="Servicio específico (opcional: server, db)")

    # backup
    subparsers.add_parser("backup", help="Crea una copia de seguridad consistente de la base de datos y repositorios")

    # create-admin
    subparsers.add_parser("create-admin", help="Asistente interactivo para crear un usuario administrador de Forgejo")

    # reset-admin-password / reset-password / change-password
    p_reset = subparsers.add_parser("reset-admin-password", help="Restablece o cambia la contraseña de un usuario en Forgejo")
    p_reset.add_argument("username", nargs="?", default="admin", help="Nombre del usuario (por defecto: admin)")
    subparsers.add_parser("reset-password", help="Alias de reset-admin-password")
    subparsers.add_parser("change-password", help="Alias de reset-admin-password")

    # sync-db-password
    subparsers.add_parser("sync-db-password", help="Sincroniza la contraseña de PostgreSQL en la BD con POSTGRES_PASSWORD de .env")

    # upgrade
    p_upg = subparsers.add_parser("upgrade", help="Asistente interactivo de actualización en caliente sin tiempo de inactividad")
    p_upg.add_argument("--check", action="store_true", help="Solo comprueba si existen nuevas versiones sin actualizar")

    # fix-permissions
    p_fix = subparsers.add_parser("fix-permissions", help="Corrige propiedad y permisos de ./data y ./postgres")
    p_fix.add_argument("-u", "--user", help="Usuario de destino (por defecto el usuario actual)")

    # doctor
    subparsers.add_parser("doctor", help="Diagnóstico integral del kernel Gentoo, cgroups, Podman rootless y permisos")

    # prune
    p_prune = subparsers.add_parser("prune", help="Limpia contenedores detenidos, redes huérfanas y capas sin usar")
    p_prune.add_argument("-a", "--all", action="store_true", help="Elimina también imágenes no usadas")

    # clean-images
    subparsers.add_parser("clean-images", help="Elimina las imágenes locales de Forgejo y PostgreSQL para liberar espacio")

    # config
    p_cfg = subparsers.add_parser("config", help="Muestra rutas y opciones de configuración (.env y app.ini)")
    p_cfg.add_argument("-e", "--edit", action="store_true", help="Abre app.ini con el editor de texto del sistema")
    p_cfg.add_argument("-s", "--show", action="store_true", help="Muestra el contenido de app.ini en terminal")

    # podman
    p_podman = subparsers.add_parser("podman", help="Passthrough directo a Podman en el almacenamiento del usuario de servicio")
    p_podman.add_argument("podman_args", nargs=argparse.REMAINDER, help="Argumentos pasados directamente a podman")

    # cli
    p_cli = subparsers.add_parser("cli", help="Ejecuta comandos internos de la CLI de Forgejo dentro del contenedor")
    p_cli.add_argument("cli_args", nargs=argparse.REMAINDER, help="Argumentos pasados directamente al binario forgejo")

    # install-cli
    subparsers.add_parser("install-cli", help="Instala el comando global 'forgejo' en /usr/local/bin/forgejo")

    # uninstall / revert
    p_uninst = subparsers.add_parser("uninstall", help="Desinstala el servicio OpenRC y revierte la configuración")
    p_uninst.add_argument("--purge", "--purge-data", action="store_true", help="Solicita purgar y eliminar todos los datos (./data, ./postgres, .env) con doble confirmación")
    p_rev = subparsers.add_parser("revert", help="Alias de uninstall")
    p_rev.add_argument("--purge", "--purge-data", action="store_true", help="Solicita purgar y eliminar todos los datos (./data, ./postgres, .env) con doble confirmación")

    return parser


def main() -> None:
    # 1. Atajo directo para comandos nativos de Podman en el usuario de servicio:
    # Ej: forgejo ps -a, forgejo images, forgejo rm -f ...
    podman_direct = {"ps", "images", "rm", "rmi", "inspect", "top", "stats", "system", "volume", "network"}
    if len(sys.argv) > 1 and sys.argv[1] in podman_direct:
        cmd = ["podman"] + sys.argv[1:]
        res = run_cmd(cmd, check=False)
        sys.exit(res.returncode)

    # 2. Soporte para comandos nativos de Forgejo:
    # Ej: forgejo admin user list
    known_commands = {
        "start", "stop", "down", "restart", "status", "logs", "backup",
        "create-admin", "reset-admin-password", "reset-password", "change-password",
        "sync-db-password", "upgrade", "fix-permissions", "doctor", "config",
        "prune", "clean-images", "podman", "cli", "install-cli",
        "uninstall", "revert", "-h", "--help",
    }
    if len(sys.argv) > 1 and sys.argv[1] not in known_commands and not sys.argv[1].startswith("-"):
        cli_args = sys.argv[1:]
        cmd = ["podman", "exec", "-it", "forgejo-app", "forgejo"] + cli_args
        try:
            res = run_cmd(cmd, check=False)
            sys.exit(res.returncode)
        except subprocess.CalledProcessError as e:
            sys.exit(e.returncode)

    parser = create_parser()

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()

    commands = {
        "start": cmd_start,
        "stop": cmd_stop,
        "down": cmd_down,
        "restart": cmd_restart,
        "status": cmd_status,
        "logs": cmd_logs,
        "backup": cmd_backup,
        "create-admin": cmd_create_admin,
        "reset-admin-password": cmd_reset_admin_password,
        "reset-password": cmd_reset_admin_password,
        "change-password": cmd_reset_admin_password,
        "sync-db-password": cmd_sync_db_password,
        "upgrade": cmd_upgrade,
        "fix-permissions": cmd_fix_permissions,
        "doctor": cmd_doctor,
        "config": cmd_config,
        "prune": cmd_prune,
        "clean-images": cmd_clean_images,
        "podman": cmd_podman,
        "cli": cmd_cli,
        "install-cli": cmd_install_cli,
        "uninstall": cmd_uninstall,
        "revert": cmd_uninstall,
    }

    cmd_fn = commands.get(args.command)
    if cmd_fn:
        cmd_fn(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
