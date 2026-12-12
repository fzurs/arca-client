# Integración con Django

Patrones tomados de dos proyectos en producción con Django + Postgres + React:

- un **SaaS** donde cada cliente factura con su propio certificado: Docker Compose con `web`
  (gunicorn) y `worker` (`manage.py db_worker` de django-tasks-db), sin disco
  compartido, y el TA en Postgres;
- una **tienda** que factura con una sola CUIT al cobrar: certificado en archivos y el TA
  en Redis.

Adaptalos si el proyecto usa Celery u otra cola: lo importante son las reglas, no la
herramienta.

## Estructura

```
facturacion/
├── arca.py        # arma WSAA/WSFE/WSPCI (reales o falsos según settings)
├── tickets.py     # caché del TA (ver autenticacion.md)
├── cifrado.py     # MultiFernet para la clave privada y los tickets (si van en la base)
├── models.py      # Comprobante, credencial, TicketArca
├── emision.py     # confirmar, enviar, verificar y vigilar: la única puerta hacia create_*
├── pdf.py         # arma el PDF desde lo guardado
├── tasks.py       # tareas que llaman a emision.py
└── views.py       # crean pedidos y leen estados; nunca llaman a create_*
```

## Configuración

```python
# settings.py
import os
from pathlib import Path

from arca_client import certificate_paths

BASE_DIR = Path(__file__).resolve().parent.parent

ARCA_BACKEND = os.environ.get("ARCA_BACKEND", "fake")  # "real" solo donde se quiera salir a ARCA
ARCA_ENV = os.environ.get("ARCA_ENV", "homologacion")
# Un solo emisor: donde los deja arca-setup, o rutas explícitas en producción
ARCA_CERT_PATH, ARCA_KEY_PATH = certificate_paths("miapp", ARCA_ENV, BASE_DIR / "certs")
```

- **Un backend falso por defecto:** desarrollo, tests y e2e nunca salen a internet; solo
  `ARCA_BACKEND="real"` lo hace. Un check de despliegue (`manage.py check --deploy`) puede
  exigir `real` en producción.
- **No mezcles backends en un mismo punto de venta y ambiente:** lo emitido con el falso
  no existe en ARCA, y su número choca con la numeración real después.
- Certificados (un emisor): volumen o secreto de solo lectura en **todos** los contenedores
  que usan ARCA. Nunca en la imagen ni en el repo (`certs/`, `*.key` en `.gitignore`).
- Credenciales por cliente: en la base, con la clave privada cifrada (ver
  [autenticacion.md](autenticacion.md)).

```python
# facturacion/arca.py, un solo emisor
from functools import cache

from django.conf import settings

from arca_client import WSAA, WSFE, Environment

from .tickets import DjangoTicketCache


@cache
def get_wsfe() -> WSFE:
    if settings.ARCA_BACKEND != "real":
        return FakeWSFE()  # propio del proyecto, ver "Tests"
    wsaa = WSAA(
        settings.ARCA_CERT_PATH,
        settings.ARCA_KEY_PATH,
        Environment(settings.ARCA_ENV),
        cache=DjangoTicketCache(),
    )
    return WSFE(wsaa)
```

## Caché del ticket de acceso

Con varios procesos o contenedores, `FileTicketCache` solo sirve si **todos** comparten
la misma carpeta. Si no, cada uno pediría su propio TA y ARCA rechaza el segundo
(`coe.alreadyAuthenticated`) durante 12 h. Opciones con código en
[autenticacion.md](autenticacion.md): Postgres + `pg_advisory_lock` de sesión, o un cache
de Django sobre Redis persistente.

Con la caché en Postgres: **nada que pida el TA va dentro de `transaction.atomic()`**
(tampoco `ATOMIC_REQUESTS = True` en vistas que consultan WSPCI o WSCDC). Un rollback
borra el TA recién obtenido.

## Modelo

Un solo modelo con una máquina de estados alcanza:

```python
from django.db import models


class EstadoComprobante(models.TextChoices):
    BORRADOR = "borrador"
    EMITIENDO = "emitiendo"  # confirmado; el worker lo envía
    AUTORIZADO = "autorizado"
    RECHAZADO = "rechazado"  # seguro que no se emitió: editable y se puede reemitir
    VERIFICAR = "verificar"  # no se sabe si ARCA lo autorizó


class Comprobante(models.Model):
    estado = models.CharField(max_length=12, choices=EstadoComprobante.choices)
    # Datos fiscales congelados al confirmar: emisor, receptor, tipo, importes
    ambiente = models.CharField(max_length=12)
    cuit_emisor = models.CharField(max_length=11)
    punto_venta = models.PositiveIntegerField()
    tipo = models.PositiveSmallIntegerField()  # CbteTipo
    receptor_doc_tipo = models.PositiveSmallIntegerField()
    receptor_doc_nro = models.BigIntegerField()
    receptor_condicion_iva = models.PositiveSmallIntegerField()
    total = models.DecimalField(max_digits=15, decimal_places=2)
    importe_neto = models.DecimalField(max_digits=15, decimal_places=2)
    importe_iva = models.DecimalField(max_digits=15, decimal_places=2)
    # Envío y reconciliación
    envio_iniciado = models.DateTimeField(null=True)  # lo tomó un worker
    fecha = models.DateField(null=True)  # se fija al tomarlo
    numero_base = models.PositiveIntegerField(null=True)  # último autorizado antes de enviar
    numero_intentado = models.PositiveIntegerField(null=True)  # e.numero si hubo corte
    # Resultado
    numero = models.PositiveIntegerField(null=True)
    cae = models.CharField(max_length=14, blank=True)
    cae_vencimiento = models.DateField(null=True)
    errores = models.JSONField(default=list)  # [{"codigo": 10016, "mensaje": "..."}]
    observaciones = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cuit_emisor", "ambiente", "punto_venta", "tipo", "numero"],
                name="comprobante_numero_unico",
            )
        ]
```

