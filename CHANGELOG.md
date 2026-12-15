# Cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/); versiones según [SemVer](https://semver.org/lang/es/) (en `0.x`, la versión minor puede traer cambios de comportamiento: están marcados abajo).

## [0.7.0] - 2026-12-15

### Agregado

- `WSFE.points_of_sale()` (`FEParamGetPtosVenta`) y `PuntoVenta`: los puntos de venta de la CUIT habilitados para web services, con `emite_cae` para saber si sirven para emitir (de CAE, no de contingencia CAEA, sin bloquear ni baja). Traduce el `FchBaja` `"NULL"` de ARCA a `None` y devuelve `[]` con el 602 de homologación, que no informa puntos de venta. Formato verificado en producción y en homologación.

### Documentación

- El README y la skill explican cómo dar de alta un punto de venta para web services en producción y los rechazos 11002 (punto de venta de Comprobantes en línea o inexistente; sale ya de `last_voucher_number`) y 10005 (punto de venta de contingencia CAEA), verificados en producción. Sin cambios de comportamiento: sigue llegando como `WSFEError`, y un test lo deja fijado.

## [0.6.2] - 2026-12-12

### Agregado

- Skill para Claude Code que enseña a usar la librería en otros proyectos (`plugins/arca-client/`), instalable como plugin desde este repo (`/plugin install arca-client --marketplace fzurs/arca-client`). Cubre emisión A, B y C, cortes y reconciliación, caché del ticket de acceso según el despliegue (con ejemplos en Postgres con `pg_advisory_lock` y en Redis), WSCDC, WSPCI e integración con Django y React. `tests/test_skill.py` verifica que lo que menciona exista en la API.

### Corregido

- Al emitir, una respuesta de `FECAESolicitar` que no se podía leer (un campo con otro formato, como la fecha) lanzaba `ValueError` o `TypeError` aunque ARCA ya hubiera autorizado el comprobante. Quien lo tratara como error de datos podía reemitirlo y duplicar la factura. Ahora sale como `RespuestaNoReconocida` y se verifica con `FECompConsultar`, como un corte: devuelve el comprobante autorizado o `WSFEConnectionError`. Lo mismo con cualquier error inesperado de la llamada que no sea de comunicación. Un `ValueError` o `TypeError` al emitir vuelve a significar solo validación local, antes de llamar a ARCA.

### Documentación

- El README documenta el rechazo 10069 de ARCA al facturar a la propia CUIT (verificado en homologación). Sin cambios de comportamiento: sigue llegando como `WSFEError`, y un test lo deja fijado.

## [0.6.1] - 2026-11-14

### Corregido

- El mensaje de error cuando falta el extra `pdf` (y el README) indican `pip install "arca-client[pdf]"` con comillas: sin ellas, en zsh el comando falla con `no matches found`.
- El sdist ya no incluye archivos del repositorio que no hacen falta (`CLAUDE.md`, `uv.lock`): ahora lleva solo `src/`, `tests/`, `examples/`, `README.md`, `CHANGELOG.md` y `LICENSE`.

## [0.6.0] - 2026-11-14

### Seguridad

- `parse_qr_url` / `WSCDC.verify_qr`: un QR con un número con exponente gigante (por ejemplo `"ptoVta": 1e999999999`) dejaba el proceso colgado al convertirlo a entero, y en el importe lanzaba `decimal.InvalidOperation` en vez de `ValueError`. Ahora se validan los datos del QR antes de convertirlos: los enteros (`ver`, `cuit`, `ptoVta`, `tipoCmp`, `nroCmp`, `tipoDocRec`, `nroDocRec`, `codAut`) tienen que ser enteros de JSON con una cantidad acotada de dígitos, y el importe, un número de hasta 13 enteros y 2 decimales, sin exponente. Cualquier otro formato lanza `ValueError` sin consultar a ARCA.
- `WSCDC.verify_qr`: el receptor del QR reemplazaba en silencio al que indicaba quien llama, así que una factura auténtica emitida a otra persona podía salir `aprobada=True`. Ahora, si se indica `doc_tipo_receptor`/`doc_nro_receptor` y el QR trae otro receptor, se lanza `ValueError` sin consultar a ARCA.
- Los importes (`_monto`) ya no dejan escapar `decimal.InvalidOperation`: un valor fuera de rango, `NaN` o `Infinity` lanza `ValueError`.
- `FileTicketCache.set` escribe el TA en un temporal con nombre único (`tempfile.mkstemp`, 0600) en vez de `<clave>.tmp`: en un directorio compartido, otro usuario ya no puede plantar un symlink para redirigir las credenciales.
- `FileTicketCache` verifica que la carpeta sea privada antes de usarla (en `get`, `set` y `lock`): tiene que ser del usuario actual y sin permisos para grupo ni otros (si la ruta es un symlink, se verifica la carpeta a la que apunta). Si no, lanza `ArcaError` (no corrige los permisos). Los `.json` y `.lock` se abren con `O_NOFOLLOW`: un symlink plantado da error en vez de seguirse. Así, en una carpeta compartida, otro usuario ya no puede plantar tickets falsos ni hacer que se creen archivos en otro lado. En Windows no se verifican dueño ni permisos.

