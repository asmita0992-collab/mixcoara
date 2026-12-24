# Mixcoara (v3.0.0)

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
   - Navegación multinivel con barra de migas de pan (*breadcrumbs*) interactiva y contenido oculto por defecto por privacidad.
   - Subida de un archivo suelto, **varios archivos a la vez** (en Windows) o carpetas completas (tanto a la raíz como a subdirectorios).
   - Validación opcional post-subida (descarga y verificación de etiqueta GCM).
   - Modo de selección múltiple con descarga y borrado de elementos seleccionados.
   - Restauración y descarga de la bóveda completa.
   - Progreso y telemetría en vivo: velocidad de transferencia, porcentaje, tiempo transcurrido, ETA y cancelación cooperativa.
   - En Android: servicio en primer plano (`MixcoaraForegroundService`) con notificación persistente y Pantalla en Pantalla (PiP).
   - En Windows: credenciales cifradas con Windows DPAPI (`CryptProtectData`) y prevención opcional de suspensión durante transferencias (`SetThreadExecutionState`).

3. **Pestaña Local (Bóvedas locales independientes y `.mixcoara`)**:
   - Creación, apertura y recuperación de bóvedas locales independientes (`MIXCOARA-DIRECTORY-1`) con contraseña propia, sin conexión ni WebDAV.
   - Importación cifrada de un archivo, **varios archivos a la vez** (en Windows) o carpetas completas sin eliminar los originales, y exportación de copias descifradas.
   - Compatibilidad con cifrado/descifrado de archivos sueltos `.mixcoara` (`MIXCOARA-LOCAL-1`).

4. **Pestaña Configuración y Seguridad**:
   - Cambio de frase segura sin recifrar archivos (reenvuelve la misma llave maestra).
   - Regeneración de clave de recuperación Base32 y actualización verificada del encabezado.
   - Reporte exportable `.txt` de la bóveda (árbol de carpetas y tabla UUID → ruta lógica).
   - En Android: desbloqueo biométrico nativo con `BiometricPrompt` y Android KeyStore.
   - Selector de los **8 temas visuales oficiales** de Mixcoara (*Mixcoara*, *Mixco noche*, *Mixco día*, *Mixco oscuridad*, *Mixco esmeralda*, *Mixco ámbar*, *Mixco violeta* y *Mixco grafito*).
   - Limpieza manual de temporales.

5. **Pestaña Bitácora y Acerca de**:
   - Visor técnico en tiempo real de `mixcoara.log` con copia al portapapeles, exportación a `.txt` y limpieza rotativa.
   - Información de la aplicación e historial de versiones dinámico (`registro_cambios.txt`).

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

### Generar el ejecutable portable `Mixcoara.exe`
```powershell
powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1
```
El ejecutable queda en `desktop-app\dist\Mixcoara\Mixcoara.exe`.

![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/asmita0992-collab/mixcoara?utm_source=oss&utm_medium=github&utm_campaign=asmita0992-collab%2Fmixcoara&labelColor=171717&color=FF570A&link=https%3A%2F%2Fcoderabbit.ai&label=CodeRabbit+Reviews)
