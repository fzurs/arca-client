---
name: arca-client
description: Cómo usar la librería Python arca-client para los web services de ARCA (ex AFIP). Usala cuando el proyecto importe arca_client o haya que emitir facturas electrónicas A, B o C, notas de crédito o débito, pedir un CAE, generar el PDF con QR, verificar facturas de proveedores (WSCDC), consultar los datos de una CUIT (WSPCI) o configurar certificados y el ticket de acceso (WSAA). Incluye el patrón de integración con Django (tareas en segundo plano, caché del ticket en Postgres, reconciliación ante cortes) y qué le corresponde a un frontend React.
---

# arca-client

Cliente Python (`pip install "arca-client[pdf]"`, importa como `arca_client`) para los web
services SOAP de ARCA. Esta skill está escrita para **arca-client 0.6.x**. Si el proyecto
usa otra versión, contrastá con el README del paquete instalado antes de confiar en los
detalles.

## Reglas que no se negocian

1. **Nunca reintentar `create_invoice_*` ni `create_*_note_*` a ciegas.** Cada llamada
   pide el número siguiente: si la anterior se autorizó y no te enteraste, emitís un
   duplicado con validez fiscal. Solo se reintenta si se sabe que no se emitió nada (ver
   la tabla de abajo). Si no, se verifica con `wsfe.get_voucher(...)`. Detalle en
   [references/cortes-y-errores.md](references/cortes-y-errores.md).
2. **Una respuesta que no se entiende nunca es un rechazo.** Cualquier error que no esté
   en la tabla deja el comprobante "a verificar", no "rechazado".
3. **Importes como `Decimal`, `str` o `int`, nunca `float`.** La librería rechaza `float`.
   Redondeo half even (criterio de ARCA).
4. **El ticket de acceso (TA) dura 12 h y ARCA no da otro mientras haya uno vigente**
   (`coe.alreadyAuthenticated`). Si se pierde, no se puede facturar hasta que venza.
   No borres la caché de tickets ni uses `get_ticket(..., force=True)`. Con varios
   procesos o contenedores, la caché tiene que ser compartida (ver
   [references/autenticacion.md](references/autenticacion.md)).
5. **Emitir en homologación también consume numeración** (sin validez fiscal). Avisale
   al usuario antes de correr algo que llame a `create_*`. Las consultas son seguras:
   `last_voucher_number`, `get_voucher`, `condiciones_iva_receptor`, `tipos_iva`,
   `tipos_tributo`, `verify_qr`, `verify_voucher`, `get_constancia`.
6. **Datos sensibles fuera del repo:** certificados (`.crt`/`.key`), la clave de la
   clave privada y los tickets. En tests y ejemplos usá CUIT ficticias (ej. 30712345671).
7. **Los tests del proyecto nunca llaman a ARCA:** mockeá el servicio propio que envuelve
   a la librería, o los métodos de `WSFE`.

## Qué no se emitió y se puede reintentar

| Excepción al emitir | ¿Se emitió? | Qué hacer |
|---|---|---|
| `ValueError` o `TypeError` | No: validación local, antes de llamar (`TypeError` = importe `float`). Hasta 0.6.1, también salía de una respuesta autorizada que no se podía leer: con esa versión, "verificar" | Corregir los datos |
| `WSFEError` | No: ARCA lo rechazó (códigos en `e.codes`) | Mostrar `e.errores` y `e.observaciones` |
| `WSAAError` | No: falló la autenticación, antes de enviar | Revisar el certificado; reintentar solo si `e.retryable` |
| `WSFEConnectionError` con `safe_to_retry=True` | No: ARCA confirmó que no lo registra | Se puede reintentar **una vez** |
| `WSFEConnectionError` con `safe_to_retry=False` | **No se sabe** | Pasar a "verificar" con `get_voucher(e.punto_venta, e.tipo, e.numero)` |
| Cualquier otra excepción | **No se sabe** | Pasar a "verificar" (buscar desde el último número conocido) |

## Mapa de la API

```python
from arca_client import WSAA, WSCDC, WSFE, WSPCI, Environment

wsaa = WSAA.from_alias("miapp", Environment.PRODUCCION, base_dir="/srv/app/certs")
wsfe = WSFE(wsaa)  # la CUIT emisora sale del certificado
wscdc = WSCDC(wsaa)
wspci = WSPCI(wsaa)
```

