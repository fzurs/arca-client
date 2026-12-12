# Autenticación: certificados, ambiente y ticket de acceso

## Certificado

Cada CUIT emisora necesita un certificado X.509 de ARCA autorizado a cada servicio que use:
`wsfe` (facturar), `wscdc` (constatar), `ws_sr_constancia_inscripcion` (WSPCI). Cada
servicio se autoriza aparte. Si falta la autorización, ARCA responde `coe.notAuthorized`.

- `arca-setup` (asistente interactivo, lo corre una persona con teclado, no un agente)
  genera la clave y el CSR, guía la emisión en ARCA y deja
  `certs/<ambiente>/<alias>.crt|.key`.
- Homologación: WSASS. Producción: *Administración de Certificados Digitales* y
  *Administrador de Relaciones de Clave Fiscal*.
- Los certificados vencen. `WSAAError` con `code == "cms.cert.expired"` significa que hay
  que renovarlo.

```python
from pathlib import Path

from arca_client import WSAA, Environment, certificate_paths, cuit_from_certificate

BASE_DIR = Path("/srv/app")
wsaa = WSAA.from_alias("miapp", Environment.PRODUCCION, base_dir=BASE_DIR / "certs")
# Equivale a WSAA(cert, key, env, ...). Si falta un archivo: ArcaError con la ruta.

cert_path, key_path = certificate_paths("miapp", "produccion", base_dir=BASE_DIR / "certs")
cuit_from_certificate(cert_path)  # "30712345671" o None
```

`WSAA(cert, key, env=Environment.HOMOLOGACION, *, key_password=None, cache=None,
hash_algorithm=None, timeout=30)`: `cert` y `key` aceptan una ruta o el PEM en `bytes`
(útil si vienen de un secreto o de la base). `key_password` es `bytes`.

Siempre pasá `base_dir` absoluto: por defecto es `"certs"`, relativo al directorio actual.

### Un emisor o un certificado por cliente

- **Un solo emisor** (una tienda que factura con su CUIT): certificado y clave en archivos
  montados en el servidor (`certificate_paths` en `settings`), y un `WSFE` por proceso
  (`functools.cache`).
- **Varios emisores** (un SaaS donde cada cliente factura con su CUIT): la credencial se
  guarda en la base, con la clave privada **cifrada**, y se arma un `WSAA` por operación
  desde los `bytes`:

  ```python
  from arca_client import WSAA, WSFE, Environment

  wsaa = WSAA(
      credencial.certificado.encode(),  # PEM
      credencial.clave_pem().encode(),  # descifrada en el momento
      Environment(credencial.ambiente),
      cache=DbTicketCache(),
  )
  wsfe = WSFE(wsaa, cuit=credencial.cuit)
  ```

  Crear el cliente por operación está bien porque el TA vive en la caché compartida. Lo
  que se repite es la carga del WSDL.
- Para que la aplicación genere la clave y el CSR sin `arca-setup` (un asistente web), el
  módulo `arca_client.certificates` tiene `generate_private_key()`,
  `private_key_pem(key, password=None)`, `build_csr(key, cuit, organization, alias)`,
  `csr_pem(csr)` y `certificate_matches_key(cert_pem, key)`. No se exportan en
  `arca_client`: importalos desde el módulo.
- Guardá la huella y el vencimiento del certificado (`cms.cert.expired` deja sin
  facturar). Avisá antes de que venza.

## Ambiente

`Environment.HOMOLOGACION` (pruebas, sin validez fiscal) o `Environment.PRODUCCION`.
Leelo de configuración (variable de entorno), nunca hardcodeado. Los certificados de un
ambiente no sirven en el otro.

## Ticket de acceso (TA)

`wsaa.get_ticket(servicio)` devuelve un `AccessTicket` vigente (lo usan `WSFE`, `WSCDC` y
`WSPCI` por dentro: casi nunca hace falta llamarlo directamente). El TA:

- dura 12 h y se reutiliza hasta 5 minutos antes de vencer;
- es una credencial: guardalo con permisos restringidos o cifrado;
- **no se puede pedir otro mientras el anterior esté vigente** (`coe.alreadyAuthenticated`).
  Si se pierde, no se puede usar ese servicio hasta que venza (hasta 12 h).

Por eso importa dónde se guarda:

| Despliegue | Caché recomendada |
|---|---|
| Un solo proceso, o varios en la misma máquina **compartiendo disco** | `FileTicketCache` (la de por defecto) |
| Varios procesos o contenedores que **no comparten disco**, con Postgres | Caché en la base + `pg_advisory_lock` (ver abajo). No hace falta Redis |
| Ya tienen Redis | Caché en Redis (un cache de Django) con lock por `add` (ver abajo). En producción en otro proyecto |
| Tests | `MemoryTicketCache()` (se pierde al terminar el proceso) |

`FileTicketCache`:

- guarda en `$ARCA_TA_CACHE`, `$XDG_CACHE_HOME/arca-client/tickets/` o
  `~/.cache/arca-client/tickets/`;
- la carpeta tiene que ser privada (0700 y del usuario), si no lanza `ArcaError`;
- coordina procesos de la misma máquina con un archivo `.lock`;
- en Docker, la carpeta tiene que estar en un volumen que sobreviva a los deploys y que
  compartan todos los contenedores que usan ARCA.

### Caché propia

