# Frontend React

El frontend **nunca** habla con ARCA ni ve certificados, tickets o claves: todo pasa por
la API de Django. Su trabajo es no generar duplicados y mostrar bien los estados.

## Emitir

- Al confirmar, `POST` a un endpoint que crea el envío y responde `202` con su id (ver
  [django.md](django.md)). La emisión corre en segundo plano.
- **Evitar el doble envío:**
  - deshabilitá el botón mientras hay un pedido en curso;
  - mandá una clave de idempotencia (por ejemplo, un `crypto.randomUUID()` generado al
    abrir el formulario) en un header o en el body;
  - el backend responde con el mismo envío si la clave ya existe.

  Igual, el backend es el que rechaza un segundo envío en curso: el frontend solo evita
  que pase seguido.
- Consultá el estado del envío (polling cada 2-3 s con backoff, o SSE/WebSocket si el
  proyecto ya lo tiene) hasta que salga de `pendiente`, `enviando` o `verificar`.

## Estados y textos sugeridos

| Estado | Mostrar | Acciones |
|---|---|---|
| `pendiente`, `enviando` | "Solicitando el CAE a ARCA…" | Ninguna |
| `verificar` | "ARCA no respondió a tiempo. Estamos verificando si la factura se emitió; no la vuelvas a emitir." | Ninguna (como mucho, "Avisarme cuando termine") |
| `autorizado` | Número `00001-00000042`, CAE y vencimiento | Descargar PDF, enviar por email |
| `rechazado` | Mensajes de ARCA (`errores`, `observaciones`, con código) | Corregir datos y reintentar |
| `fallido` | "ARCA no registró la factura. Podés volver a intentar." | Reintentar (crea un envío nuevo) |

- `verificar` **no es un error** ni un rechazo. No ofrezcas "Reintentar" en ese estado:
  es justo lo que duplica facturas.
- Los mensajes de ARCA vienen en español con un código. Mostrá ambos (el código ayuda en
  soporte). Para los frecuentes, un texto propio: 10069 = "No se puede facturar a la CUIT
  del propio emisor"; 11002 = "El punto de venta no está habilitado para facturación
  electrónica por web services. Revisalo en ARCA".
- Importes: recibilos de la API como string (`"1210.00"`) y mostralos con
  `Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS" })`. No hagas cuentas
  de IVA en el frontend con `number`: los totales los calcula el backend (la librería
  redondea half even por alícuota). Para un preview, pedile el cálculo al backend.

## PDF

- Link a un endpoint de Django que devuelve `application/pdf` (`<a href=… download>` o
  `window.open`). No generes el PDF en el navegador: el QR y los datos fiscales salen del
  comprobante autorizado.
- Si hace falta mostrar el QR aparte, pedí el texto al backend (`qr_url(factura)`) y
  renderizalo con cualquier librería de QR.

## Alta de cliente por CUIT (WSPCI)

- Input con máscara `XX-XXXXXXXX-X`. Validá el dígito verificador también en el cliente,
  como ayuda, pero la validación real es la del backend.
- Al salir del campo, consultá el endpoint que llama a `get_constancia` y **proponé** los
  datos (denominación, domicilio, condición frente al IVA) en campos editables.
- Si la condición frente al IVA viene vacía (`None` en el backend), obligá a elegirla. No
  pongas "Consumidor final" como default.
- Distinguí "CUIT inexistente" (`PersonaNoEncontrada`) de "ARCA no respondió". En el
  segundo caso, dejá cargar los datos a mano.

## Verificar factura de proveedor (WSCDC)

- Escaneá el QR con la cámara (por ejemplo, con `BarcodeDetector` donde exista o una
  librería de lectura de QR) y mandá el **texto completo** al backend, que llama a
  `verify_qr` con el documento de la empresa como receptor.
- Resultado:
  - `aprobada` → OK;
  - no aprobada → mostrar observaciones (100, 105, 107, 110…);
  - error de ARCA → "No se pudo verificar", que **no** es lo mismo que "inválida".
- Recordá en la UI que ARCA tolera ~$1 de diferencia en el importe: mostrá también el
  importe que se cargó para compararlo.
