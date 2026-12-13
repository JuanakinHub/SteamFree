# Steam Free

Aplicación de escritorio para Windows que busca juegos gratuitos de Steam, comprueba las ofertas en la tienda y permite añadir juegos a la biblioteca. Incluye búsquedas periódicas, historial y avisos opcionales por Telegram.

[Leer la memoria de la práctica de Robótica (PDF)](Memoria_Steam_Free.pdf)

## Instalación en Windows

1. Instala Python 3.11 o posterior con el lanzador «py».
2. Abre la carpeta [codigo](codigo) y ejecuta **instalar.bat**. El instalador crea un entorno virtual, instala las dependencias y descarga Chromium para Playwright. Necesita conexión a Internet.
3. Ejecuta **ejecutar.bat** para abrir la aplicación. En los siguientes inicios basta con repetir este paso.

## Primer uso

1. Abre **Cuenta y filtros**, introduce tu SteamID64 de 17 cifras y revisa los filtros. Los juegos gratuitos permanentes (*free to play*) están desactivados por defecto.
2. Pulsa **Iniciar sesión** y completa el acceso en Steam. Usa **Comprobar sesión** para verificar la cuenta.
3. Pulsa **Buscar ahora** para ejecutar una búsqueda con los filtros elegidos. Revisa el historial antes de activar las búsquedas periódicas.

La aplicación guarda sus datos locales en `%LOCALAPPDATA%\SteamFreePractica`. Mantén esa carpeta fuera del repositorio.

### Telegram opcional

Activa Telegram e introduce el token de tu bot en la aplicación. Envía al bot el comando de vinculación que aparece en pantalla, pulsa **Detectar chat** y después **Enviar prueba**. La aplicación olvida el token al cerrarse. No lo incluyas en archivos compartidos ni en capturas.

## Pruebas

Tras la instalación, abre PowerShell en la raíz del repositorio y ejecuta

```powershell
cd codigo
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Las pruebas de integración utilizan una tienda simulada en Chromium.
