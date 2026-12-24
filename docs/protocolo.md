# Especificación del Protocolo ViperLink — v1

- **Versión del protocolo:** `1` (`PROTOCOL_VERSION = 1`)
- **Estado:** Borrador aprobado para implementación v1
- **Transporte v1:** WebSocket local sin cifrado (`ws://`)
- **Codificación v1:** JPEG binario (`codec_id = 1`)
- **Plataforma de escritorio principal v1:** macOS *(soporte para Windows planificado para una fase posterior, sin probar en v1)*

---

## 1. Propósito y versionado

Este documento define el contrato de comunicación entre el servidor de escritorio (**macOS**) y el cliente móvil (**Android**) de **ViperLink** a través de la red WiFi local, sin servidores externos.

- El número de versión (`PROTOCOL_VERSION = 1`) se declara explícitamente en el código QR, en el mensaje `hello`/`welcome` y en cada cabecera binaria de frame.
- Si el cliente y el servidor no comparten una versión compatible, el servidor rechaza la sesión con código de cierre WebSocket `4002` y envía un mensaje `error` antes de cerrar.
- **Extensibilidad futura (H.264 / WebRTC):** el framing binario reserva un campo de 1 byte (`codec_id`) y las capas de captura, codificación, transporte y visualización están desacopladas por interfaces. Migrar de JPEG a H.264 o WebRTC en v2 requerirá añadir un nuevo `codec_id` y una nueva implementación de codificador/decodificador sin reescribir la captura ni la interfaz de usuario.

---

## 2. Arquitectura desacoplada (4 capas)

```text
[Escritorio — macOS]
ScreenCapturer (MSS) ──► FrameEncoder (JPEG) ──► StreamTransport (WebSocket)
                                                        │  WiFi LAN (ws://)
                                                        ▼
[Cliente — Android]
StreamViewer (Compose) ◄── FrameDecoder (JPEG) ◄── StreamClient (OkHttp WS)
```

| Capa | Escritorio (`/desktop`) | Android (`/android`) | Responsabilidad |
| :--- | :--- | :--- | :--- |
| **1. Captura** | `ScreenCapturer` (`MssScreenCapturer`) | — | Obtener cuadros crudos de pantalla. En macOS detecta permiso de *Grabación de pantalla* y considera píxeles físicos en pantallas Retina. |
| **2. Codificación / Decodificación** | `FrameEncoder` (`JpegFrameEncoder`) | `FrameDecoder` (`JpegFrameDecoder`) | Normalizar resolución según el perfil de calidad y codificar/decodificar el payload del `codec_id` activo. |
| **3. Transporte** | `StreamTransport` (`WsServer`) | `StreamClient` (`OkHttpWebSocketClient`) | Handshake, autenticación por token, validación LAN, cliente único, mensajes JSON de control, ping/pong y descarte de cuadros viejos. |
| **4. Visualización** | Interfaz Tkinter + indicador flotante *EN VIVO* | Jetpack Compose (Material 3) + CameraX/ZXing Core | QR, métricas, selección de calidad, pantalla completa horizontal con zoom y mensajes claros de error/permisos. |

### Notas específicas de macOS (v1)
- **Permiso de Grabación de pantalla (*Screen Recording*):** si el sistema niega el acceso o devuelve frames inválidos/en negro con permiso revocado, el servidor informa un error claro indicando habilitarlo en *Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla*.
- **Pantallas Retina (HiDPI):** `mss` puede capturar a resolución física (`2×`). El codificador siempre normaliza la salida manteniendo la relación de aspecto dentro del límite máximo del perfil activo (`480p`, `720p` o `1080p`).

---

## 3. Emparejamiento por código QR

El servidor muestra un código QR con una URI compacta:

```text
viperlink://connect?v=1&ip=<LAN_IP>&port=<PORT>&token=<SESSION_TOKEN>
```

### Parámetros obligatorios

| Parámetro | Tipo / Formato | Descripción |
| :--- | :--- | :--- |
| `v` | Entero (`1`) | Versión del protocolo esperada por el servidor. |
| `ip` | Dirección IPv4 privada | IP local del Mac en la red WiFi (p. ej. `192.168.1.25`). |
| `port` | Entero (`1024–65535`) | Puerto TCP del servidor WebSocket (por defecto `8765`). |
| `token` | Base64 URL-safe | Token aleatorio de sesión de 192 bits generado con `secrets.token_urlsafe(24)`. |

- El servidor genera un **token nuevo en cada sesión** (cada vez que se inicia la transmisión).
- El cliente debe validar que el esquema sea `viperlink`, el host sea `connect`, estén presentes los 4 parámetros, `v == 1`, `port` esté en rango válido y la `ip` sea una dirección local permitida.

---

## 4. Modelo de seguridad y red local

> **Aviso de seguridad importante:** ViperLink v1 transmite por `ws://` **sin cifrado** dentro de la red WiFi local. No debe exponerse a Internet ni utilizarse en redes WiFi públicas o no confiables.

