# F420 Studio · Programador para Icom IC-F420-11

Aplicación de escritorio en Python (tkinter/ttk) para programar la radio
**Icom IC-F420-11** en Linux, pensada como sustituto moderno de `ICCF300.EXE`
(MS-DOS). Lee, edita, guarda e intercambia la programación en formato `.ICF`
y puede leerla/escribirla por el puerto serie.
<img width="1269" height="764" alt="imagen" src="https://github.com/user-attachments/assets/b17bdf73-61b5-473a-af77-beb38f0bab92" />
este es el viejo programa en msdos 
<img width="649" height="438" alt="imagen" src="https://github.com/user-attachments/assets/239ebc5f-4ddb-4520-8d38-6830c6cfafd3" />


## Requisitos

- Python 3.10 o superior
- `tkinter` (paquete `python3-tk` en Debian/Ubuntu)
- `pyserial` (solo para hablar con la radio): `pip install pyserial`

## Cómo ejecutar

```bash
cd /home/osvaldo/f420_studio
./f420_studio            # lanzador
# o bien
python3 f420_app.py
```

Diagnóstico por consola de un `.ICF` (tabla decodificada):

```bash
python3 f420_core.py "/ruta/IC-F420.ICF"
python3 f420_core.py "/ruta/IC-F420.ICF" --csv    # además exporta CSV
```

Pruebas del motor:

```bash
python3 test_f420_core.py
```

## Archivos

| Archivo | Descripción |
|---|---|
| `f420_core.py` | Motor: parser/generador `.ICF`, canales, banda, CSV y serie. |
| `f420_app.py` | Interfaz gráfica en español. |
| `f420_studio` | Lanzador ejecutable. |
| `test_f420_core.py` | 19 pruebas automáticas. |

## Mapa de memoria del IC-F420 (0x800 = 2048 bytes)

| Dirección | Contenido |
|---|---|
| `0x000`-`0x00F` | Cabecera; `20 55 02 00` + datos varios |
| `0x0B0`-`0x0CF` | Comentario de clonación (2 × 16 caracteres) |
| `0x1F0`-`0x42F` | **32 canales** (18 bytes cada uno, paso `0x12`) |
| `0x430`-`0x4EF` | Tabla auxiliar de 32 × 6 bytes |
| `0x4F0`-`0x53F` | Tabla auxiliar (tonos/ajustes, sin verificar) |
| `0x540`-`0x73F` | 64 etiquetas de 8 bytes (canales, listas y llamadas) |
| `0x7E8`-`0x7EE` | Número de serie / identificador |
| `0x7F8`-`0x7FF` | Texto `ICOM Inc` |

### Registro de canal (18 bytes)

| Bytes | Campo | Estado |
|---|---|---|
| `[0:3]` | Frecuencia **RX** BCD 6 dígitos (kHz). `FF` = vacío | Verificado |
| `[3:6]` | Frecuencia **TX** BCD 6 dígitos (kHz) | Verificado |
| `[9]` nibble bajo | **Potencia**: `1`=Baja 1, `2`=Baja 2, `3`=Alta | Verificado |
| `[12]` nibble alto | **Ancho**: `0`=25 kHz (ancho), `8`=12.5 kHz (estrecho) | Verificado |
| `[6:9]`, `[10:11]`, `[13:18]` | Tonos CTCSS/DCS, scan/skip, otros | **Sin verificar** |

> Los bytes no verificados **se conservan intactos** al editar y guardar. La
> aplicación no los modifica para no corromper la configuración de la radio.
> Los tonos y el scan aparecen por tanto deshabilitados en la interfaz, con
> un editor de los 12 bytes de ajustes en modo lectura.

### Nombres

8 bytes por canal en `0x540`: 7 caracteres ASCII + `0x00` (se admiten 8
caracteres sin terminador, como en algunos respaldos reales). La interfaz
limita la edición a 7 caracteres.

## Bandas del IC-F420-11

