# Consultas: WSCDC (verificar comprobantes) y WSPCI (datos de una CUIT)

Ninguno de los dos emite nada: se pueden llamar libremente, también en homologación.

## WSCDC: verificar facturas de proveedores

Consulta si un comprobante recibido existe y está autorizado con esos datos. Sirve para
controlar facturas antes de registrarlas o pagarlas. Certificado autorizado a `wscdc`.

```python
from datetime import date

from arca_client import WSCDC, CbteTipo, DocTipo

wscdc = WSCDC(wsaa)  # la CUIT que consulta sale del certificado

# Con el texto del QR (lo más simple). Exigiendo que la factura esté a tu nombre:
resultado = wscdc.verify_qr(texto_qr, doc_tipo_receptor=DocTipo.CUIT, doc_nro_receptor=30712345671)

# Con los datos impresos, si no hay QR
resultado = wscdc.verify_voucher(
    cuit_emisor=30712345671,
    punto_venta=3,
    tipo=CbteTipo.FACTURA_A,  # o cualquier código de ARCA, ej. 201
    numero=42,
    fecha=date(2026, 10, 19),
    importe_total="1210.00",
    codigo_autorizacion="76123456789012",
)

if not resultado.aprobada:
    print(resultado.observaciones, resultado.errores)
```

- `Constatacion.aprobada` es `True` solo si ARCA responde "A" sin errores. Si es `False`,
  `observaciones`/`errores` dicen por qué (100: el CAE no existe, 105: el número no
  corresponde, 107: la fecha no corresponde, 110: el importe no corresponde).
- **ARCA tolera alrededor de $1 de diferencia en el importe** y no devuelve el registrado.
  Para un control exacto, compará además con lo que tenés cargado.
- **Pasá siempre tu documento como receptor en `verify_qr`** cuando verificás facturas a
  tu nombre. Si el QR trae otro receptor, se lanza `ValueError` sin consultar. Si no lo
  pasás, una factura auténtica emitida a otra persona sale aprobada.
- `resultado.comprobante` (`ComprobanteConsultado`) tiene los datos con los que se
  consultó. Con `verify_qr`, salen del QR: comparalos con tus registros.
- `WSCDCError`: ARCA no procesó la consulta (por ejemplo, falta de autorización). **No**
  significa que la factura sea inválida: no se pudo verificar.
- `RespuestaNoReconocida`: respuesta ilegible. Tampoco es un rechazo.
- `parse_qr_url(texto)` valida y devuelve el JSON del QR (importe como `Decimal`).
  Un QR mal formado lanza `ValueError`: el QR lo arma quien emite, tratalo como entrada
  no confiable.
- Otras consultas: `wscdc.tipos_comprobante()`, `wscdc.tipos_documento()`,
  `wscdc.modalidades()`, `wscdc.estado()` (este último sin ticket).

## WSPCI: datos de un contribuyente

Completa la ficha de un cliente a partir de su CUIT. Certificado autorizado a
`ws_sr_constancia_inscripcion`.

```python
from arca_client import WSPCI, PersonaNoEncontrada, WSPCIError

wspci = WSPCI(wsaa)

try:
    c = wspci.get_constancia("30-71234567-1")  # acepta con o sin guiones
except ValueError:
    ...  # dígito verificador inválido: no se llamó a ARCA
except PersonaNoEncontrada:
    ...  # ARCA no registra esa CUIT
except WSPCIError:
    ...  # no se pudo consultar: no dice nada del contribuyente

c.denominacion  # razón social o "APELLIDO NOMBRE"
c.tipo_persona  # TipoPersona.FISICA / TipoPersona.JURIDICA
c.activa  # estado_clave == "ACTIVO"
str(c.domicilio_fiscal) if c.domicilio_fiscal else ""
c.condicion_iva  # CondicionIVAReceptor o None
c.categoria_monotributo  # Categoria o None
```

- **`condicion_iva` es una deducción de la librería, no un dato de ARCA**, y puede ser
  `None`:
  - con errores en la constancia;
  - si no hay impuestos de IVA o de monotributo, o están los dos;
  - con monotributo social.

  Nunca la conviertas en "consumidor final" por defecto: si es `None`, que elija el
  usuario. Solo devuelve `RESPONSABLE_MONOTRIBUTO` o `IVA_RESPONSABLE_INSCRIPTO`.
- Si `errores_constancia`, `errores_regimen_general` o `errores_monotributo` tienen
  contenido, esa sección puede estar incompleta. Que falte un dato no significa que no
  exista.
- **Una CUIT con `errores_constancia` puede venir sin datos** (pasó en homologación con
  el domicilio fiscal electrónico pendiente): sin nombre, domicilio ni estado. Como
  `activa` es `estado_clave == "ACTIVO"`, da `False` también cuando no hay estado. No le
  digas al usuario que está inactiva: mostrá "sin datos".
- Solo se consulta por CUIT o CUIL: un DNI no se puede consultar.
- Usa el mismo certificado que `wsfe`, pero hay que autorizarlo también a este servicio.
  Si falta, falla la consulta (`coe.notAuthorized`) sin afectar la facturación: no lo
  exijas para habilitar la facturación.
- No registres en logs la CUIT consultada ni la respuesta.
- `wspci.dummy()` informa el estado del servicio sin pedir ticket.
- Probado solo en homologación y con pocos casos. Ante una respuesta rara, mostrala al
  usuario en vez de deducir.

Uso típico en un alta de cliente:

1. El usuario escribe la CUIT.
2. El backend consulta `get_constancia` y propone denominación, domicilio y condición
   frente al IVA.
3. El usuario confirma o corrige.
4. Se guarda lo confirmado.

Si el emisor es responsable inscripto, con eso se elige la letra: A para responsable inscripto o monotributista; B para el resto.
