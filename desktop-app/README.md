# Mixcoara Desktop (Windows · CustomTkinter)

Interfaz ligera de escritorio para Windows que reutiliza directamente el motor criptográfico Python de `android-app/app/src/main/python/` (100% compatible con tus bóvedas de Android).

## Qué incluye
- **Inicio**: acceso directo a *Trabajar en local · sin conexión* o *Conectar a la nube · WebDAV*.
- **Las 5 pestañas completas**:
  1. **Bóveda (WebDAV)**: conexión cifrada con Windows DPAPI, crear/desbloquear bóveda, clave de recuperación, explorador oculto por defecto con mostrar/ocultar, navegación por breadcrumbs, selección múltiple, subir archivo/carpeta (con validación GCM opcional), descargar selección, descargar todo y borrar selección.
  2. **Local (`MIXCOARA-DIRECTORY-1`)**: crear, abrir y recuperar bóvedas locales independientes, lista de recientes, añadir archivo/carpeta sin borrar originales, exportar copias descifradas y modo de compatibilidad `.mixcoara`.
  3. **Configuración**: edición de conexión WebDAV, exportar reporte `.txt` de la bóveda, evitar suspensión de Windows durante transferencias (`SetThreadExecutionState`), cambiar frase segura, regenerar clave de recuperación, limpiar temporales y selector de los **8 temas oficiales** de Mixcoara.
  4. **Bitácora**: visor técnico en vivo, refrescar, copiar, exportar `.txt` y limpiar.
  5. **Acerca de**: logotipo oficial, información desplegable y registro de cambios dinámico.

## Ejecutar desde código fuente
```powershell
desktop-app\.venv\Scripts\python.exe desktop-app\run.py
```

## Generar `Mixcoara.exe`
```powershell
powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1
```
El ejecutable queda en `desktop-app\dist\Mixcoara\Mixcoara.exe`.
