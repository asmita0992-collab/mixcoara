# Mixcoara (v3.2.5)

Aplicación privada de bóveda cifrada personal disponible para **Android** (Jetpack Compose + Chaquopy) y **Windows** (escritorio ligero con CustomTkinter). Ambas plataformas comparten exactamente el mismo núcleo criptográfico en Python (`android-app/app/src/main/python/`), garantizando compatibilidad total entre tus bóvedas en la nube y locales.

No está planteada para tiendas ni repositorios públicos. En Android, el acceso directo a `/storage/emulated/0/Download/Mixcoara` es deliberado para que certificados, temporales y resultados sobrevivan a la limpieza de caché.

## Compatibilidad compartida

- `masterkey.vaultdav`
- AES-256-GCM para contenido
- AES-256-SIV para nombres de archivos y carpetas
- scrypt y HKDF
- Clave de recuperación Base32
- Bóvedas locales independientes (`MIXCOARA-DIRECTORY-1`) con metadatos cifrados (`.mixcoara/metadata.enc`)
- Formato local portátil `MIXCOARA-LOCAL-1` (`.mixcoara`)
- Estructura WebDAV existente (incluyendo subida y descarga de archivos en partes `.part`)

## Funcionalidades principales

1. **Inicio**:
   - Acceso directo a *Trabajar en local · sin conexión* o *Conectar a la nube · WebDAV* sin requerir inicio de sesión obligatorio en la nube.

2. **Pestaña Bóveda (Explorador en la nube WebDAV)**:
   - Navegación multinivel con barra de migas de pan (*breadcrumbs*) interactiva, barra de búsqueda y contenido oculto por defecto por privacidad.
   - Administrador de archivos integrado: crear carpetas nuevas, renombrar, mover elementos entre carpetas sin volver a subir su contenido y borrar selección.
   - Subida de un archivo suelto, **varios archivos a la vez** (en Windows) o carpetas completas (tanto a la raíz como a subdirectorios), con pre-revisión y omisión de elementos ya existentes (sin detener la operación) y opción para destruir/eliminar los originales tras completarse sin errores (con confirmación específica si existen omitidos).
   - Carpeta de entrada automática `Descargas/Mixcoara/Entrada nube`: al desbloquear una bóveda, Mixcoara cifra y sube archivos y carpetas colocados directamente allí tras **5 minutos continuos sin cambios**. Las carpetas conservan su estructura interna; cada original se elimina solo al confirmar el éxito.
   - Preservación automática de la fecha más antigua en archivos de audio y vídeo (`mixcoara_fechas.py` + `meta.gcm`) y metadatos visibles unificados (tamaño en KB/MB/GB y fecha/hora).
   - Validación opcional post-subida (descarga y verificación de etiqueta GCM).
   - Modo de selección múltiple con descarga, movimiento, renombrado y borrado de elementos seleccionados.
   - Restauración y descarga de la bóveda completa.
   - Progreso y telemetría en vivo: velocidad de transferencia, porcentaje, tiempo transcurrido, ETA y cancelación cooperativa.
   - En Android: servicio en primer plano (`MixcoaraForegroundService`) con notificación persistente y Pantalla en Pantalla (PiP).
   - En Windows: credenciales cifradas con Windows DPAPI (`CryptProtectData`) y prevención opcional de suspensión durante transferencias (`SetThreadExecutionState`).

3. **Pestaña Local (Bóvedas locales independientes y `.mixcoara`)**:
   - Creación, apertura y recuperación de bóvedas locales independientes (`MIXCOARA-DIRECTORY-1`) con contraseña propia, sin conexión ni WebDAV.
   - Administrador de archivos integrado: crear carpetas, renombrar, mover entre carpetas, borrar elementos y barra de búsqueda global dentro de la bóveda.
   - Importación cifrada de un archivo, **varios archivos a la vez** (en Windows) o carpetas completas con pre-revisión y omisión de elementos ya existentes sin detener la operación, opción para eliminar los originales al finalizar correctamente (con confirmación si hay duplicados omitidos), preservación de fechas de audio/vídeo y exportación de copias descifradas.
   - Carpeta de entrada automática `Descargas/Mixcoara/Entrada local`: al abrir una bóveda local, Mixcoara cifra archivos y carpetas colocados directamente allí tras **5 minutos continuos sin cambios**. Las carpetas conservan su estructura interna; cada original se elimina solo al confirmar la importación.
   - **Envío de bóveda local a la nube sin volver a cifrar** (Windows y Android), eligiendo entre subir la bóveda tal cual a WebDAV (respaldo directo incremental omitiendo `.gcm` ya subidos) o integrarla dentro de la bóveda WebDAV abierta (`local.gcm` + `local.key.gcm`) para explorarla y descargarla desde la pestaña Bóveda.
   - Compatibilidad con cifrado/descifrado de archivos sueltos `.mixcoara` (`MIXCOARA-LOCAL-1`).

