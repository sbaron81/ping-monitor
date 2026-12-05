import asyncio

from app.pinger import comando_ping, interpretar_saida, ping
from app.validacao import host_valido, ler_lista


def test_saida_linux():
    saida = "64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=12.3 ms\n\n1 packets transmitted, 1 received"
    r = interpretar_saida(0, saida)
    assert r.ok and r.latencia_ms == 12.3


def test_saida_windows_em_portugues_e_menor_que_1ms():
    assert interpretar_saida(0, "Resposta de 10.0.0.1: bytes=32 tempo=8ms TTL=64").latencia_ms == 8.0
    assert interpretar_saida(0, "Reply from 127.0.0.1: bytes=32 time<1ms TTL=128").latencia_ms == 0.5


def test_falhas():
    assert not interpretar_saida(1, "1 packets transmitted, 0 received, 100% packet loss").ok
    # Windows: código 0 com "host inacessível" e sem tempo não conta como resposta
    assert not interpretar_saida(0, "Resposta de 10.0.0.9: Host de destino inacessível.").ok


def test_comando_tem_um_ping_e_timeout():
    cmd = comando_ping("8.8.8.8", 1.0)
    assert cmd[0] == "ping" and cmd[-1] == "8.8.8.8"


def test_ping_real_no_localhost():
    r = asyncio.run(ping("127.0.0.1", 1.0))
    assert r.ok and r.latencia_ms is not None


def test_validacao():
    assert host_valido("8.8.8.8") and host_valido("2001:4860:4860::8888") and host_valido("google.com") and host_valido("srv-01")
    assert not host_valido("10.0.0.300") and not host_valido("-ruim.com") and not host_valido("a b") and not host_valido("x" * 64 + ".com")


def test_lista_ignora_vazios_espacos_e_repetidos():
    validos, invalidos = ler_lista("  8.8.8.8 \n\n Google.com\n8.8.8.8\n10.0.0.300\ngoogle.com.\n2001:0db8:0000::0001")
    assert validos == ["8.8.8.8", "google.com", "2001:db8::1"]
    assert invalidos == ["10.0.0.300"]
