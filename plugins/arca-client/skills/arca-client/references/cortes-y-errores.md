# Cortes, rechazos y reconciliación

El riesgo principal al emitir es **duplicar una factura**: se pide el CAE, se corta la
conexión, ARCA lo autorizó igual, y alguien vuelve a llamar a `create_invoice_*`, que pide
el número **siguiente** y emite otra. La librería se defiende sola de los cortes que puede
detectar. La aplicación tiene que hacer el resto.

## Qué hace la librería ante un corte

Si después de enviar `FECAESolicitar` hay un timeout, error de red, SOAP Fault o una
respuesta que no puede interpretar, consulta ese mismo número con `FECompConsultar` (hasta
`recovery_attempts` veces, esperando `recovery_delay` segundos):

| Resultado | Qué pasa |
|---|---|
| Existe con los datos enviados (importes, documento, fecha) | Devuelve el `ComprobanteAutorizado`, como si no hubiera habido corte |
| ARCA no lo registra | `WSFEConnectionError(safe_to_retry=True)` |
| La consulta también falla | `WSFEConnectionError(safe_to_retry=False)` |
| Existe con otros datos | `WSFEConnectionError(safe_to_retry=False)` (otro proceso usó el número) |

`WSFEConnectionError` trae `punto_venta`, `tipo`, `numero` y `safe_to_retry`. Si el corte
fue una respuesta ilegible, `respuesta` la tiene completa (no va en el mensaje porque puede
tener CUIT y CAE: no la loguees sin filtrar).

## Excepciones al emitir

| Excepción | ¿Se emitió? | Estado sugerido |
|---|---|---|
| `ValueError`, `TypeError` | No (validación local). Hasta 0.6.1 también podía ser una respuesta autorizada que no se pudo leer: con esa versión, `verificar` | `rechazado` (error de datos) |
| `WSFEError` | No (rechazo explícito de ARCA) | `rechazado`, con `e.codes`, `e.errores`, `e.observaciones` |
| `WSAAError` | No (autenticación, antes de enviar) | `rechazado` con un mensaje según `e.code` |
| `requests.RequestException` | No: la librería atrapa las de `FECAESolicitar`, así que estas son de antes (último número, ticket, WSDL) | `rechazado` ("no se pudo conectar") |
| `WSFEConnectionError`, `safe_to_retry=True` | No | reintentar **una vez**; si vuelve a fallar, `rechazado` |
| `WSFEConnectionError`, `safe_to_retry=False` | No se sabe | `verificar`, guardando `e.numero` |
| Cualquier otra excepción | No se sabe | `verificar` |
| El proceso muere a mitad de camino | No se sabe | lo detecta la vigilancia (ver abajo) y pasa a `verificar` |

Códigos que conviene reconocer:

- **10016** (`WSFEError`): número o fecha fuera de orden. La librería ya reintenta si el
  número avanzó. Si llega a la aplicación, suele ser una fecha anterior a la del último
  comprobante de ese punto de venta y tipo.
- **10069** (`WSFEError`): el receptor es la CUIT del emisor. Validalo antes, incluyendo el
  DNI del dueño persona física cargado como cliente.
- **11002** y **10005** (`WSFEError`): el punto de venta no está habilitado para web
  services con CAE (solo en producción; el 11002 sale ya de `last_voucher_number`, el
  10005 al emitir con un punto de venta de contingencia CAEA). Es configuración en ARCA,
  no datos del comprobante: no reintentar hasta que el usuario cree o corrija el punto de
  venta (ver [emision.md](emision.md)).
- `WSAAError.code`: `coe.notAuthorized` (certificado sin autorizar a `wsfe`),
  `coe.alreadyAuthenticated` (hay un TA vigente que no está en la caché: esperar hasta
  12 h), `cms.cert.expired`, `cms.cert.untrusted` (certificado de otro ambiente).
- Las `observaciones` pueden venir también en un comprobante **autorizado**
  (`factura.observaciones`): no son errores, pero conviene guardarlas.

## La regla que más se rompe: confirmar el intento antes de llamar a ARCA

Si se llama a `create_*` **dentro de `transaction.atomic()`**, cualquier cosa que haga
rollback borra el registro de que se pidió un CAE:

- el proceso muere a mitad de la llamada (gunicorn mata al worker por timeout, un deploy,
  falta de memoria);
- una excepción no prevista se propaga;
- falla el guardado del resultado (`DatabaseError` después de autorizar).

El comprobante queda como si nunca se hubiera enviado. Si ARCA lo autorizó, el próximo
intento (manual, por cron o por un webhook repetido) emite **otro número**: un duplicado
con validez fiscal.