### Reglas de acceso
1. **Solo red local:** tanto el servidor como el cliente aceptan únicamente direcciones IP privadas RFC 1918 y loopback/emulador para pruebas locales:
   - `10.0.0.0/8`
   - `172.16.0.0/12`
   - `192.168.0.0/16`
   - `127.0.0.1` / `::1` (loopback para pruebas locales)
   - `10.0.2.2` (solo cliente Android en emulador apuntando al host)
2. **Autenticación por header (no por URL):** el cliente envía el token durante el upgrade HTTP WebSocket mediante la cabecera:
   ```http
   X-ViperLink-Token: <SESSION_TOKEN>
   ```
   El token **nunca** se coloca en el query string de la URL `ws://` para evitar fugas en logs. El servidor compara el token en tiempo constante (`hmac.compare_digest`).
3. **Política de cliente único:** solo se admite **1 cliente activo** a la vez. Cualquier intento adicional mientras existe una sesión abierta es rechazado.
4. **Configuración Android:** `network_security_config.xml` habilita texto plano únicamente para permitir `ws://` en LAN; la app además valida programáticamente con `LanValidator` que el destino sea una IP local permitida antes de abrir el socket.

### Códigos de error HTTP pre-upgrade (rechazo en handshake HTTP)

| Código HTTP | Motivo | Comportamiento del cliente |
| :--- | :--- | :--- |
| `401 Unauthorized` | Header `X-ViperLink-Token` ausente o inválido | Detener reconexión y mostrar error de token/QR vencido. |
| `403 Forbidden` | Dirección IP origen fuera de rangos LAN/loopback | Detener reconexión y mostrar error de red no local. |
| `409 Conflict` | Ya existe otro cliente conectado a esta sesión | Detener reconexión y mostrar que la sesión está ocupada. |

### Códigos de cierre WebSocket personalizados

| Código WS | Nombre | Significado | ¿Reintento automático? |
| :--- | :--- | :--- | :--- |
| `4001` | `INVALID_TOKEN` | Token inválido o revocado | No (fatal) |
| `4002` | `UNSUPPORTED_VERSION` | Versión de protocolo no soportada | No (fatal) |
| `4003` | `IP_NOT_ALLOWED` | Origen fuera de red local | No (fatal) |
| `4009` | `SESSION_BUSY` | Ya hay un cliente activo | No (fatal) |
| `4010` | `HANDSHAKE_TIMEOUT` | No se recibió `hello` en ≤ 3 s | Sí (con backoff) |

---

## 5. Ciclo de vida de la sesión y handshake

1. **Upgrade WebSocket:** el cliente abre `ws://<ip>:<port>/stream` enviando `X-ViperLink-Token`.
2. **Validación pre-upgrade:** el servidor verifica IP LAN, disponibilidad de cliente único y token. Si algo falla, responde `401`, `403` o `409`.
3. **Mensaje `hello` (Cliente → Servidor):** dentro de un timeout máximo de **3 segundos**, el cliente envía su versión, codecs soportados y calidad inicial.
4. **Respuesta `welcome` (Servidor → Cliente):** el servidor valida la versión (`1`), selecciona el codec (`"jpeg"`) y responde `welcome`. En caso de incompatibilidad, envía `error` y cierra con `4002`.
5. **Transmisión activa:**
   - El servidor envía frames de video como mensajes **WebSocket Binary**.
   - El cliente envía `ping` cada **2 segundos**; el servidor responde `pong` de inmediato.
   - El cliente puede enviar `set_quality` en cualquier momento.
6. **Cierre:** cualquiera de las partes puede cerrar limpiamente con código `1000`. Al desconectarse el cliente, el servidor libera la ranura de cliente único y el indicador *EN VIVO* vuelve a estado de espera.

---

## 6. Mensajes de control (WebSocket Text — JSON UTF-8)

Todos los mensajes de texto son objetos JSON con el campo obligatorio `"type"`.

### `hello` (Cliente → Servidor)
```json
{
  "type": "hello",
  "version": 1,
  "codecs": ["jpeg"],
  "quality": "medium",
  "device_name": "Pixel 8"
}
```

### `welcome` (Servidor → Cliente)
```json
{
  "type": "welcome",
  "version": 1,
  "codec": "jpeg",
  "codec_id": 1,
  "quality": "medium",
  "max_width": 1280,
  "max_height": 720,
  "target_fps": 20
}
```

### `set_quality` (Cliente → Servidor)
```json
{
  "type": "set_quality",
  "quality": "high"
}
```
Valores válidos de `"quality"`: `"low"`, `"medium"`, `"high"`.

### `ping` (Cliente → Servidor)
```json
{
  "type": "ping",
  "client_ts_ms": 1735018800123
}
```

### `pong` (Servidor → Cliente)
```json
{
  "type": "pong",
  "client_ts_ms": 1735018800123,
  "server_ts_ms": 48291345
}
```

