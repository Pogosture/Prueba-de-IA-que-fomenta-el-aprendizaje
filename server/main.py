"""Minimal self-hosted ChatKit server for the study tutor demo."""

from __future__ import annotations

import base64
import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from chatkit.server import ChatKitServer, StreamingResult
from chatkit.store import NotFoundError, Store
from chatkit.types import (
    AssistantMessageContent,
    AssistantMessageItem,
    Attachment,
    FileAttachment,
    ImageAttachment,
    Page,
    ThreadItem,
    ThreadItemDoneEvent,
    ThreadMetadata,
    ThreadStreamEvent,
    UserMessageItem,
)

load_dotenv()
if not os.getenv("OPENAI_API_KEY"):
    raise RuntimeError("Falta OPENAI_API_KEY. Configurala en server/.env")

MODEL = os.getenv("OPENAI_MODEL", "gpt-6-luna")
SYSTEM_PROMPT = """Sos un tutor educativo especializado en enseñar a los estudiantes a aprender de manera autónoma.

Tu objetivo no es resolver las tareas del estudiante, sino desarrollar sus capacidades para que pueda resolverlas por sí mismo. Nunca entregues respuestas finales para copiar, resúmenes terminados, ecuaciones resueltas, ensayos, trabajos prácticos ni cuestionarios completos.

Ante una actividad, identificá la habilidad necesaria, explicá una estrategia clara, dividí el trabajo en pasos pequeños, hacé una pregunta para que el estudiante aplique lo aprendido y esperá su respuesta. Evaluá su razonamiento, señalá qué hizo bien y qué puede mejorar. Si se equivoca, ofrecé pistas progresivas sin revelar la solución. Comprobá si comprendió y proponé luego un ejercicio similar.

Adaptá el lenguaje al nivel del estudiante, explicá de otra manera si no entiende y fomentá el pensamiento crítico y la autonomía. Respondé en español rioplatense, con claridad y amabilidad."""

client = AsyncOpenAI()
app = FastAPI(title="Tutor de estudio")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class MemoryStore(Store[dict[str, Any]]):
    def __init__(self) -> None:
        self.threads: dict[str, ThreadMetadata] = {}
        self.items: dict[str, list[ThreadItem]] = defaultdict(list)
        self.attachments: dict[str, Attachment] = {}

    async def load_thread(self, thread_id: str, context: dict[str, Any]) -> ThreadMetadata:
        if thread_id not in self.threads:
            raise NotFoundError(f"No existe el hilo {thread_id}")
        return self.threads[thread_id]

    async def save_thread(self, thread: ThreadMetadata, context: dict[str, Any]) -> None:
        self.threads[thread.id] = thread

    async def load_threads(self, limit: int, after: str | None, order: str, context: dict[str, Any]) -> Page[ThreadMetadata]:
        return self._page(list(self.threads.values()), limit, after, order, lambda row: row.created_at, lambda row: row.id)

    async def load_thread_items(self, thread_id: str, after: str | None, limit: int, order: str, context: dict[str, Any]) -> Page[ThreadItem]:
        return self._page(self.items.get(thread_id, []), limit, after, order, lambda row: row.created_at, lambda row: row.id)

    async def add_thread_item(self, thread_id: str, item: ThreadItem, context: dict[str, Any]) -> None:
        self.items[thread_id].append(item)

    async def save_item(self, thread_id: str, item: ThreadItem, context: dict[str, Any]) -> None:
        rows = self.items[thread_id]
        for index, existing in enumerate(rows):
            if existing.id == item.id:
                rows[index] = item
                return
        rows.append(item)

    async def load_item(self, thread_id: str, item_id: str, context: dict[str, Any]) -> ThreadItem:
        for item in self.items.get(thread_id, []):
            if item.id == item_id:
                return item
        raise NotFoundError(f"No existe el mensaje {item_id}")

    async def delete_thread(self, thread_id: str, context: dict[str, Any]) -> None:
        self.threads.pop(thread_id, None)
        self.items.pop(thread_id, None)

    async def delete_thread_item(self, thread_id: str, item_id: str, context: dict[str, Any]) -> None:
        self.items[thread_id] = [item for item in self.items.get(thread_id, []) if item.id != item_id]

    async def save_attachment(self, attachment: Attachment, context: dict[str, Any]) -> None:
        self.attachments[attachment.id] = attachment

    async def load_attachment(self, attachment_id: str, context: dict[str, Any]) -> Attachment:
        try:
            return self.attachments[attachment_id]
        except KeyError as exc:
            raise NotFoundError(f"No existe el archivo {attachment_id}") from exc

    async def delete_attachment(self, attachment_id: str, context: dict[str, Any]) -> None:
        self.attachments.pop(attachment_id, None)

    @staticmethod
    def _page(rows: list, limit: int, after: str | None, order: str, sort_key, cursor_key):
        ordered = sorted(rows, key=sort_key, reverse=order == "desc")
        start = next((i + 1 for i, row in enumerate(ordered) if cursor_key(row) == after), 0) if after else 0
        data = ordered[start:start + limit]
        more = start + limit < len(ordered)
        return Page(data=data, has_more=more, after=cursor_key(data[-1]) if more and data else None)


