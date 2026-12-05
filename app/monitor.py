"""Motor do monitoramento: estado dos hosts, ciclo de pings concorrentes e envio para as telas abertas."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .pinger import ResultadoPing, ping

HISTORICO_MAX = 600       # amostras guardadas por host (a tela mostra as últimas N)
HISTORICO_SNAPSHOT = 300  # amostras enviadas a quem conecta
PINGS_SIMULTANEOS = 256   # limite de processos de ping ao mesmo tempo
ATRASO_ENVIO = 0.1        # agrupa os resultados que chegam juntos numa só mensagem

PARADO, ATIVO, PAUSADO, FINALIZADO = "parado", "ativo", "pausado", "finalizado"

Pinger = Callable[[str, float], Awaitable[ResultadoPing]]


@dataclass(frozen=True)
class Amostra:
    t: float            # horário (epoch, segundos)
    ok: bool
    ms: float | None

    def lista(self) -> list[Any]:
        return [round(self.t, 3), self.ok, None if self.ms is None else round(self.ms, 2)]


class HostEstado:
    def __init__(self, host: str) -> None:
        self.host = host
        self.historico: deque[Amostra] = deque(maxlen=HISTORICO_MAX)
        self.em_voo = False   # ping ainda sem resposta: não dispara outro para o mesmo host
        self.geracao = 0      # muda ao limpar o histórico: descarta respostas de pings antigos
        self.limpar()

    def limpar(self) -> None:
        self.historico.clear()
        self.enviados = 0
        self.recebidos = 0
        self.soma_ms = 0.0
        self.ultimo: Amostra | None = None
        self.geracao += 1

    def registrar(self, amostra: Amostra) -> None:
        self.historico.append(amostra)
        self.enviados += 1
        if amostra.ok and amostra.ms is not None:
            self.recebidos += 1
            self.soma_ms += amostra.ms
        self.ultimo = amostra

    def resumo(self) -> dict[str, Any]:
        status = "aguardando" if self.ultimo is None else ("online" if self.ultimo.ok else "offline")
        return {
            "host": self.host,
            "status": status,
            "ultimo_ms": self.ultimo.ms if self.ultimo and self.ultimo.ok else None,
            "media_ms": round(self.soma_ms / self.recebidos, 2) if self.recebidos else None,
            "perda_pct": round(100 * (self.enviados - self.recebidos) / self.enviados, 1) if self.enviados else None,
            "enviados": self.enviados,
            "recebidos": self.recebidos,
        }


class Monitor:
    def __init__(self, pinger: Pinger = ping) -> None:
        self.pinger = pinger
        self.hosts: dict[str, HostEstado] = {}
        self.intervalo = 1.0
        self.duracao = 0.0    # segundos; 0 = para sempre
        self.timeout = 1.0
        self.status = PARADO
        self._decorrido = 0.0               # tempo ativo acumulado (pausas não contam)
        self._ativo_desde: float | None = None
        self._tarefa: asyncio.Task | None = None
        self._pendentes: list[tuple[str, Amostra]] = []
        self._envio_agendado = False
        self._limite = asyncio.Semaphore(PINGS_SIMULTANEOS)
        self._assinantes: set[asyncio.Queue] = set()

    # ───────────────────────── hosts ─────────────────────────

    async def adicionar(self, hosts: list[str]) -> list[str]:
        novos = [h for h in hosts if h not in self.hosts]
        for h in novos:
            self.hosts[h] = HostEstado(h)
        if novos:
            await self.enviar_snapshot()
        return novos

    async def remover(self, host: str) -> bool:
        if self.hosts.pop(host, None) is None:
            return False
        await self.enviar_snapshot()
        return True

    async def limpar_todos(self) -> None:
        self.hosts.clear()
        await self.enviar_snapshot()

    async def limpar_historico(self) -> None:
        for h in self.hosts.values():
            h.limpar()
        self._pendentes.clear()
        await self.enviar_snapshot()

    # ───────────────────────── execução ─────────────────────────

    def restante(self) -> float | None:
        """Segundos que faltam (None = para sempre)."""
        if not self.duracao:
            return None
        decorrido = self._decorrido + (time.monotonic() - self._ativo_desde if self._ativo_desde else 0)
        return max(0.0, self.duracao - decorrido)

    async def iniciar(self, intervalo: float, duracao: float, timeout: float) -> None:
        if self.status == ATIVO:
            await self.parar(enviar=False)
        # Depois de finalizado (ou nunca iniciado) começa uma nova contagem; depois de pausado, continua
        if self.status in (PARADO, FINALIZADO) or duracao != self.duracao:
            self._decorrido = 0.0
        self.intervalo, self.duracao, self.timeout = intervalo, duracao, timeout
        self.status = ATIVO
        self._ativo_desde = time.monotonic()
        self._tarefa = asyncio.create_task(self._ciclo())
        await self.enviar_snapshot()

    async def parar(self, enviar: bool = True) -> None:
        if self.status != ATIVO:
            return
        self._acumular()
        self.status = PAUSADO
        await self._cancelar_ciclo()
        if enviar:
            await self.enviar_snapshot()

    async def encerrar(self) -> None:
        """Ao desligar o servidor."""
        await self._cancelar_ciclo()

    def _acumular(self) -> None:
        if self._ativo_desde is not None:
            self._decorrido += time.monotonic() - self._ativo_desde
            self._ativo_desde = None

    async def _cancelar_ciclo(self) -> None:
        tarefa, self._tarefa = self._tarefa, None
        if tarefa and tarefa is not asyncio.current_task():
            tarefa.cancel()
            try:
                await tarefa
            except asyncio.CancelledError:
                pass

    async def _ciclo(self) -> None:
        """A cada intervalo, dispara um ping em cada host que não tem ping em andamento."""
        proximo = time.monotonic()
        while True:
            restante = self.restante()
            if restante is not None and restante <= 0:
                self._acumular()
                self.status = FINALIZADO
                self._tarefa = None
                await self.enviar_snapshot()
                return

            for estado in list(self.hosts.values()):
                if not estado.em_voo:
                    estado.em_voo = True
                    asyncio.create_task(self._pingar(estado))

            proximo += self.intervalo
            agora = time.monotonic()
            if proximo < agora:  # atrasou (máquina ocupada): não tenta compensar disparando em rajada
                proximo = agora
            espera = proximo - agora
            await asyncio.sleep(espera if restante is None else min(espera, restante))

    async def _pingar(self, estado: HostEstado) -> None:
        geracao = estado.geracao
        try:
            async with self._limite:
                resultado = await self.pinger(estado.host, self.timeout)
        except Exception as erro:  # pinger nunca deve derrubar o ciclo
            resultado = ResultadoPing(ok=False, erro=str(erro))
        finally:
            estado.em_voo = False

        # Descarta: host removido, histórico limpo durante o ping ou monitoramento parado
        if self.hosts.get(estado.host) is not estado or estado.geracao != geracao or self.status != ATIVO:
            return
        amostra = Amostra(t=time.time(), ok=resultado.ok, ms=resultado.latencia_ms if resultado.ok else None)
        estado.registrar(amostra)
        self._pendentes.append((estado.host, amostra))
        if not self._envio_agendado:
            self._envio_agendado = True
            asyncio.get_running_loop().call_later(ATRASO_ENVIO, lambda: asyncio.ensure_future(self._enviar_pendentes()))

    # ───────────────────────── tempo real ─────────────────────────

    def estado(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "intervalo": self.intervalo,
            "duracao": self.duracao,
            "timeout": self.timeout,
            "restante": self.restante(),
            "hora_servidor": time.time(),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "tipo": "snapshot",
            "estado": self.estado(),
            "hosts": [
                {**h.resumo(), "historico": [a.lista() for a in list(h.historico)[-HISTORICO_SNAPSHOT:]]}
                for h in self.hosts.values()
            ],
        }

    async def _enviar_pendentes(self) -> None:
        self._envio_agendado = False
        pendentes, self._pendentes = self._pendentes, []
        if not pendentes:
            return
        alterados = {host for host, _ in pendentes if host in self.hosts}
        self._publicar({
            "tipo": "amostras",
            "estado": self.estado(),
            "amostras": [[host, *a.lista()] for host, a in pendentes if host in alterados],
            "resumos": [self.hosts[h].resumo() for h in alterados],
        })

    async def enviar_snapshot(self) -> None:
        self._publicar(self.snapshot())

    def _publicar(self, mensagem: dict[str, Any]) -> None:
        for fila in list(self._assinantes):
            try:
                fila.put_nowait(mensagem)
            except asyncio.QueueFull:
                # Tela lenta: descarta o atrasado e manda o estado completo
                while not fila.empty():
                    fila.get_nowait()
                fila.put_nowait(self.snapshot())

    def assinar(self) -> asyncio.Queue:
        fila: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._assinantes.add(fila)
        return fila

    def cancelar_assinatura(self, fila: asyncio.Queue) -> None:
        self._assinantes.discard(fila)