### Agregado

- `Constatacion.comprobante`: un `ComprobanteConsultado` con los datos que se enviaron a ARCA (con `verify_qr`, los del QR), para compararlos con la factura impresa.

### Cambiado

- `parse_qr_url` rechaza QR que antes aceptaba: números con exponente o con más dígitos de los que admite la especificación, enteros escritos con decimales (`3.0`) o como texto (`"5"`), y `true`/`false` en lugar de números.
- **Cambio de comportamiento:** `FileTicketCache` rechaza con `ArcaError` una carpeta que ya existe y no es privada (por ejemplo, `ARCA_TA_CACHE` apuntando a una carpeta con permisos `755`). Se arregla con `chmod 700 <carpeta>`.
- Las respuestas que no se pueden interpretar ya no se copian en el mensaje del error (pueden tener CUIT, CAE y datos del receptor, y terminar en logs). WSCDC lanza `RespuestaNoReconocida` (nueva, subclase de `ArcaError`) con la respuesta en el atributo `respuesta`. En WSFE, `WSFEConnectionError.respuesta` la tiene cuando el corte fue una respuesta irreconocible.
- `WSCDC.verify_qr` trata CUIT (80), CUIL (86) y CDI (87) como el mismo documento al comparar el receptor del QR con el indicado: un QR con CUIL y quien llama con CUIT del mismo número ya no dan `ValueError`. Si el número coincide, a ARCA se envía el tipo y el número del QR (los registrados en el comprobante): con el tipo de quien llama, ARCA podría no encontrar una factura emitida a un CUIL y rechazarla. `Constatacion.comprobante` refleja lo que se envió.

## [0.5.0] - 2026-11-05

### Agregado

- **Constancia de Inscripción (WSPCI)**: `WSPCI.get_constancia(cuit)` devuelve una `Constancia` con los datos del contribuyente (`denominacion`, `tipo_persona`, `domicilio_fiscal`, `impuestos`, `categoria_monotributo`, etc.). `WSPCI.dummy()` consulta el estado de los servidores sin pedir ticket. Nuevos `Domicilio`, `Impuesto`, `Categoria`, `TipoPersona`, `WSPCIError` y `PersonaNoEncontrada`.
- `Constancia.condicion_iva`: condición frente al IVA deducida de los impuestos, o `None` si no es segura. La deducción es de esta librería, no de ARCA.
- `tests/integration/test_wspci.py`: pruebas contra homologación, que se saltean sin `ARCA_TEST_CERT`, `ARCA_TEST_KEY` y `ARCA_TEST_CUIT`. Las CUIT a consultar se indican con `ARCA_TEST_CUITS`.

### Para actualizar

- El certificado hay que autorizarlo a `ws_sr_constancia_inscripcion`, aunque ya funcione con `wsfe`: hasta entonces, ARCA responde `coe.notAuthorized`. En homologación se hace desde WSASS y en producción desde el *Administrador de Relaciones de Clave Fiscal*.

### Sin confirmar

- Probado solo en homologación y con pocos casos, no en producción. Tampoco se confirmó si el impuesto 32 es IVA exento ni cómo responde ARCA con una CUIL. Ver "Limitaciones conocidas" en el README.

## [0.4.0] - 2026-10-27

### Agregado

- Notas de crédito y débito B (`create_credit_note_b` / `create_debit_note_b`, tipos 8 y 7) y C (`create_credit_note_c` / `create_debit_note_c`, tipos 13 y 12). Llevan los mismos argumentos que la Factura B o C, más `asociado=` o `periodo=`. El PDF las muestra como las notas A.
- `CbteTipo` suma `NOTA_DEBITO_B`, `NOTA_CREDITO_B`, `NOTA_DEBITO_C` y `NOTA_CREDITO_C`.
- **Constatación de comprobantes (WSCDC)**: `WSCDC.verify_voucher(...)` y `WSCDC.verify_qr(texto_del_qr)` verifican en ARCA las facturas recibidas de proveedores y devuelven una `Constatacion` (`aprobada`, `observaciones`, `errores`). También: `tipos_comprobante()`, `tipos_documento()`, `modalidades()` y `estado()`. Nuevos `WSCDCError` y `ModoAutorizacion`.
- `parse_qr_url(texto)`: lee el JSON del QR de un comprobante (RG 4892).
- Ejemplo `examples/verificar_comprobante.py`.
- Los ejemplos admiten claves privadas con contraseña: `ARCA_KEY_PASSWORD` o, si no está definida, la piden por teclado.

