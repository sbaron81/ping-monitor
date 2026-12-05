"""Ping ICMP real usando o comando `ping` do sistema operacional.

Usar o binário do sistema evita precisar de root/administrador: no Linux ele já tem a permissão
(cap_net_raw ou ping_group_range), no Windows e no macOS qualquer usuário pode executá-lo.
"""

from __future__ import annotations

import asyncio
import platform
import re
from dataclasses import dataclass

SISTEMA = platform.system().lower()

# "time=12.3 ms", "time<1ms", "tempo=12ms" (Windows em português), "tiempo=12ms"
_LATENCIA = re.compile(r"(?:time|tempo|tiempo|zeit|temps)\s*([=<])\s*([\d.,]+)\s*ms", re.IGNORECASE)


@dataclass(frozen=True)
class ResultadoPing:
    ok: bool
    latencia_ms: float | None = None
    erro: str | None = None


def comando_ping(host: str, timeout: float) -> list[str]:
    """Monta o comando de um único ping com timeout, conforme o sistema operacional."""
    if SISTEMA == "windows":
        return ["ping", "-n", "1", "-w", str(max(1, int(timeout * 1000))), host]
    if SISTEMA == "darwin":
        return ["ping", "-c", "1", "-n", "-W", str(max(1, int(timeout * 1000))), host]
    # Linux (iputils/busybox): -W em segundos inteiros
    return ["ping", "-c", "1", "-n", "-W", str(max(1, round(timeout))), host]


def interpretar_saida(codigo_saida: int, saida: str) -> ResultadoPing:
    """Extrai sucesso e latência da saída do ping (Linux, macOS e Windows, em vários idiomas)."""
    achado = _LATENCIA.search(saida)
    if codigo_saida == 0 and achado:
        valor = float(achado.group(2).replace(",", "."))
        # "time<1ms" do Windows: registra como 0,5 ms
        return ResultadoPing(ok=True, latencia_ms=valor / 2 if achado.group(1) == "<" else valor)
    if codigo_saida == 0:
        # Windows devolve 0 em "Destination host unreachable"; sem latência não conta como resposta
        return ResultadoPing(ok=False, erro="sem resposta")
    linhas = [linha.strip() for linha in saida.splitlines() if linha.strip()]
    return ResultadoPing(ok=False, erro=linhas[-1][:120] if linhas else "sem resposta")


async def ping(host: str, timeout: float = 1.0) -> ResultadoPing:
    """Um ping no host. Nunca demora muito mais que o timeout (o processo é encerrado se travar)."""
    try:
        processo = await asyncio.create_subprocess_exec(
            *comando_ping(host, timeout),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError:
        return ResultadoPing(ok=False, erro="comando ping não encontrado")

    try:
        saida, _ = await asyncio.wait_for(processo.communicate(), timeout=timeout + 1.5)
    except asyncio.TimeoutError:
        processo.kill()
        await processo.wait()
        return ResultadoPing(ok=False, erro="timeout")

    return interpretar_saida(processo.returncode or 0, saida.decode(errors="replace"))
