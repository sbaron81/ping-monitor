"""API e WebSocket do Ping Monitor."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from .monitor import Monitor
from .validacao import ler_lista, normalizar

RAIZ = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=RAIZ / "templates")


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    app.state.monitor = Monitor()
    yield
    await app.state.monitor.encerrar()


app = FastAPI(title="Ping Monitor", lifespan=ciclo_de_vida)


def monitor_de(request: Request) -> Monitor:
    return request.app.state.monitor


class ListaHosts(BaseModel):
    texto: str = Field(max_length=200_000)


class Execucao(BaseModel):
    intervalo: float = Field(1.0, ge=0.2, le=3600, description="Segundos entre pings")
    duracao: float = Field(0, ge=0, le=7 * 24 * 3600, description="Segundos de monitoramento (0 = para sempre)")
    timeout: float = Field(1.0, ge=0.2, le=10, description="Timeout de cada ping, em segundos")


@app.get("/", response_class=HTMLResponse)
async def pagina(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/api/estado")
async def estado(request: Request):
    return monitor_de(request).snapshot()


@app.post("/api/hosts")
async def adicionar_hosts(request: Request, corpo: ListaHosts):
    validos, invalidos = ler_lista(corpo.texto)
    novos = await monitor_de(request).adicionar(validos)
    return {"adicionados": novos, "repetidos": [h for h in validos if h not in novos], "invalidos": invalidos}


@app.delete("/api/hosts/{host:path}")
async def remover_host(request: Request, host: str):
    if not await monitor_de(request).remover(normalizar(host)):
        raise HTTPException(404, "Host não está na lista")
    return {"removido": host}


@app.delete("/api/hosts")
async def limpar_hosts(request: Request):
    await monitor_de(request).limpar_todos()
    return {"ok": True}


@app.post("/api/iniciar")
async def iniciar(request: Request, corpo: Execucao):
    monitor = monitor_de(request)
    if not monitor.hosts:
        raise HTTPException(422, "Adicione pelo menos um host antes de iniciar")
    await monitor.iniciar(corpo.intervalo, corpo.duracao, corpo.timeout)
    return monitor.estado()


@app.post("/api/parar")
async def parar(request: Request):
    monitor = monitor_de(request)
    await monitor.parar()
    return monitor.estado()


@app.post("/api/limpar-historico")
async def limpar_historico(request: Request):
    await monitor_de(request).limpar_historico()
    return {"ok": True}


@app.websocket("/ws")
async def tempo_real(ws: WebSocket):
    """Envia o estado completo ao conectar e, depois, cada lote de resultados."""
    monitor: Monitor = ws.app.state.monitor
    await ws.accept()
    fila = monitor.assinar()
    recebendo = asyncio.create_task(_esperar_fechar(ws))  # percebe a tela fechada mesmo sem nada a enviar
    try:
        await ws.send_json(monitor.snapshot())
        while not recebendo.done():
            obtendo = asyncio.create_task(fila.get())
            feito, _ = await asyncio.wait({obtendo, recebendo}, return_when=asyncio.FIRST_COMPLETED)
            if obtendo in feito:
                await ws.send_json(obtendo.result())
            else:
                obtendo.cancel()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        recebendo.cancel()
        monitor.cancelar_assinatura(fila)


async def _esperar_fechar(ws: WebSocket) -> None:
    try:
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return