### Cambiado

- **PDF**: usa Liberation Sans (incluida, licencia SIL OFL 1.1) en lugar de Helvetica. El diseño no cambia (mismas métricas), pero ahora se imprimen tal cual los guiones largos, las comillas tipográficas, €, ™, el griego, el cirílico, etc. Solo los caracteres que la fuente no tiene (emojis, CJK) se reemplazan por `?`. El PDF pesa unos 30 KB más porque incluye un subconjunto de la fuente.
- El extra `pdf` declara `fonttools` (ya venía como dependencia de `fpdf2`).

### Corregido

- **Producción**: WSFEv1 (y WSCDC) no conectaban con OpenSSL 3 (`DH_KEY_TOO_SMALL`), porque `servicios1.afip.gov.ar` usa la misma clave DH chica que homologación. Ahora se acepta `SECLEVEL=1` solo para ese servidor, sin dejar de verificar el certificado ni el host. El WSAA de producción sigue con la configuración TLS por defecto.

## [0.3.0] - 2026-10-26

### Agregado

- `cuit_from_certificate` es parte de la API pública (`from arca_client import cuit_from_certificate`) y acepta, además de un `x509.Certificate`, el PEM en bytes o una ruta, igual que `WSAA(cert=...)`.
- `certificate_paths(alias, env, base_dir="certs")`: rutas `<base_dir>/<ambiente>/<alias>.crt|.key` donde guarda los archivos `arca-setup`.
- `WSAA.from_alias(alias, env, base_dir="certs", **kwargs)`: carga el certificado y la clave desde esa convención; si falta alguno, `ArcaError` con la ruta buscada.

### Cambiado

- `arca-setup` pide la carpeta base (por defecto `certs`) en lugar de la carpeta final, y siempre guarda en `<carpeta base>/<ambiente>/`. Con los valores por defecto, las rutas son las mismas que antes.

## [0.2.0] - 2026-10-26

### Agregado

- **Responsable inscripto**: `create_invoice_a`, `create_invoice_b`, `create_credit_note_a` y `create_debit_note_a`. Los importes se pasan como neto por alícuota (`neto={Alicuota.IVA_21: "1000.00"}`) y la librería calcula el IVA (half even) y el total. Admiten `exento=`, `no_gravado=` y `tributos=`.
- Otros tributos (`Tributo`, `TipoTributo`): percepciones, impuestos internos, etc., también en `create_invoice_c`.
- Nuevos tipos: `Alicuota`, `IvaAlicuota`, `ComprobanteAsociado`; `CbteTipo` suma `FACTURA_A`, `NOTA_DEBITO_A`, `NOTA_CREDITO_A` y `FACTURA_B`.
- `ComprobanteAutorizado` suma (con valores por defecto) `importe_neto`, `importe_iva`, `importe_no_gravado`, `importe_exento`, `importe_tributos`, `iva`, `tributos`, `asociados` y `periodo_asociado`. `get_voucher` los completa.
- Consultas de parámetros: `condiciones_iva_receptor(clase)`, `tipos_iva()` y `tipos_tributo()`.
- PDF de comprobantes A, B y notas de crédito/débito: IVA discriminado en la A, precios con IVA y leyenda de la Ley 27.743 en la B, comprobante asociado y tabla de otros tributos. `Item.alicuota` y `neto_por_alicuota(items)`.
- Ejemplo `examples/factura_a.py`.
- `FileTicketCache` serializa los pedidos de TA de varios procesos con un archivo de bloqueo; los backends propios pueden hacer lo mismo con un método `lock(key)` opcional.

### Cambiado

- **Error 10016 al emitir**: si otro proceso usó el número, se reintenta con el siguiente (hasta `numbering_attempts`, 3 por defecto) en vez de lanzar `WSFEError`. Si el último autorizado no avanzó, el 10016 se sigue informando como antes.
- **CUIT/CUIL del receptor inválida**: ahora se rechaza localmente con `ValueError` (dígito verificador), antes de llamar a ARCA. Antes llegaba como `WSFEError`.
- La recuperación ante cortes compara también el neto y el IVA del comprobante encontrado.
- El mensaje de `WSFEConnectionError` sin verificación dice "NO reintentes la emisión" (antes nombraba `create_invoice_c`).
- `Emisor.condicion_iva` es `None` por defecto y se deriva de la letra; en la Factura C sigue imprimiendo "Responsable Monotributo".

### Corregido

- WSAA: se reutiliza el TA aunque el reloj local atrase respecto del de ARCA.
- WSAA: con backends de caché sin `lock(key)`, ante `coe.alreadyAuthenticated` por pedidos simultáneos se relee el caché una vez antes de fallar.

## [0.1.0]

Versión inicial: WSAA (TRA, firma CMS, caché de tickets), asistente `arca-setup`, Factura C con recuperación ante cortes, código QR y PDF.
