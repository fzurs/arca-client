# Emisión de comprobantes (WSFEv1)

Todos los métodos devuelven un `ComprobanteAutorizado` (dataclass inmutable) con
`numero`, `cae`, `cae_vencimiento`, `fecha`, `importe_total`, `importe_neto`,
`importe_iva`, `iva` (lista de `IvaAlicuota`), `tributos`, `doc_tipo`, `doc_nro`,
`condicion_iva_receptor`, `observaciones`, etc. Si ARCA rechaza, lanzan `WSFEError`.
Ante un corte, `WSFEConnectionError` (ver [cortes-y-errores.md](cortes-y-errores.md)).

`WSFE(wsaa, cuit=None, *, timeout=30, recovery_attempts=3, recovery_delay=2.0,
numbering_attempts=3)`: la CUIT emisora sale del certificado si no se pasa.

## Qué hace la librería sola

- Pide el último número autorizado (`FECompUltimoAutorizado`) y usa el siguiente.
- Si otro proceso le gana el número (rechazo 10016 y el último avanzó), reintenta con el
  siguiente, hasta `numbering_attempts` veces. Es seguro: un rechazo no consume número.
  No hace falta serializar la numeración del lado de la aplicación.
- Ante un corte después de enviar, consulta ese número con `FECompConsultar` y, si ARCA
  lo tiene con los mismos datos, lo devuelve como si no hubiera pasado nada.
- Valida localmente importes, documento (dígito verificador de CUIT/CUIL), fechas de
  servicio y que la condición frente al IVA del receptor corresponda a la clase.
- Informa siempre la condición frente al IVA del receptor (RG 5616). Para consumidor
  final sin identificar se completa sola.
- Solo pesos (`MonId=PES`). La fecha por defecto es hoy en horario de Argentina.

## Factura C (monotributista)

Se pasa el **importe total**; neto = total (menos tributos, si hay).

```python
from datetime import date

from arca_client import Concepto, CondicionIVAReceptor, DocTipo

# Consumidor final sin identificar, productos
factura = wsfe.create_invoice_c(punto_venta=1, importe_total="1500.00")

# Servicios a un receptor con CUIT
factura = wsfe.create_invoice_c(
    punto_venta=1,
    importe_total="25000.00",
    concepto=Concepto.SERVICIOS,
    doc_tipo=DocTipo.CUIT,
    doc_nro=30712345671,
    condicion_iva_receptor=CondicionIVAReceptor.IVA_RESPONSABLE_INSCRIPTO,
    servicio_desde=date(2026, 10, 1),
    servicio_hasta=date(2026, 10, 31),
    vencimiento_pago=date(2026, 11, 10),
)
```

Con `Concepto.SERVICIOS` o `Concepto.PRODUCTOS_Y_SERVICIOS` hay que informar
`servicio_desde` y `servicio_hasta`. `vencimiento_pago` es opcional (si falta, se usa
la fecha de emisión) y no puede ser anterior a ella. Con `Concepto.PRODUCTOS` las fechas
de servicio se ignoran.

## Factura A y B (responsable inscripto)

Se pasa el **neto por alícuota**. La librería calcula el IVA de cada alícuota y el total.

```python
from arca_client import Alicuota, CondicionIVAReceptor, TipoTributo, Tributo

factura = wsfe.create_invoice_a(
    punto_venta=1,
    doc_nro=30712345671,  # CUIT del receptor, obligatoria en la A
    condicion_iva_receptor=CondicionIVAReceptor.IVA_RESPONSABLE_INSCRIPTO,
    neto={Alicuota.IVA_21: "1000.00", Alicuota.IVA_10_5: "500.00"},
    exento="100.00",
    tributos=[Tributo(TipoTributo.PERCEPCION_IIBB, base_imponible="1500.00", alicuota="3")],
)

# B: consumidor final sin identificar por defecto
factura_b = wsfe.create_invoice_b(punto_venta=1, neto={Alicuota.IVA_21: "1000.00"})
```

- `ImpTotal = neto + no_gravado + exento + IVA + tributos`.
- A: receptor responsable inscripto o monotributista (`arca_client.wsfe.CONDICIONES_A`). B: el
  resto: consumidor final, exento, no categorizado, etc. (`arca_client.wsfe.CONDICIONES_B`). Si no corresponde,
  `ValueError` antes de llamar.
- Alícuotas: `IVA_0`, `IVA_2_5`, `IVA_5`, `IVA_10_5`, `IVA_21`, `IVA_27`.
- La B también informa el IVA discriminado a ARCA. Lo que cambia es el PDF: precios con
  IVA incluido.
