import asyncio

import pytest
from fastapi.testclient import TestClient

from app import main
from app.monitor import ATIVO, FINALIZADO, PAUSADO, Monitor
from app.pinger import ResultadoPing


async def ping_falso(host: str, timeout: float) -> ResultadoPing:
    await asyncio.sleep(0.01)
    if host.startswith("10.255."):
        return ResultadoPing(ok=False, erro="timeout")
    return ResultadoPing(ok=True, latencia_ms=5.0)


def test_ciclo_metricas_pausa_e_fim():
    async def cenario():
        m = Monitor(pinger=ping_falso)
        fila = m.assinar()
        await m.adicionar(["1.1.1.1", "10.255.0.1"])
        await m.iniciar(intervalo=0.2, duracao=0.9, timeout=1)
        await asyncio.sleep(0.5)
        await m.parar()
        assert m.status == PAUSADO
        restante = m.restante()
        assert 0.2 < restante < 0.7          # pausa guarda o tempo que falta
        await asyncio.sleep(0.3)
        assert m.restante() == pytest.approx(restante, abs=0.01)

        await m.iniciar(intervalo=0.2, duracao=0.9, timeout=1)  # continua
        await asyncio.sleep(restante + 0.4)
        assert m.status == FINALIZADO

        ok, falha = m.hosts["1.1.1.1"].resumo(), m.hosts["10.255.0.1"].resumo()
        assert ok["status"] == "online" and ok["perda_pct"] == 0 and ok["media_ms"] == 5.0
        assert falha["status"] == "offline" and falha["perda_pct"] == 100 and falha["ultimo_ms"] is None
        assert 3 <= ok["enviados"] <= 7

        mensagens = []
        while not fila.empty():
            mensagens.append(fila.get_nowait())
        assert any(x["tipo"] == "amostras" for x in mensagens)
        assert mensagens[-1]["estado"]["status"] == FINALIZADO

        await m.limpar_historico()
        assert m.hosts["1.1.1.1"].resumo()["status"] == "aguardando"
    asyncio.run(cenario())


def test_host_lento_nao_atrasa_os_outros():
    async def pinger(host, timeout):
        await asyncio.sleep(0.8 if host == "lento" else 0.01)
        return ResultadoPing(ok=True, latencia_ms=1.0)

    async def cenario():
        m = Monitor(pinger=pinger)
        await m.adicionar(["rapido", "lento"])
        await m.iniciar(intervalo=0.2, duracao=0, timeout=1)
        await asyncio.sleep(1.05)
        await m.parar()
        assert m.hosts["rapido"].enviados >= 5
        assert m.hosts["lento"].enviados == 1   # sem pings sobrepostos no mesmo host
    asyncio.run(cenario())


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(main, "Monitor", lambda: Monitor(pinger=ping_falso))
    with TestClient(main.app) as c:
        yield c


def test_api_e_websocket(cliente):
    assert "Ping Monitor" in cliente.get("/").text

    r = cliente.post("/api/hosts", json={"texto": "1.1.1.1\n\n  8.8.8.8 \nnao valido!\n1.1.1.1"}).json()
    assert r == {"adicionados": ["1.1.1.1", "8.8.8.8"], "repetidos": [], "invalidos": ["nao valido!"]}
    r = cliente.post("/api/hosts", json={"texto": "8.8.8.8\n9.9.9.9"}).json()
    assert r["adicionados"] == ["9.9.9.9"] and r["repetidos"] == ["8.8.8.8"]

    assert cliente.post("/api/iniciar", json={"intervalo": 0.1, "duracao": 0, "timeout": 1}).status_code == 422  # mínimo 0,2

    with cliente.websocket_connect("/ws") as ws:
        inicial = ws.receive_json()
        assert inicial["tipo"] == "snapshot" and [h["host"] for h in inicial["hosts"]] == ["1.1.1.1", "8.8.8.8", "9.9.9.9"]
        assert cliente.post("/api/iniciar", json={"intervalo": 0.2, "duracao": 0, "timeout": 1}).json()["status"] == ATIVO
        assert ws.receive_json()["estado"]["status"] == ATIVO
        amostras = ws.receive_json()
        assert amostras["tipo"] == "amostras" and len(amostras["amostras"]) == 3
        assert {r["host"] for r in amostras["resumos"]} == {"1.1.1.1", "8.8.8.8", "9.9.9.9"}
        cliente.post("/api/parar")

    assert cliente.delete("/api/hosts/9.9.9.9").status_code == 200
    assert cliente.delete("/api/hosts/9.9.9.9").status_code == 404
    assert len(cliente.get("/api/estado").json()["hosts"]) == 2
    cliente.delete("/api/hosts")
    assert cliente.get("/api/estado").json()["hosts"] == []
    assert cliente.post("/api/iniciar", json={}).status_code == 422  # sem hosts