4. **Pestaña Configuración y Seguridad**:
   - Cambio de directorio de una bóveda cifrada sin volver a cifrar los archivos (Windows y Android, tanto en bóvedas locales como en la nube WebDAV), actualizando automáticamente la conexión guardada y la lista de bóvedas recientes.
   - Cambio de frase segura sin recifrar archivos (reenvuelve la misma llave maestra).
   - Regeneración de clave de recuperación Base32 y actualización verificada del encabezado.
   - Reporte exportable `.txt` tanto de la bóveda en la nube como de la bóveda local (árbol de carpetas y tabla UUID/ID → ruta lógica) y reportes automáticos por operación en `Descargas/Mixcoara/reportes/operaciones/`.
   - En Android: desbloqueo biométrico nativo con `BiometricPrompt` y Android KeyStore.
   - En Windows: desbloqueo rápido opcional con **Windows Hello** (ofrecido al desbloquear y configurable sin volver a pedir la contraseña maestra) o **PIN de la app** (6-12 dígitos, 5 fallos lo borran), protegido con AES-GCM + DPAPI, manteniendo siempre la contraseña maestra como raíz.
   - Selector de los **8 temas visuales oficiales** de Mixcoara (*Mixcoara*, *Mixco noche*, *Mixco día*, *Mixco oscuridad*, *Mixco esmeralda*, *Mixco ámbar*, *Mixco violeta* y *Mixco grafito*).
   - Limpieza manual de temporales.

5. **Pestaña Bitácora y Acerca de**:
   - Visor técnico en tiempo real de `mixcoara.log` (registro completo de bóvedas locales, WebDAV, Windows Hello y errores con traceback) con copia al portapapeles, exportación a `.txt` y limpieza rotativa.
   - Información de la aplicación e historial de versiones dinámico (`registro_cambios.txt`).

Los monitores de entrada permanecen activos mientras la bóveda siga desbloqueada. En Windows, cerrar la ventana la minimiza a la barra de tareas; en Android, el servicio en primer plano muestra una notificación persistente. Bloquear la bóveda detiene su monitor. Solo se procesan archivos y carpetas colocados directamente en la carpeta de entrada; se vigilan también los cambios internos y se conserva la estructura de cada carpeta. Los duplicados, errores y elementos que cambien durante la operación se conservan. Los archivos permanecen en claro durante los cinco minutos de espera, así que no configures estas carpetas para sincronización con otro servicio. Tras reiniciar o forzar el cierre de la aplicación, hay que volver a desbloquear la bóveda para reanudar la vigilancia.

---

## Android: abrir en Android Studio

1. Abre la carpeta `android-app` en Android Studio.
2. Usa JDK 17 y deja que Android Studio instale Android SDK 35.
3. Sincroniza Gradle (se recomienda Gradle 8.9 - 8.11; Gradle 9+ no es compatible con versiones anteriores de AGP y Chaquopy debido a cambios en `VersionNumber`). La primera sincronización descargará Chaquopy, `pycryptodomex`, `requests` y `certifi`.
4. Ejecuta en un dispositivo Android 8 o posterior.
5. Autoriza «Acceso a todos los archivos» cuando la aplicación lo solicite.

---

## Windows: ejecutar y empaquetar

Las dependencias de Python para escritorio se encuentran en `requisitos.txt` en la raíz del proyecto.

### Instalar dependencias y ejecutar desde código fuente
```powershell
pip install -r requisitos.txt
python desktop-app\run.py
```

