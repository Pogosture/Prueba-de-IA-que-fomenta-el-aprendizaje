# Tutor de estudio: prueba para Vercel

Página de prueba con la interfaz oficial de OpenAI ChatKit, un servidor propio en FastAPI y el modelo `gpt-6-luna` mediante Responses API. No requiere un `workflow_id`.

## Publicar en Vercel

1. Sube esta carpeta a un repositorio Git e impórtalo desde Vercel. La raíz del proyecto debe ser `tutor-chatkit` (donde están `main.py` y `requirements.txt`). Vercel detecta la app FastAPI.
2. En **Settings → Environment Variables**, agrega `OPENAI_API_KEY` con tu clave. Opcionalmente agrega `OPENAI_MODEL` con `gpt-6-luna`.
3. Desplegá el proyecto. La app y el servidor ChatKit se publican bajo el mismo dominio.

La clave nunca se envía al navegador. Hace falta una API key con acceso al modelo elegido.

## Probar localmente

En la raíz de esta carpeta, crea `.env` con:

```env
OPENAI_API_KEY=sk-tu-clave
OPENAI_MODEL=gpt-6-luna
```

Luego instala las dependencias de Python e inicia FastAPI:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Abre <http://localhost:8000>.

## Alcance de esta prueba

- Adjunta imágenes, PDF y archivos de texto compatibles: hasta 5 archivos y 4 MB cada uno. El límite es menor que el de tu ejemplo para ajustarse al tamaño máximo de solicitud de las funciones de Vercel.
- Los hilos y los bytes de adjuntos se guardan en memoria. Eso sirve para una demostración pequeña, pero Vercel puede iniciar varias instancias o reiniciarlas; para conservar chats y asegurar que los archivos estén disponibles entre solicitudes, hay que conectar almacenamiento persistente (por ejemplo, Vercel Blob y una base de datos).
- El servidor no incluye autenticación; úsalo para una prueba privada, no como servicio público.