### `error` (Servidor → Cliente)
```json
{
  "type": "error",
  "code": "UNSUPPORTED_VERSION",
  "message": "El cliente usa una versión del protocolo no compatible con este servidor."
}
```

---

## 7. Formato binario de frames de video (WebSocket Binary)

Para evitar el sobrecosto de ~33 % de Base64 en WiFi, los frames de video se envían como mensajes binarios con una **cabecera fija de 20 bytes en Big-Endian** (formato `struct`: `!2sBBIQHH`).

| Offset (bytes) | Tamaño | Tipo | Campo | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `0..1` | 2 B | ASCII | `magic` | Identificador fijo `0x56 0x4C` (`"VL"`). |
| `2` | 1 B | `uint8` | `version` | Versión del protocolo (`1`). |
| `3` | 1 B | `uint8` | `codec_id` | `1` = JPEG (v1); `2` = H.264 (reservado); `3` = VP8/WebRTC (reservado). |
| `4..7` | 4 B | `uint32` | `seq` | Número de secuencia monotónico incremental iniciado en `1`. |
| `8..15` | 8 B | `uint64` | `capture_ts_ms` | Timestamp monotónico de captura del servidor en milisegundos. |
| `16..17` | 2 B | `uint16` | `width` | Ancho en píxeles del frame ya escalado (`> 0`). |
| `18..19` | 2 B | `uint16` | `height` | Alto en píxeles del frame ya escalado (`> 0`). |
| `20..N` | N B | bytes | `payload` | Bytes crudos del frame codificado (JPEG en v1). |

### Reglas de validación del paquete binario
- Longitud total estrictamente `> 20` bytes (el `payload` no puede estar vacío).
- Tamaño máximo de `payload` por seguridad: **2 MiB** (`2_097_152` bytes).
- `magic` debe ser exactamente `b"VL"`.
- `version` debe ser `1`.
- `codec_id` debe ser soportado por el receptor (`1` en v1).
- `width > 0` y `height > 0`.

---

## 8. Perfiles de calidad y pantallas Retina

| Perfil | Resolución máxima (mantiene aspecto) | Calidad JPEG | FPS objetivo | Uso recomendado |
| :--- | :--- | :--- | :--- | :--- |
| `low` | `854 × 480` | `50` | `15` | WiFi saturado o máxima fluidez con bajo consumo |
| `medium` *(defecto)* | `1280 × 720` | `68` | `20` | Meta principal de v1 (20 FPS @ 720p) |
| `high` | `1920 × 1080` | `78` | `20` | Lectura de texto pequeño en WiFi estable (5 GHz) |

- Nunca se agranda una imagen más allá de su resolución original (*no upscaling*).
- En **pantallas Retina** (p. ej. captura física `2880 × 1800` en una pantalla lógica `1440 × 900`), el codificador redimensiona directamente desde el buffer capturado hasta encajar dentro de `(max_width, max_height)` conservando la proporción real de la pantalla.

---

## 9. Descarte de cuadros viejos (Backpressure / Anti-lag)

Para evitar que la latencia crezca cuando el WiFi o la decodificación se atrasan, ambos extremos aplican una política estricta de **ranura única (*latest-frame-only*)**:

- **Servidor (macOS):** mantiene como máximo **1 frame pendiente** de envío. Si se captura/codifica un frame nuevo mientras el anterior aún no se ha entregado al socket, el frame pendiente antiguo se descarta y se reemplaza por el más reciente.
- **Cliente (Android):** el callback de OkHttp guarda únicamente el paquete binario más reciente en una referencia atómica (`AtomicReference`). El hilo de decodificación consume y limpia esa ranura; si llegaron varios frames durante una decodificación previa, los intermedios se descartan automáticamente.

---

## 10. Métricas y reconexión automática

### Métricas en tiempo real (Android y macOS)
- **FPS real:** conteo de frames **renderizados** (en Android) o **enviados** (en macOS) dentro de una ventana deslizante de `1000 ms`.
- **Latencia aproximada (Android):**
  $$\text{latencia\_aprox\_ms} = \frac{\text{RTT\_ms}}{2} + \text{decode\_ms}$$
  Donde `RTT_ms` se mide con el par `ping`/`pong` usando el reloj monotónico local del cliente (`SystemClock.elapsedRealtime()`), evitando errores por relojes desincronizados entre el Mac y el celular.

### Reconexión automática (Android)
- Ante caídas de red transitorias, cierre inesperado o `4010` (`HANDSHAKE_TIMEOUT`), el cliente reintenta automáticamente con backoff exponencial: **`1s → 2s → 4s → 8s`** (tope de `8 s` por intento).
- Ante errores fatales (`401` / `4001`, `403` / `4003`, `409` / `4009`, `4002`), el cliente detiene los reintentos de inmediato y muestra un mensaje claro en pantalla explicando la acción requerida.