- **Fiscal en vivo hasta confirmar, congelado después:** mientras es borrador, letra y
  receptor se calculan del cliente; al confirmar se copian al comprobante junto con el
  emisor y los importes. El PDF y la verificación usan lo congelado.
- **Inmutable una vez autorizado:** `save()` y `delete()` lo impiden. Se anula con una
  nota de crédito, no borrándolo.
- Importes en `DecimalField`, pasados a la librería como `Decimal`.
- Ítems en su propio modelo, para poder regenerar el PDF.

## Flujo

1. **Confirmar** (view, rápido, sin ARCA): `select_for_update`, validar, comparar con el
   total y el tipo que vio el usuario, congelar, pasar a `emitiendo` y encolar con
   `transaction.on_commit`. Responder 202.
2. **Enviar** (worker): los pasos confirmados de
   [cortes-y-errores.md](cortes-y-errores.md#la-regla-que-más-se-rompe-confirmar-el-intento-antes-de-llamar-a-arca):
   tomar con update condicional, programar la vigilancia, guardar `numero_base`, pedir el
   CAE fuera de `atomic` y clasificar el resultado.
3. **Vigilar y verificar** (tarea diferida que se reprograma): resuelve `verificar` y los
   envíos colgados.

```python
# facturacion/tasks.py
from django.tasks import task

from . import emision


@task
def enviar_comprobante(comprobante_id: int) -> None:
    emision.enviar(comprobante_id)


@task
def verificar_comprobante(comprobante_id: int, intento: int = 0) -> None:
    emision.vigilar(comprobante_id, intento)
```

**Emitir al cobrar (webhooks):** no factures dentro del request del webhook ni dentro de
su transacción. Guardá el pago, creá el comprobante en `emitiendo` y encolá. El webhook
responde rápido. Si el proveedor de pagos lo repite, la condición "un comprobante por
pedido" (bajo `select_for_update`) evita el segundo. Un comando periódico puede encolar
los pedidos cobrados que quedaron sin comprobante, nunca los que están en `emitiendo` o
`verificar`.

## Tests

- Mockeá el servicio propio o usá un `WSFE` falso. Un patrón útil: una subclase de `WSFE`
  que reemplaza solo `_service()` y `_auth()`. Así corren las validaciones y la
  recuperación de cortes reales de la librería. **Depende de métodos privados:** fijá la
  versión de arca-client y revisalo al actualizar.
- Con la caché en Postgres, los `TestCase` corren dentro de una transacción: usá
  `MemoryTicketCache` o el backend falso.
- Con `ImmediateBackend` de django.tasks (e2e), las tareas corren en el momento y no hay
  diferidas: la vigilancia no corre.
- Probá al menos: rechazo de ARCA, corte con `safe_to_retry` en ambos valores, una
  excepción no prevista, la tarea entregada dos veces, y verificar con y sin
  `numero_base`.

## Despliegue

- **Worker con tiempo de apagado largo** (`stop_grace_period: 10m` en Compose, o el
  equivalente en systemd/Kubernetes) para que un deploy no corte una emisión a mitad de
  camino. Si igual se corta, la vigilancia lo pasa a `verificar`.
- **Timeout de gunicorn:** cualquier llamada a ARCA que quede en un request (probar la
  conexión, WSPCI al dar de alta un cliente) tiene que entrar en el timeout de gunicorn.
  Calculá llamadas × `timeout` y ajustá uno de los dos. La emisión no va en un request.
- `--scale worker=N` es seguro gracias al update condicional y al reintento de
  numeración (10016) de la librería.

## PDF

- Se genera **desde lo guardado**, reconstruyendo el `ComprobanteAutorizado` con los
  campos del modelo (o con `get_voucher` si falta algo). Así, si falla al emitir, no se
  pierde el CAE y se regenera al pedirlo.
- Los ítems que van al PDF tienen que ser los mismos que se usaron para el neto
  (`neto_por_alicuota`), o `render_invoice_pdf` lanza `ValueError` (ver
  [emision.md](emision.md)).
- En homologación, marcalo: `copias=("HOMOLOGACIÓN: SIN VALIDEZ FISCAL",)`.
- Servilo desde Django con `FileResponse`. Si se guarda en S3, el frontend necesita la
  misma origin para compartirlo con `fetch`, así que conviene que pase por Django igual.
- No guardes PDFs con datos de clientes en el repo ni en carpetas públicas de `MEDIA`.

## Agentes de IA dentro de la aplicación

Si la aplicación tiene un asistente con herramientas: que **prepare borradores, pero no
emita** ni mande emails a terceros. Emitir y enviar lo confirma una persona. Las
herramientas que consultan ARCA (WSPCI) corren fuera de transacción.

## Datos personales

No registres en logs la CUIT consultada, la respuesta de WSPCI, direcciones de email ni
`WSFEConnectionError.respuesta`. Registrá el id del comprobante y el código de error.