El peor caso de una emisión es largo. La librería no tiene un límite total: suma
`last_voucher_number` + ticket + `FECAESolicitar` + `recovery_attempts` consultas, cada
una con hasta `timeout` segundos (30 por defecto), más las esperas. Puede superar varias
veces el timeout de gunicorn. Por eso la emisión va en un worker y se guarda en pasos
confirmados:

1. **Tomar el comprobante** con un update condicional y commit:
   `filter(pk=…, estado="emitiendo", envio_iniciado__isnull=True).update(envio_iniciado=now)`.
   Si actualiza 0 filas, otro proceso ya lo tomó (la cola puede entregar una tarea dos
   veces).
2. **Programar la vigilancia antes de pedir el CAE** (una tarea diferida, ver abajo).
3. **Guardar `numero_base = wsfe.last_voucher_number(pv, tipo)`** y hacer commit.
4. Llamar a `create_*` **fuera de cualquier transacción**.
5. Guardar el resultado según la tabla. Lo que se haga después de autorizar (PDF, emails,
   cambiar el estado del pedido) va en `try/except` propio: un fallo ahí no puede
   deshacer ni ocultar el CAE.

## Verificar y vigilar

**Verificar** busca en ARCA lo que quedó sin confirmar:

```python
from arca_client import CbteTipo


def candidatos(wsfe, comprobante) -> list[int]:
    if comprobante.numero_intentado is not None:  # e.numero de WSFEConnectionError
        return [comprobante.numero_intentado]
    if comprobante.numero_base is None:
        return []  # se cortó antes de consultar el número: no se pidió el CAE
    ultimo = wsfe.last_voucher_number(comprobante.punto_venta, CbteTipo(comprobante.tipo))
    ocupados = numeros_ya_guardados_desde(comprobante.numero_base)  # de otros comprobantes
    return [n for n in range(comprobante.numero_base + 1, ultimo + 1) if n not in ocupados]


def verificar(wsfe, comprobante) -> None:
    tipo = CbteTipo(comprobante.tipo)
    for numero in candidatos(wsfe, comprobante):
        registrado = wsfe.get_voucher(comprobante.punto_venta, tipo, numero)
        if registrado is not None and coincide(comprobante, registrado):
            return autorizar(comprobante, registrado)
    rechazar(comprobante, "ARCA no registró este comprobante: no se emitió.")
    # Si ARCA no contesta, la excepción deja todo como estaba y se reintenta más tarde.
```

- `coincide` compara `importe_total`, `importe_neto`, `importe_iva`, `doc_tipo`, `doc_nro`
  y `fecha` (por eso la fecha se fija al tomar el comprobante y se guarda).
- Excluí los números que ya tienen otro comprobante local, y poné una restricción única en
  (CUIT emisora, ambiente, punto de venta, tipo, número): dos comprobantes iguales (misma
  venta a consumidor final el mismo día) no pueden quedarse con el mismo CAE.
- **Nunca** pases a rechazado porque ARCA no contesta. Solo con una respuesta.

**Vigilar** es una tarea que se reprograma sola (por ejemplo, 2 min, 4, 8… hasta 1 h)
mientras el comprobante siga en `emitiendo` o `verificar`:

- si sigue en `emitiendo` con `envio_iniciado` de hace más de 10 minutos, el worker murió:
  pasa a `verificar`;
- si está en `verificar`, llama a `verificar`.

Se encola **antes** de pedir el CAE y en la cola persistente (por ejemplo
`task.using(run_after=…).enqueue(...)` de django.tasks con un backend en la base), así
cubre que el worker muera sin necesidad de cron. Con `ImmediateBackend` (tests) no hay
diferido: ahí el envío termina antes de responder.

## Lo que ve y hace el usuario

- **Confirmar lo que se vio:** el pedido de emitir recibe el total y el tipo que vio el
  usuario, y se rechaza si el borrador cambió entretanto (otra pestaña, un agente).
- **Doble clic:** al confirmar, bajo `select_for_update`, se rechaza si ya no está
  editable. Si es una nota, bloqueá también la factura asociada, para que dos notas a la
  vez no se pasen del saldo.
- **Cancelar** solo mientras el worker no lo tomó (`envio_iniciado` nulo). Después puede
  estar en ARCA.
- **Volver a emitir** solo desde `rechazado`. Desde `verificar` nunca: hay que esperar.
- **Una factura por origen:** un pedido u orden no se factura de nuevo salvo que la
  anterior esté rechazada o anulada del todo con notas de crédito.

## Errores de otros servicios

- `WSCDCError`: ARCA no procesó la constatación. **No** dice que la factura sea inválida.
- `WSPCIError` / `PersonaNoEncontrada`: ver [consultas.md](consultas.md).
- Todas heredan de `ArcaError`.