### Generar el instalador `Mixcoara-Setup-X.Y.Z.exe`
```powershell
powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1
```
- Instalador (requiere Inno Setup 6 / `ISCC.exe`): `desktop-app\dist\installer\Mixcoara-Setup-3.2.5.exe` (al generarse el instalador se limpian automáticamente `desktop-app\build\Mixcoara` y `desktop-app\dist\Mixcoara`; usa `-SkipInstaller` o `-KeepUnpacked` si deseas conservar el ejecutable desempaquetado, y `-CertPath` / `-CertPass` para firma opcional con `signtool`).

---

## Cambios recientes (v3.2.5 · 30-12-2026)

- Entrada automática para bóvedas locales y WebDAV: importa archivos y carpetas colocados directamente en la carpeta vigilada después de **cinco minutos continuos sin cambios**. Conserva la estructura interna, comprueba que no haya cambios durante la importación y elimina el original solo al confirmar el éxito.
- La vigilancia recorre los cambios dentro de las carpetas; si hay errores, duplicados, elementos omitidos o cambios concurrentes, conserva el elemento original.

### Cambios anteriores (v3.2.0 · 25-12-2026)

- Mapeo ligero iterativo (`os.scandir`, sin recursión profunda) y procesamiento progresivo en **lotes de 50 archivos** al seleccionar carpetas con muchos archivos o subcarpetas (Windows y Android, bóvedas locales y WebDAV), evitando saturación de memoria o bloqueos («No responde»).
- Bóvedas locales: lectura diferida de metadatos por lote, detección de duplicados en tiempo `O(1)` y guardado incremental atómico de `index.gcm` al completar cada lote de 50 archivos (además de exportación, borrado y traslado entre unidades por lotes).
- WebDAV: caché `PROPFIND` por carpeta remota (evitando miles de peticiones `HEAD`), encolado acotado a lotes de 50 archivos, límite de bloques multipart simultáneos en RAM y cancelación inmediata.
- Revisión previa asíncrona y cancelable con progreso en vivo al seleccionar carpetas grandes (Windows y Android).
- Windows: renderizado progresivo no bloqueante en lotes de 50 elementos en los exploradores, selectores múltiples y selector de carpetas (con filtro rápido).
- Android: acceso directo a carpetas del almacenamiento interno al subir a WebDAV sin copiarlas previamente a `.temporales`, y respaldo SAF iterativo en lotes de 50 archivos.
- Windows: corregida condición de carrera en la ventana «Mapeando selección…» (re-entrancia en la cola de UI durante `CTkToplevel.__init__` y cierre/liberación de foco garantizado) que podía dejarla abierta tras finalizar la operación.

### Cambios anteriores (v3.1.1 · 24-12-2026)

- Pre-revisión y omisión de elementos ya existentes sin detener la operación en Windows y Android (bóvedas locales y WebDAV), fusionando carpetas existentes.
- Confirmación explícita para destruir o conservar originales de los elementos omitidos cuando la opción de destruir originales está activada (con diálogo redimensionable en Windows que garantiza la visibilidad de los botones de acción y sin bloqueos de foco/modal en CustomTkinter).
- Envío de bóveda local a la nube sin volver a cifrar los archivos (Windows y Android), con opción de subirla tal cual a WebDAV (respaldo directo incremental) o integrarla en la bóveda WebDAV abierta (`local.gcm` + `local.key.gcm`).
- Soporte completo en listado, descarga, restauración y reportes WebDAV para archivos `local.gcm`, además de mostrar el resumen de elementos omitidos.
- Salidas por defecto en la carpeta real de Descargas del usuario (incluyendo redirecciones a OneDrive): `Descargas\Mixcoara\{Descifrados, reportes, .temporales}`.
- Cambio de directorio de bóvedas cifradas sin volver a cifrar los archivos (Windows y Android, local y WebDAV) desde Configuración, con soporte de rutas anidadas en WebDAV (`MOVE` / respaldo `COPY`+`DELETE`) y traslado instantáneo o verificado entre unidades en bóvedas locales.
- Windows: ventana modal de progreso en vivo al mover una bóveda local (sin recifrar) y telemetría ampliada en operaciones locales (etapa, archivo actual, porcentaje, bytes, velocidad, ETA, tiempo transcurrido y cancelación segura).

![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/asmita0992-collab/mixcoara?utm_source=oss&utm_medium=github&utm_campaign=asmita0992-collab%2Fmixcoara&labelColor=171717&color=FF570A&link=https%3A%2F%2Fcoderabbit.ai&label=CodeRabbit+Reviews)