- El tope a partir del cual hay que identificar al consumidor final en la B lo valida ARCA.
- `Tributo(tipo, base_imponible, alicuota, importe=None, descripcion="")`: si falta
  `importe`, se calcula `base × alícuota / 100`.

### Precios con IVA incluido (B a consumidor final)

A un consumidor final se le dice el precio final, pero la librería recibe el **neto** y
calcula el IVA (no se puede informar el IVA a mano). Si el sistema guarda precios con IVA:

- Derivá el neto por alícuota: el que, con su IVA redondeado, más se acerque a la suma de
  los precios finales. Repartí el centavo de diferencia en el ítem más grande.
- **Algunos totales finales no se alcanzan:** al 21 % el total salta de a 1 o 2 centavos
  (por ejemplo, $160.000 da $159.999,99). En un empate, elegí el menor para no cobrar de
  más, y mostrale al usuario el total que se va a autorizar antes de confirmar.
- Los totales del sistema, los ítems del PDF y la emisión tienen que salir de las mismas
  líneas. Si se separan, el PDF falla.
- No pongas a un agente o a un usuario a cargar "neto" cuando piensa en precio final: es
  un error típico que suma el IVA dos veces.

Para elegir la letra a partir del receptor, `wspci.get_constancia(cuit).condicion_iva`
ayuda, pero puede ser `None` (ver [consultas.md](consultas.md)). En ese caso decide el
usuario, no el código.

## Notas de crédito y débito

Mismos argumentos que la factura de su letra, más `asociado=` (un `ComprobanteAutorizado`
o `ComprobanteAsociado(tipo, punto_venta, numero)`) **o** `periodo=(desde, hasta)`.
El asociado tiene que ser de la misma letra.

```python
from datetime import date

from arca_client import Alicuota, CbteTipo, ComprobanteAsociado, CondicionIVAReceptor

nota = wsfe.create_credit_note_a(
    punto_venta=1,
    asociado=factura,
    doc_nro=30712345671,
    condicion_iva_receptor=CondicionIVAReceptor.IVA_RESPONSABLE_INSCRIPTO,
    neto={Alicuota.IVA_21: "100.00"},
)
wsfe.create_credit_note_b(
    punto_venta=1,
    asociado=ComprobanteAsociado(CbteTipo.FACTURA_B, 1, 42),
    neto={Alicuota.IVA_21: "1000.00"},
)
wsfe.create_credit_note_c(1, "500.00", asociado=factura)
wsfe.create_debit_note_c(1, "100.00", periodo=(date(2026, 9, 1), date(2026, 9, 30)))
```

Métodos: `create_credit_note_a`, `create_debit_note_a`, `create_credit_note_b`,
`create_debit_note_b`, `create_credit_note_c`, `create_debit_note_c`.

## Consultas seguras

```python
from arca_client import CbteTipo

wsfe.last_voucher_number(1, CbteTipo.FACTURA_C)  # 0 si no hay ninguno
wsfe.points_of_sale()  # [PuntoVenta(numero=24, emision_tipo='CAE - Monotributo', ...)]
wsfe.get_voucher(1, CbteTipo.FACTURA_C, 42)  # ComprobanteAutorizado o None
wsfe.condiciones_iva_receptor("A")  # {1: 'IVA Responsable Inscripto', 6: ...}
wsfe.tipos_iva()
wsfe.tipos_tributo()
```

`get_voucher` devuelve también el detalle de IVA, tributos y asociados: sirve para
reconstruir un comprobante que no se guardó completo.

## PDF con QR (extra `pdf`)

ARCA no genera el PDF: lo arma el emisor. `render_invoice_pdf` devuelve `bytes`.

```python
from datetime import date

from arca_client import Alicuota, Emisor, Item, Receptor, neto_por_alicuota, render_invoice_pdf

emisor = Emisor(
    razon_social="Empresa Ficticia S.A.",
    domicilio="Av. Siempre Viva 123, CABA",
    inicio_actividades=date(2020, 3, 1),
    ingresos_brutos="30-71234567-1",
)
items = [
    Item("Cambio de aceite", "18000.00", codigo="S01", alicuota=Alicuota.IVA_21),
    Item("Filtro", "2550.00", cantidad=2, bonificacion="10", alicuota=Alicuota.IVA_21),
]
factura = wsfe.create_invoice_a(
    punto_venta=1,
    doc_nro=30712345671,
    condicion_iva_receptor=CondicionIVAReceptor.IVA_RESPONSABLE_INSCRIPTO,
    neto=neto_por_alicuota(items),  # así los ítems y lo autorizado coinciden
)
pdf = render_invoice_pdf(factura, emisor, items, Receptor("Cliente S.R.L.", "San Martín 500"))
```

