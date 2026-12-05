# ping-monitor

Monitoramento simultâneo de vários hosts por ping ICMP, com atualização em tempo real (WebSocket)
e linha do tempo dos últimos pings de cada host. Interface escura, estilo NOC.

## Estrutura

```
ping-monitor/
├── app/
│   ├── main.py        # API REST + WebSocket (FastAPI)
│   ├── monitor.py     # motor: estado dos hosts, ciclo de pings concorrentes, envio em tempo real
│   ├── pinger.py      # ping real pelo comando do sistema (Linux, macOS, Windows) e leitura da latência
│   └── validacao.py   # leitura da lista colada (um host por linha) e validação de IP/hostname
├── templates/
│   └── index.html     # frontend completo (HTML + Tailwind via CDN + JavaScript puro)
├── tests/             # pytest (motor com ping simulado, API, WebSocket, validação, ping real no localhost)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── requirements-dev.txt
```

## Como executar

### Com Docker (um comando)

```bash
cd ping-monitor
docker compose up -d --build
```

Abra http://localhost:9000. Para usar outra porta na sua máquina: `PORTA=9100 docker compose up -d --build` (dentro do container o app sempre usa a 8000).

Parar: `docker compose down`. Logs: `docker compose logs -f`.

O container roda sem root; o ping funciona pelo socket ICMP liberado no `docker-compose.yml`
(`net.ipv4.ping_group_range`). Os pings saem pela rede do Docker (NAT da máquina).

Se algum host só for alcançável pela rede da própria máquina (por exemplo, uma VPN IPsec que só aceita o IP virtual
da máquina) e aparecer offline no container mas responder no terminal, use a rede do host: no `docker-compose.yml`,
remova `ports` e `sysctls` e descomente `network_mode: host` e `PORT`.

### Sem Docker

Requer Python 3.10 ou mais novo.

```bash
cd ping-monitor
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Abra http://127.0.0.1:8000.

Para acessar de outras máquinas da rede, use `--host 0.0.0.0`. Não há autenticação: faça isso só em rede confiável.

Testes:

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Uso

1. Cole IPs ou hostnames na caixa **Hosts**, um por linha (linhas vazias e espaços nas pontas são ignorados), e clique em
   **Adicionar Hosts** (ou Ctrl+Enter). Repetidos não entram de novo; os inválidos ficam na caixa para corrigir.
2. Defina o **intervalo** (padrão 1 s; aceita decimais como 0.5, mínimo 0.2), o **timeout** de cada ping e a **duração**
   (ou marque *Infinito*; duração 0 também é infinito).
3. **Iniciar** dispara os pings. **Pausar** para e guarda o tempo que falta; **Continuar** retoma. **Limpar Histórico**
   zera os resultados e mantém os hosts. **Limpar Todos** remove todos os hosts (pede confirmação).
4. Passe o mouse sobre cada traço da linha do tempo para ver o horário e a latência. Verde = resposta (a altura acompanha a
   latência), amarelo = resposta lenta (3× a média), vermelho = sem resposta.

Detalhes do motor:

- Os pings de todos os hosts saem ao mesmo tempo a cada intervalo (asyncio, até 256 simultâneos).
- Um host que não responde não atrasa os demais: cada ping tem timeout próprio, e um host com ping ainda em andamento
  não recebe outro (sem pings sobrepostos). Com timeout maior que o intervalo, um host offline é testado
  aproximadamente uma vez a cada timeout.
- Perda (%) e média contam desde o início ou desde o último **Limpar Histórico**. O servidor guarda os últimos 600
  pings de cada host; a tela mostra 30, 60, 120 ou 300.
- Os dados ficam em memória: reiniciar o servidor zera hosts e histórico. Várias abas podem ficar abertas ao mesmo tempo
  e veem o mesmo estado.

## Permissão para ICMP

O app usa o comando `ping` do próprio sistema, então **não precisa rodar como root/administrador**:

- **Linux:** o `ping` já vem com a permissão necessária (capability `cap_net_raw` ou a faixa
  `net.ipv4.ping_group_range`). Se `ping 8.8.8.8` funcionar no terminal com o seu usuário, o app funciona.
  Em containers mínimos, instale o pacote `iputils-ping` e, se preciso, rode com `--cap-add NET_RAW`.
- **Windows:** qualquer usuário pode usar `ping`. Se o Firewall bloquear ICMP, libere
  "Compartilhamento de Arquivo e Impressora (Solicitação de Eco - ICMPv4)".
- **macOS:** funciona sem configuração.

Hosts que bloqueiam ICMP aparecem como offline mesmo estando no ar.

## API

| Método | Caminho | Corpo | O que faz |
|---|---|---|---|
| GET | `/api/estado` | | Estado completo (status, configuração, hosts, histórico) |
| POST | `/api/hosts` | `{"texto": "8.8.8.8\n1.1.1.1"}` | Adiciona hosts; devolve adicionados, repetidos e inválidos |
| DELETE | `/api/hosts/{host}` | | Remove um host |
| DELETE | `/api/hosts` | | Remove todos |
| POST | `/api/iniciar` | `{"intervalo": 1, "duracao": 0, "timeout": 1}` | Inicia ou continua (duração em segundos, 0 = infinito) |
| POST | `/api/parar` | | Pausa |
| POST | `/api/limpar-historico` | | Zera os resultados |
| WS | `/ws` | | `snapshot` ao conectar e a cada mudança; `amostras` com os resultados novos |