Según el manual de servicio (IC-F410/F420) y la ayuda de CS-F300 Rev.2.1:

| Variante | Rango |
|---|---|
| L | 400–430 MHz |
| **ML** | **450–470 MHz** |
| MH | 470–490 MHz |
| H | 490–512 MHz |

Espaciado de canal: 25/12.5 kHz (pasos de sintonía de 5 y 6.25 kHz).

La banda **no** está guardada en el `.ICF`: los respaldos VHF (IC-F310) y UHF
(IC-F420) tienen la misma cabecera y estructura. Es una selección del programa;
F420 Studio la elige en la barra superior (por defecto ML, la que usan los
respaldos reales de esta radio) y valida **RX y TX** contra ella. El rango
exacto de la variante `-11` no se puede leer del archivo; si tu equipo es de
otra variante, selecciona la banda correcta en la lista.

La validación bloquea:

- frecuencias fuera de la banda seleccionada (mensaje con el rango exacto),
- frecuencias que no caen en la rejilla de 5 / 6.25 kHz (12.5 y 25 son
  múltiplos de 6.25),
- frecuencias no representables: el formato de canal guarda múltiplos de
  1 kHz.

## Formato `.ICF`

Archivo de texto, finales de línea CRLF:

```
20550200                  <- código de modelo de 4 bytes
#comentario               <- comentario libre
0000102055020000...       <- AAAA LL + LL bytes en hexadecimal
...
```

- 128 líneas de 16 bytes = 2048 bytes.
- **No hay checksum por línea** (confirmado en los respaldos reales y en la
  documentación de CHIRP). La integridad se valida de forma estructural:
  hexadecimal válido, longitud declarada, direcciones dentro del mapa,
  solapamientos y cola `ICOM Inc`.
- El checksum sí existe en las tramas serie `E4` (ver abajo).

## Protocolo serie

- `9600 bps, 8N1`, sin control de flujo (`rtscts=False`, `dsrdtr=False`).
- Secuencia de inicio: pulsos DTR/RTS + 22 bytes `0xFE` + trama de
  identificación `EE EF E0 20 55 00 00 FD`, byte a byte (~1.3 ms).
- Cable de 1 hilo: el eco local de todo lo transmitido se descarta antes de
  interpretar la respuesta.
- Comandos: `E0` ID, `E1` respuesta, `E2` lectura (clone out), `E3` escritura
  (clone in), `E4` bloques de datos, `E5` fin, `E6` acuse.
- Checksum de bloque `E4`: complemento a dos de la suma de
  `dirección(2) + longitud(1) + datos`.

La **lectura** reutiliza la lógica física ya probada en
`icom_f420_probe.py`. La **escritura** sigue la misma estructura del
protocolo, pero **no se ha podido probar contra una radio física** en este
entorno: pruébala primero con una copia de seguridad leída del equipo.

## CSV

Columnas: `channel, bank, name, rx_mhz, tx_mhz, power, wide, settings_hex`.

Al importar se validan banda, paso y resolución de cada frecuencia; una fila
inválida cancela la importación con un mensaje que indica la fila y el motivo.

## Seguridad

- Antes de escribir en la radio aparece un diálogo de confirmación con
  puerto, equipo, canales programados y rango permitido.
- El botón de escritura permanece deshabilitado hasta abrir un `.ICF` o leer
  de la radio (nunca se escribe una plantilla vacía).
- La lectura es no destructiva; guarda siempre un `.ICF` de respaldo antes de
  escribir.

## Programa original (ingeniería inversa)

F420 Studio sustituye a **CS-F300 / `ICCF300.EXE`** de Icom (MS-DOS, 1997-1998),
ejecutado en DOSBox. Estas capturas del programa original están en
`docs/cs-f300_pantalla_inicio.png` y `docs/cs-f300_canales.png`:

![Pantalla de inicio de CS-F300](docs/cs-f300_pantalla_inicio.png)

![Tabla de canales de CS-F300](docs/cs-f300_canales.png)