| Necesidad | Usar | Referencia |
|---|---|---|
| Certificado, ambiente, caché del TA | `WSAA`, `WSAA.from_alias`, `FileTicketCache`, caché propia | [autenticacion.md](references/autenticacion.md) |
| Factura C (monotributista) | `wsfe.create_invoice_c` | [emision.md](references/emision.md) |
| Factura A o B (responsable inscripto) | `wsfe.create_invoice_a`, `wsfe.create_invoice_b` | [emision.md](references/emision.md) |
| Notas de crédito y débito | `wsfe.create_credit_note_a`, `wsfe.create_debit_note_b`, etc. | [emision.md](references/emision.md) |
| PDF con QR | `render_invoice_pdf`, `Item`, `Emisor`, `Receptor`, `neto_por_alicuota` | [emision.md](references/emision.md) |
| Validar el punto de venta | `wsfe.points_of_sale`, `PuntoVenta.emite_cae` | [emision.md](references/emision.md) |
| Cortes, rechazos, reconciliación | `WSFEConnectionError`, `wsfe.get_voucher` | [cortes-y-errores.md](references/cortes-y-errores.md) |
| Verificar facturas de proveedores | `wscdc.verify_qr`, `wscdc.verify_voucher` | [consultas.md](references/consultas.md) |
| Datos de un cliente por CUIT | `wspci.get_constancia` | [consultas.md](references/consultas.md) |
| Integrar en Django | servicio, modelo, tareas, caché en Postgres | [django.md](references/django.md) |
| Frontend React | estados, doble envío, PDF, escaneo de QR | [react.md](references/react.md) |

Qué comprobante emite cada uno:

| Emisor | Receptor | Método |
|---|---|---|
| Monotributista | Cualquiera | `create_invoice_c` (y `create_credit_note_c` / `create_debit_note_c`) |
| Responsable inscripto | Responsable inscripto o monotributista | `create_invoice_a` (y notas A) |
| Responsable inscripto | Consumidor final, exento, no categorizado, etc. | `create_invoice_b` (y notas B) |

## Errores frecuentes de agentes

- **Llamar a `create_*` dentro de `transaction.atomic()`** o dentro de un request HTTP
  (incluido el webhook de un cobro). Si el proceso muere o algo hace rollback, se borra
  el registro de que se pidió el CAE y el próximo intento duplica la factura. El peor caso
  de una emisión supera el timeout típico de gunicorn. La emisión va en un worker, con el
  intento confirmado en la base antes de llamar (ver
  [cortes-y-errores.md](references/cortes-y-errores.md)).
- Pedir el TA dentro de `transaction.atomic()` con la caché en la base: un rollback lo
  borra y ARCA no da otro por 12 h.
- Usar `FileTicketCache` con contenedores que no comparten disco, o `LocMemCache`, o un
  Redis sin persistencia.
- Con un solo emisor, crear un `WSFE` por request: se recarga el WSDL. Uno por proceso
  (`functools.cache`). Con un certificado por cliente, uno por operación está bien.
- Usar el backend real de ARCA en desarrollo o tests. Un `WSFE` falso por defecto y
  `real` solo donde se quiera emitir.
- Cargar precios con IVA como neto (o al revés) en comprobantes A y B: ver
  [emision.md](references/emision.md).
- Inventar nombres de campos de ARCA (`FEDetResponse`, etc.) a partir del manual de
  WSFEv1: la librería ya devuelve dataclasses (`ComprobanteAutorizado`, `Constatacion`,
  `Constancia`). Usá sus atributos.
- Facturar a la propia CUIT: ARCA lo rechaza con 10069 (`WSFEError`, no consume número).
- Usar en producción el punto de venta de la web de ARCA (Comprobantes en línea): ARCA
  lo rechaza con 11002 (`WSFEError`, no consume número). Hace falta uno dado de alta para
  web services (ver [emision.md](references/emision.md)). En homologación no aparece.
- Suponer moneda extranjera o Factura de Crédito Electrónica MiPyME (FCE): **no están
  soportadas** (solo pesos, tipos 1, 2, 3, 6, 7, 8, 11, 12 y 13).
