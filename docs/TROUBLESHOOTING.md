# Guía de Diagnóstico y Resolución de Incidencias (Troubleshooting)

Este manual aborda los problemas más comunes al operar **Forgejo** con **PostgreSQL 18** en Gentoo Linux y proporciona procedimientos claros y comandos paso a paso para su diagnóstico y resolución.

---

## 1. Problemas de Red y Puertos

### 1.1. El puerto 3000 o 2222 ya está en uso
* **Síntoma:** Al arrancar el stack, Podman muestra el error:  
  `Error: rootlessport: bind: address already in use`
* **Diagnóstico:**  
  Comprueba qué proceso del host está ocupando el puerto:
  ```bash
  ss -tlpn | grep -E ':(3000|2222)'
  ```
* **Solución:**  
  Edita el archivo `.env` y asigna puertos libres:
  ```bash
  FORGEJO_HTTP_PORT=3001
  FORGEJO_SSH_PORT=2223
  ```
  Reinicia el servicio:
  ```bash
  ./manage.py restart
  ```

---

## 2. Base de Datos PostgreSQL y Autenticación

### 2.1. Bucle de reinicio de Forgejo (Crash Loop / "Up 1 second") por desincronización de contraseña
* **Síntoma:**  
  El contenedor `forgejo-db` permanece en ejecución, pero `forgejo-app` se reinicia continuamente cada pocos segundos:
  ```text
  CONTAINER ID  IMAGE                                         STATUS
  dabd687bc5a8  docker.io/library/postgres:18                 Up 2 minutes (healthy)
  6d1e15bdfbd7  codeberg.org/forgejo/forgejo:17.0.2-rootless  Up 1 second
  ```
  Al inspeccionar los registros con `./manage.py logs server`, se observa:
  ```text
  [FATAL] Failed to initialize ORM engine: dial tcp 127.0.0.1:5432: connect: connection refused
  # O bien:
  pq: password authentication failed for user "forgejo"
  ```
* **Causa:**  
  El directorio `./postgres` ya contenía un cluster previamente inicializado con una contraseña anterior, pero el archivo `.env` tiene un valor de `POSTGRES_PASSWORD` diferente (por ejemplo, generado tras una reconfiguración con `setup.py`). Las imágenes oficiales de PostgreSQL **ignoran** la variable `POSTGRES_PASSWORD` si la base de datos ya fue inicializada.
* **Solución Rápida:**  
  Ejecuta la utilidad de sincronización de credenciales:
  ```bash
  ./manage.py sync-db-password
  ```
  La herramienta detectará la discrepancia y te ofrecerá:
  1. Actualizar la contraseña en el cluster activo de PostgreSQL mediante `ALTER USER`.
  2. O sincronizar el archivo `.env` con la clave correcta.
  Tras la sincronización, reinicia el stack:
  ```bash
  ./manage.py restart
  ```

### 2.2. Forgejo no puede conectar a la base de datos local (Connection Refused)
* **Diagnóstico:**  
  Comprueba si el contenedor de PostgreSQL responde al chequeo de salud:
  ```bash
  ./manage.py podman ps | grep forgejo-db
  ./manage.py podman exec -it forgejo-db pg_isready -U forgejo -d forgejo
  ```
* **Solución:**  
  Revisa los logs específicos de PostgreSQL:
  ```bash
  ./manage.py logs db
  ```
  Si el volumen `./postgres` tiene permisos incorrectos, corrígelos mediante:
  ```bash
  ./manage.py fix-permissions
  ```

### 2.3. Fallo en el Túnel SSH hacia la Base de Datos Remota
* **Síntoma:** `scripts/tunnel-db.sh` no logra establecer la conexión o se cae intermitentemente.
* **Diagnóstico:**  
  Comprueba el estado del socket de control del túnel:
  ```bash
  ./scripts/tunnel-db.sh status
  ```
  Prueba la conexión SSH manual con modo detallado (`-vvv`):
  ```bash
  ssh -vvv -i /root/.ssh/id_ed25519 -p 22 root@servidor-bd.remoto.com
  ```
* **Solución:**  
  1. Verifica que la clave pública esté en `~/.ssh/authorized_keys` del servidor remoto.
  2. Asegúrate de que el puerto local 5432 no esté siendo usado por un PostgreSQL nativo en Gentoo (`/etc/init.d/postgresql stop` si existe).

---

## 3. Namespaces Rootless y "Contenedor no Encontrado"

### 3.1. Error: `no container with name or ID "forgejo-app" found`
* **Síntoma:**  
  Al ejecutar comandos de gestión (ej. crear administrador o consultar el estado de Podman) aparece:
  ```text
  [ ✖ ] No se pudo crear el usuario administrador: Error: no container with name or ID "forgejo-app" found
  ```
* **Causa:**  
  En Podman Rootless, el almacenamiento de contenedores (`storage-path`) está completamente aislado por cada usuario Linux:
  - El usuario `root` consulta `/var/lib/containers/storage`.
  - El usuario de servicio sin privilegios (por defecto `forgejo`) almacena sus contenedores en `~forgejo/.local/share/containers/storage`.
  Si ejecutas `podman ps` directamente desde tu cuenta personal o desde `root` sin entrar al contexto del usuario de servicio, Podman no verá los contenedores de Forgejo.