Cualquier objeto con `get(key) -> AccessTicket | None` y `set(key, ticket)` sirve. Si
además tiene `lock(key)` (un context manager), `get_ticket` lo usa para que un solo
proceso le pida el TA a ARCA y los demás lo lean de la caché. `AccessTicket.to_dict()` y
`AccessTicket.from_dict(...)` lo serializan.

### Caché en Postgres con Django

Patrón en producción en un proyecto con `web` (gunicorn) y `worker` en contenedores sin
disco compartido:

```python
import hashlib
import json
from contextlib import contextmanager

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import connection, models

from arca_client import AccessTicket


class TicketArca(models.Model):
    clave = models.CharField(max_length=200, unique=True)
    datos = models.BinaryField()  # AccessTicket.to_dict() cifrado con Fernet
    vence = models.DateTimeField()
    actualizado = models.DateTimeField(auto_now=True)


class DbTicketCache:
    """Caché del TA en Postgres, compartida por todos los procesos y contenedores."""

    def __init__(self):
        self._fernet = Fernet(settings.ARCA_TA_FERNET_KEY)

    def get(self, key):
        fila = TicketArca.objects.filter(clave=key).first()
        if fila is None:
            return None
        try:
            return AccessTicket.from_dict(json.loads(self._fernet.decrypt(bytes(fila.datos))))
        except (InvalidToken, ValueError, KeyError):
            return None

    def set(self, key, ticket):
        TicketArca.objects.update_or_create(
            clave=key,
            defaults={
                "datos": self._fernet.encrypt(json.dumps(ticket.to_dict()).encode()),
                "vence": ticket.expiration_time,
            },
        )

    @contextmanager
    def lock(self, key):
        if connection.in_atomic_block:
            # Un rollback borraría el TA recién obtenido y ARCA no da otro por 12 h.
            raise RuntimeError("No pidas el TA de ARCA dentro de transaction.atomic()")
        digest = hashlib.sha256(f"arca-ta:{key}".encode()).digest()
        lock_id = int.from_bytes(digest[:8], "big", signed=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", [lock_id])
        try:
            yield
        finally:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [lock_id])
```

Puntos clave:

- **Lock de sesión (`pg_advisory_lock`), no de transacción
  (`pg_advisory_xact_lock`)**: así no hace falta una transacción abierta, y `set` hace el
  commit apenas llega el TA (autocommit), aunque después falle otra cosa.
- **Nada que pida el TA va dentro de `transaction.atomic()`.** Eso incluye cualquier
  llamada a `WSFE`, `WSCDC` o `WSPCI`. El chequeo de `in_atomic_block` lo hace fallar
  rápido. En los tests de Django que corren dentro de una transacción (`TestCase`), usá
  `MemoryTicketCache` o mockeá el servicio.
- Si Postgres está detrás de PgBouncer en modo *transaction pooling*, los locks de sesión
  no funcionan. Usá una conexión directa (otro alias de base) para la caché.
- La clave Fernet (`ARCA_TA_FERNET_KEY`) va en un secreto, no en el repo. Se genera con
  `Fernet.generate_key()`. `cryptography` ya es dependencia de arca-client. Para poder
  rotarla, usá `MultiFernet` con una lista de claves (la primera cifra, todas descifran)
  y un comando que vuelva a cifrar con `rotate`. Si se pierde la clave, se pierden los TA
  y, si con ella cifrás la clave privada, también los certificados.
- En `set` se pueden borrar de paso los TA vencidos.
- Si el proceso muere con el lock tomado, Postgres lo libera al cerrarse la conexión.

### Caché en Redis

Con un cache de Django sobre Redis (`django.core.cache.backends.redis.RedisCache`):

```python
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from django.core.cache import caches

from arca_client import AccessTicket


class DjangoTicketCache:
    PREFIX = "arca:ta"
    LOCK_TIMEOUT = 60  # más que el timeout del WSAA: un lock abandonado vence solo

    def __init__(self, cache=None):
        self._cache = cache or caches["arca"]

    @contextmanager
    def lock(self, key):
        lock_key = f"{self.PREFIX}:{key}:lock"
        token = uuid4().hex
        while not self._cache.add(lock_key, token, timeout=self.LOCK_TIMEOUT):  # SET NX
            time.sleep(0.1)
        try:
            yield
        finally:
            if self._cache.get(lock_key) == token:  # pudo vencer y tomarlo otro
                self._cache.delete(lock_key)

    def get(self, key):
        data = self._cache.get(f"{self.PREFIX}:{key}")
        return AccessTicket.from_dict(data) if data else None

    def set(self, key, ticket):
        ttl = int((ticket.expiration_time - datetime.now(timezone.utc)).total_seconds())
        if ttl > 0:
            self._cache.set(f"{self.PREFIX}:{key}", ticket.to_dict(), timeout=ttl)
```

- **Redis tiene que persistir** (`--appendonly yes` y un volumen) y **no desalojar**
  claves (sin `maxmemory`, o `maxmemory-policy noeviction`). Si un reinicio o el desalojo
  borran el TA, no se puede facturar hasta 12 h.
- Un cache aparte (`CACHES["arca"]`), no el `default`: así no se borra con un
  `cache.clear()` ni comparte la política de memoria con el resto.
- Nunca `LocMemCache` ni `DummyCache` para esto: no se comparten entre procesos.
- El TA queda en texto plano en Redis: la instancia tiene que ser privada (red interna,
  sin puerto publicado), o cifrá el TA como en la caché de Postgres.
