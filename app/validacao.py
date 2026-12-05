"""Leitura e validação da lista de hosts colada pelo usuário."""

from __future__ import annotations

import ipaddress
import re

# Rótulos de 1 a 63 caracteres (letras, dígitos e hífen, sem hífen nas pontas); até 253 no total
_ROTULO = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


def host_valido(host: str) -> bool:
    if not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    # Parece um IPv4 mas não é (ex.: 10.0.0.300): inválido, não tratar como nome
    if re.fullmatch(r"[\d.]+", host):
        return False
    return all(_ROTULO.match(rotulo) for rotulo in host.rstrip(".").split("."))


def normalizar(host: str) -> str:
    """Forma única do host, para não duplicar (IPv6 abreviado, nome em minúsculas, sem ponto final)."""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host.rstrip(".").lower()


def ler_lista(texto: str) -> tuple[list[str], list[str]]:
    """Separa a lista (um host por linha) em válidos e inválidos, sem linhas vazias nem repetidos.

    Aceita também vírgula e ponto e vírgula; espaços nas pontas são ignorados.
    """
    validos: list[str] = []
    invalidos: list[str] = []
    for item in re.split(r"[\r\n,;]+", texto):
        host = item.strip()
        if not host:
            continue
        if host_valido(host):
            host, destino = normalizar(host), validos
        else:
            destino = invalidos
        if host not in destino:
            destino.append(host)
    return validos, invalidos