- La suma de los ítems tiene que coincidir con lo autorizado; si no, `ValueError`.
  `Item.subtotal` redondea a 2 decimales el bruto (precio × cantidad) y la bonificación
  **por separado**. Si el sistema calcula los subtotales a su manera, tiene que dar igual
  centavo por centavo.
  - C: autorizá con `importe_total=sum(i.subtotal for i in items)`.
  - A y B: cada ítem gravado lleva `alicuota=` y precio **sin IVA**; autorizá con
    `neto=neto_por_alicuota(items)`.
- `Item(descripcion, precio_unitario, cantidad=1, unidad="unidades", codigo="",
  bonificacion=0, alicuota=None)`. `bonificacion` es un porcentaje.
- `render_invoice_pdf(factura, emisor, items, receptor=None, *, condicion_venta="Contado",
  copias=("ORIGINAL",))`.
- `qr_url(factura)` devuelve solo el texto del QR, para un diseño propio.
- La condición frente al IVA del emisor sale de la letra: en C imprime "Responsable
  Monotributo". Un emisor **exento** también emite C: pasale
  `Emisor(..., condicion_iva="IVA Sujeto Exento")`.
- Para poder regenerar el PDF después, guardá los ítems y los datos del comprobante
  (o volvé a pedirlo con `get_voucher`, que es una consulta segura).

## Certificado y punto de venta

Para emitir, el certificado tiene que estar autorizado al servicio `wsfe`. En producción
hace falta además un punto de venta habilitado para web services.

Para validar el número que carga el usuario (todo son consultas, no emiten nada):

```python
from arca_client import CbteTipo, WSFEError

ptos = wsfe.points_of_sale()  # list[PuntoVenta] (FEParamGetPtosVenta)
if ptos:  # producción
    pto = next((p for p in ptos if p.numero == numero), None)
    if pto is None:
        ...  # no es de web services (el de la web) o no existe; o recién creado: esperar
    elif not pto.emite_cae:
        ...  # CAEA (not pto.es_cae), pto.bloqueado o pto.dado_de_baja (pto.fecha_baja)
else:  # homologación: ARCA no informa la lista (602) y cualquier número funciona
    wsfe.last_voucher_number(numero, CbteTipo.FACTURA_C)  # prueba la conexión
```

- `PuntoVenta`: `numero`, `emision_tipo` (texto de ARCA, ej. `"CAE - Monotributo"`,
  `"CAEA - Monotributo CONTINGENCIA"`), `bloqueado`, `fecha_baja` (`None` si vigente),
  `dado_de_baja`, y las propiedades `es_cae` y `emite_cae` (de CAE, sin bloquear ni baja).
  Es la única condición que vale para `create_*`. No compares `emision_tipo` a mano.
- `points_of_sale()` lista también los dados de baja, bloqueados y CAEA. Devuelve `[]`
  con el 602 "Sin Resultados" (homologación, verificado); otro error, `WSFEError`. En
  producción, lista vacía significa que la CUIT no tiene ninguno de web services.
- No hagas `if p.fecha_baja` sobre la respuesta cruda de ARCA: manda el texto `"NULL"`.
  La librería ya lo traduce.

- En homologación cualquier número funciona. En producción, un punto de venta que no es de
  web services da **11002** (`WSFEError`, no consume número). El caso típico es usar el
  punto de venta con el que se factura desde la web (Comprobantes en línea). Con ese o con
  uno inexistente, el 11002 sale ya de `last_voucher_number` (verificado), así que la
  prueba lo detecta antes de emitir.
- `last_voucher_number` solo no alcanza: con un punto de venta de contingencia CAEA
  devuelve 0, pero al emitir ARCA rechaza con **10005** ("debe ... ser del tipo RECE").
  `points_of_sale()` sí lo detecta (`emite_cae` es `False`).
- No verificado: si uno recién creado aparece antes en `points_of_sale()` o en
  `last_voucher_number`. Si no aparece, mostrá que puede tardar, no que está mal.
- Se crea en ARCA, en *Administración de puntos de venta y domicilios*, con el sistema
  "RECE para aplicativo y web services" (RI) o "Factura Electrónica - Monotributo - Web
  Services" (monotributo). Uno existente no cambia de sistema: hay que crear otro, y su
  numeración arranca en 1.
- Uno recién creado puede tardar en quedar habilitado (ARCA no da plazo). Si el 11002
  sigue, que el usuario revise el sistema elegido, la CUIT en la que lo creó (la del
  certificado) y el número configurado.
- No hagas que la aplicación pruebe emitiendo: un comprobante autorizado en producción es
  una factura real.