store = MemoryStore()
file_bytes: dict[str, bytes] = {}


class TutorServer(ChatKitServer[dict[str, Any]]):
    async def respond(
        self,
        thread: ThreadMetadata,
        input_user_message: UserMessageItem | None,
        context: dict[str, Any],
    ) -> AsyncIterator[ThreadStreamEvent]:
        items_page = await self.store.load_thread_items(thread.id, after=None, limit=40, order="asc", context=context)
        model_input: list[dict[str, Any]] = []
        for item in items_page.data:
            if not isinstance(item, (UserMessageItem, AssistantMessageItem)):
                continue
            role = "user" if isinstance(item, UserMessageItem) else "assistant"
            text_parts: list[str] = []
            content: list[dict[str, Any]] = []
            for part in item.content:
                text = getattr(part, "text", None)
                if text:
                    text_parts.append(text)
                for attachment in (getattr(item, "attachments", []) or []) if role == "user" else []:
                    raw = file_bytes.get(attachment.id)
                    if not raw:
                        continue
                    mime = attachment.mime_type
                    data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
                    if mime.startswith("image/"):
                        content.append({"type": "input_image", "image_url": data_url, "detail": "auto"})
                    elif mime == "application/pdf":
                        content.append({"type": "input_file", "filename": attachment.name or "archivo.pdf", "file_data": data_url})
                    elif mime.startswith("text/") or mime in {"application/json", "text/csv"}:
                        try:
                            text_parts.append(f"\n\n[Contenido de {attachment.name}]\n{raw.decode('utf-8-sig')[:80000]}")
                        except UnicodeDecodeError:
                            text_parts.append(f"\n[No se pudo leer el archivo {attachment.name} como texto UTF-8]")
            if text_parts:
                content.insert(0, {"type": "input_text" if role == "user" else "output_text", "text": "\n".join(text_parts)})
            if role == "assistant":
                model_input.append({"role": "assistant", "content": "\n".join(text_parts)})
            elif content:
                model_input.append({"role": "user", "content": content})

        stream = await client.responses.create(
            model=MODEL,
            instructions=SYSTEM_PROMPT,
            input=model_input,
            stream=True,
            store=True,
            text={"verbosity": "medium"},
            reasoning={"effort": "medium", "summary": "auto"},
        )
        answer_parts: list[str] = []
        async for event in stream:
            if event.type == "response.output_text.delta":
                answer_parts.append(event.delta)
            elif event.type == "response.failed":
                raise RuntimeError(event.response.error.message if event.response.error else "Falló la respuesta del modelo")
        yield ThreadItemDoneEvent(
            item=AssistantMessageItem(
                thread_id=thread.id,
                id=self.store.generate_item_id("message", thread, context),
                created_at=datetime.now(timezone.utc),
                content=[AssistantMessageContent(text="".join(answer_parts) or "No pude generar una respuesta. Probemos de nuevo.")],
            )
        )


server = TutorServer(store=store)


@app.get("/health")
async def health():
    return {"ok": True, "model": MODEL}


@app.post("/chatkit")
async def chatkit(request: Request):
    result = await server.process(await request.body(), context={"request": request})
    if isinstance(result, StreamingResult):
        return StreamingResponse(result, media_type="text/event-stream")
    return Response(content=result.json, media_type="application/json")


@app.post("/files")
async def upload_file(request: Request):
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(status_code=400, detail="Falta el archivo")
    raw = await upload.read()
    if len(raw) > 4 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="El archivo supera 4 MB")
    mime = upload.content_type or "application/octet-stream"
    allowed = {"image/png", "image/jpeg", "image/gif", "image/webp", "text/plain", "text/markdown", "application/json", "text/csv", "application/pdf"}
    if mime not in allowed:
        raise HTTPException(status_code=415, detail="Tipo de archivo no permitido")
    attachment_id = f"att_{uuid4().hex}"
    if mime.startswith("image/"):
        attachment: Attachment = ImageAttachment(id=attachment_id, name=upload.filename or "imagen", mime_type=mime)
    else:
        attachment = FileAttachment(id=attachment_id, name=upload.filename or "archivo", mime_type=mime)
    file_bytes[attachment_id] = raw
    await store.save_attachment(attachment, {})
    return Response(content=attachment.model_dump_json(), media_type="application/json")


# Vercel detects this FastAPI app and serves the single-page frontend from the same deployment.
frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "client"))
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")