* **Solución:**  
  Utiliza siempre el CLI unificado `./manage.py`, el cual detecta automáticamente si estás corriendo como `root` y redirige la ejecución al contexto de `FORGEJO_SERVICE_USER`:
  ```bash
  ./manage.py podman ps -a
  ./manage.py create-admin
  ```
  Si necesitas ejecutar comandos manuales de Podman desde la terminal como root:
  ```bash
  runuser -u forgejo -- podman ps -a
  ```

---

## 4. Gestión y Recuperación de Usuarios Administradores

### 4.1. Olvido de contraseña de la cuenta administradora
* **Síntoma:** No puedes acceder a la interfaz web de Forgejo con tu cuenta administradora (ej. `administrator`).
* **Solución:**  
  Restablece la contraseña directamente desde el host sin necesidad de acceder a la web:
  ```bash
  ./manage.py reset-admin-password
  # O indicando el usuario específico:
  ./manage.py reset-admin-password administrador
  ```
  Introduce la nueva contraseña de forma segura. El cambio surtirá efecto de forma inmediata.

### 4.2. Error: `CreateUser: name is reserved [name: admin]` al registrar administrador
* **Síntoma:**  
  Al intentar crear el usuario `admin`, Forgejo devuelve `Command error: CreateUser: name is reserved [name: admin]`.
* **Causa:**  
  En Forgejo y Gitea, la palabra `admin` es una palabra reservada nativa (`setting.ReservedUsernames`) porque colisiona directamente con la ruta web `/admin` (panel de administración global). Forgejo no permite registrar cuentas con nombres reservados (`admin`, `api`, `explore`, etc.).
* **Solución:**  
  Utiliza un nombre alternativo como `administrator`, `forgejo-admin` o tu nombre de usuario. `./manage.py create-admin` previene este error y utiliza `administrator` como valor predeterminado seguro.

---

## 5. Permisos de Archivos y SELinux en Gentoo Linux

### 5.1. Error de permisos en `./data` o `./postgres` (Permission Denied)
* **Diagnóstico:**  
  En un entorno Podman Rootless, los directorios de volúmenes deben pertenecer al UID/GID del usuario del servicio en el host (e.g. `forgejo`), con permisos `0700`.
  En sistemas con Gentoo Hardened / SELinux activo, revisa posibles denegaciones AVC:
  ```bash
  ausearch -m avc -ts recent 2>/dev/null || true
  ```
* **Solución:**  
  Aplica la corrección automática de permisos integrada:
  ```bash
  ./manage.py fix-permissions
  ```
  Si utilizas SELinux, asegúrate de que los contextos de contenedor estén aplicados:
  ```bash
  chcon -R -t container_file_t ./data ./postgres
  ```

---

## 6. Desinstalación y Purga Completa de Datos

### 6.1. ¿Cómo resetear completamente la instalación para empezar desde cero?
* **Procedimiento:**  
  Si deseas eliminar todos los datos, bases de datos y configuraciones:
  ```bash
  ./manage.py uninstall --purge
  # O bien:
  ./setup.py --revert --purge
  ```
  El asistente solicitará una confirmación explícita escribiendo la palabra clave obligatoria `ELIMINAR` para evitar pérdidas accidentales.
* **Desinstalación Segura (por defecto):**  
  Si solo ejecutas `./manage.py uninstall` (sin `--purge`), se detendrán los servicios y se desinstalará OpenRC, pero tus repositorios en `./data` y tus datos de `./postgres` permanecerán **completamente intactos**.

---

## 7. Problemas en la Migración desde GitBucket

### 7.1. Error 401 o 403 al llamar a la API de Forgejo
* **Causa:** El token de acceso proporcionado a `migrate_gitbucket.py` no tiene suficientes permisos.
* **Solución:**  
  Genera un nuevo token desde la cuenta `admin` en **Configuración de Usuario -> Aplicaciones** marcando todos los permisos (`all`), o al menos:
  - `admin:read`, `admin:write`
  - `repo:read`, `repo:write`
  - `user:read`, `user:write`

### 7.2. Repositorios de gran tamaño tardan mucho o fallan por timeout
* **Solución:**  
  Si un repositorio supera varios gigabytes, puedes aumentarle el timeout en `scripts/migrate_gitbucket.py` o empujarlo manualmente a través de la red local:
  ```bash
  cd /ruta/gitbucket/repositories/propietario/repo.git
  git push --mirror http://TOKEN@127.0.0.1:3000/propietario/repo.git
  ```

---

## 8. Inspección Rápida de Logs y Diagnóstico del Sistema

Para diagnosticar el estado del stack en cualquier momento:

```bash
# Diagnóstico completo de dependencias, permisos y runtime:
./manage.py doctor

# Todos los logs del stack en tiempo real:
./manage.py logs

# Solo logs de Forgejo:
./manage.py logs server

# Solo logs de PostgreSQL:
./manage.py logs db
```
