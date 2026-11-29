#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════╗
   Servidor de chat estilo IRC  —  socket + threading + cores ANSI
╚══════════════════════════════════════════════════════════════════╝

Uso na VPS:
    python3 irc_server.py                          # escuta em 0.0.0.0:7777
    python3 irc_server.py --porta 7777 --nome "Meu Chat" --banner banner.txt

Conectar (de qualquer máquina):
    nc     IP_DA_VPS 7777
    telnet IP_DA_VPS 7777

Banner personalizado: edite o banner.txt (relido a cada conexão, sem reiniciar).
  Tags de estilo:  {vermelho} {verde} {amarelo} {azul} {magenta} {ciano} {branco} {cinza}
                   {negrito} {fraco} {italico} {sublinhado} {piscar} {invertido} {reset}
  Variáveis:       {servidor} {online} {data} {hora} {porta} {uptime}

Comandos: /who  /nick  /ip  /color  /stats  /ajuda  /sair
"""

import argparse
import os
import platform
import queue
import random
import re
import shutil
import signal
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime

# ═══════════════════════════════ CONFIGURAÇÃO ═══════════════════════════════

HOST_PADRAO = "0.0.0.0"
PORTA_PADRAO = 7777
NOME_PADRAO = "Chat da VPS"
BANNER_ARQ_PADRAO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banner.txt")

MAX_CONEXOES = 100          # conexões simultâneas (inclui quem ainda não escolheu apelido)
TIMEOUT_REGISTRO = 60       # segundos para informar o apelido
TENTATIVAS_NICK = 5         # tentativas de apelido antes de encerrar a conexão
NICK_MIN, NICK_MAX = 2, 16
NICKS_RESERVADOS = {"servidor", "server", "sistema", "admin", "root"}
MAX_LINHA = 512             # tamanho máximo de uma mensagem (caracteres)
FLOOD_MAX = 5               # no máximo FLOOD_MAX linhas...
FLOOD_JANELA = 5.0          # ...a cada FLOOD_JANELA segundos
FILA_SAIDA_MAX = 500        # mensagens pendentes antes de derrubar um cliente travado
ECO_FORMATADO = True        # troca a linha digitada pelo usuário pela versão formatada
IP_SOMENTE_PROPRIO = False  # True = /ip só mostra o IP do próprio usuário

# ═══════════════════════════════ ESTILOS ANSI ═══════════════════════════════

RESET = "\033[0m"
NEGRITO = "\033[1m"
FRACO = "\033[2m"
ITALICO = "\033[3m"
SUBLINHADO = "\033[4m"
PISCAR = "\033[5m"
INVERTIDO = "\033[7m"
APAGAR_LINHA_ANTERIOR = "\033[1A\r\033[2K"

CORES = {
    "vermelho": "\033[91m",
    "verde":    "\033[92m",
    "amarelo":  "\033[93m",
    "azul":     "\033[94m",
    "magenta":  "\033[95m",
    "ciano":    "\033[96m",
    "branco":   "\033[97m",
    "cinza":    "\033[90m",
}
# Nomes alternativos aceitos no /color (inglês e variações)
APELIDOS_COR = {
    "red": "vermelho", "green": "verde", "yellow": "amarelo", "blue": "azul",
    "purple": "magenta", "roxo": "magenta", "rosa": "magenta", "pink": "magenta",
    "cyan": "ciano", "white": "branco", "gray": "cinza", "grey": "cinza",
}
CORES_SORTEIO = ["vermelho", "verde", "amarelo", "azul", "magenta", "ciano"]

VERM, VERDE, AMAR = CORES["vermelho"], CORES["verde"], CORES["amarelo"]
AZUL, MAG, CIANO = CORES["azul"], CORES["magenta"], CORES["ciano"]
BRANCO, CINZA = CORES["branco"], CORES["cinza"]

ESTILOS_BANNER = {
    **CORES,
    "negrito": NEGRITO, "fraco": FRACO, "italico": ITALICO, "sublinhado": SUBLINHADO,
    "piscar": PISCAR, "invertido": INVERTIDO, "reset": RESET,
}

BANNER_PADRAO = """\
{ciano}{negrito}   ██████╗██╗  ██╗ █████╗ ████████╗
{ciano}{negrito}  ██╔════╝██║  ██║██╔══██╗╚══██╔══╝
{azul}{negrito}  ██║     ███████║███████║   ██║
{azul}{negrito}  ██║     ██╔══██║██╔══██║   ██║
{magenta}{negrito}  ╚██████╗██║  ██║██║  ██║   ██║
{magenta}{negrito}   ╚═════╝╚═╝  ╚═╝╚═╝  ╚═╝   ╚═╝{reset}

  {amarelo}Bem-vindo(a) ao {negrito}{servidor}{reset}
  {cinza}{data} · {hora} · {online} usuário(s) online · porta {porta}{reset}
  {cinza}─────────────────────────────────────────────{reset}
"""

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TAG_RE = re.compile(r"\{(\w+)\}")
NICK_RE = re.compile(r"^[^\W\d_][\w-]*$")  # começa com letra; depois letras, números, _ ou -

# Telnet
IAC, SE, SB, WILL, WONT, DO, DONT = 255, 240, 250, 251, 252, 253, 254

# ═══════════════════════════════ UTILITÁRIOS ════════════════════════════════

CONSOLE_COLORIDO = sys.stdout.isatty()


def log(msg):
    """Log no console do servidor."""
    if not CONSOLE_COLORIDO:
        msg = ANSI_RE.sub("", msg)
    carimbo = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{carimbo}] {msg}", flush=True)


def hora():
    return datetime.now().strftime("%H:%M")


def carimbo():
    return f"{CINZA}[{hora()}]{RESET}"


def msg_erro(t):    return f"{carimbo()} {VERM}{NEGRITO}✖{RESET} {VERM}{t}{RESET}"
def msg_aviso(t):   return f"{carimbo()} {AMAR}{NEGRITO}!{RESET} {AMAR}{t}{RESET}"
def msg_ok(t):      return f"{carimbo()} {VERDE}{NEGRITO}✔{RESET} {t}"
def msg_info(t):    return f"{carimbo()} {CIANO}{NEGRITO}»{RESET} {t}"
def msg_entrada(t): return f"{carimbo()} {VERDE}{NEGRITO}→{RESET} {t}"
def msg_saida(t):   return f"{carimbo()} {VERM}{NEGRITO}←{RESET} {t}"
def msg_sistema(t): return f"{carimbo()} {AMAR}{NEGRITO}***{RESET} {t}"


def len_visivel(s):
    return len(ANSI_RE.sub("", s))


def ljust_visivel(s, largura):
    return s + " " * max(0, largura - len_visivel(s))


def num(x, casas=1):
    """Número no formato brasileiro (vírgula decimal)."""
    return f"{x:.{casas}f}".replace(".", ",")


def fmt_bytes(n):
    n = float(n)
    for unidade in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024 or unidade == "PB":
            return f"{int(n)} B" if unidade == "B" else f"{num(n)} {unidade}"
        n /= 1024


def duracao(segundos):
    """Ex.: 3725 -> '1h 2m'. Mostra as duas maiores unidades."""
    s = int(max(0, segundos))
    partes = []
    for nome, tam in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if s >= tam or (nome == "s" and not partes):
            q, s = divmod(s, tam)
            partes.append(f"{q}{nome}")
        if len(partes) == 2:
            break
    return " ".join(partes)


def barra(pct, largura=20):
    pct = max(0.0, min(100.0, pct))
    cheio = round(pct / 100 * largura)
    cor = VERDE if pct < 60 else AMAR if pct < 85 else VERM
    return (f"{cor}{'█' * cheio}{RESET}{CINZA}{'░' * (largura - cheio)}{RESET} "
            f"{cor}{NEGRITO}{num(pct)}%{RESET}")


def caixa(titulo, linhas, cor=CIANO):
    """Desenha uma caixa com bordas, alinhando mesmo com códigos ANSI."""
    largura = max(len_visivel(l) for l in [titulo] + linhas) + 4

    def linha(txt):
        return f"{cor}║{RESET}  {ljust_visivel(txt, largura - 4)}  {cor}║{RESET}"

    saida = [f"{cor}╔{'═' * largura}╗{RESET}",
             linha(f"{NEGRITO}{BRANCO}{titulo}{RESET}"),
             f"{cor}╠{'═' * largura}╣{RESET}"]
    saida += [linha(l) for l in linhas]
    saida.append(f"{cor}╚{'═' * largura}╝{RESET}")
    return "\r\n".join(saida)


def remover_telnet(dados: bytes) -> bytes:
    """Remove sequências de negociação Telnet (IAC ...)."""
    out = bytearray()
    i, n = 0, len(dados)
    while i < n:
        b = dados[i]
        if b != IAC:
            out.append(b)
            i += 1
            continue
        if i + 1 >= n:
            break
        cmd = dados[i + 1]
        if cmd == IAC:                       # 0xFF escapado
            out.append(IAC)
            i += 2
        elif cmd in (WILL, WONT, DO, DONT):  # IAC WILL <opção>
            i += 3
        elif cmd == SB:                      # IAC SB ... IAC SE
            fim = dados.find(bytes([IAC, SE]), i + 2)
            i = n if fim == -1 else fim + 2
        else:
            i += 2
    return bytes(out)


def limpar_entrada(dados: bytes) -> str:
    """Decodifica, aplica backspaces e remove caracteres de controle/ANSI do usuário."""
    texto = remover_telnet(dados).decode("utf-8", errors="replace")
    resultado = []
    for ch in texto:
        if ch in ("\b", "\x7f"):
            if resultado:
                resultado.pop()
        elif ch.isprintable():   # descarta ESC, \r, \0, controles bidi etc.
            resultado.append(ch)
    return "".join(resultado).strip()[:MAX_LINHA]


def validar_nick(nick):
    """Retorna uma mensagem de erro, ou None se o apelido for válido."""
    if not nick:
        return "O apelido não pode ficar vazio."
    if not (NICK_MIN <= len(nick) <= NICK_MAX):
        return f"O apelido deve ter entre {NICK_MIN} e {NICK_MAX} caracteres."
    if not NICK_RE.match(nick):
        return "Use apenas letras, números, _ ou -, começando com uma letra."
    if nick.lower() in NICKS_RESERVADOS:
        return f"O apelido '{nick}' é reservado. Escolha outro."
    return None

# ═══════════════════════════ ESTATÍSTICAS DA VPS ════════════════════════════


def _ler(caminho):
    try:
        with open(caminho, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def nome_distro():
    t = _ler("/etc/os-release")
    if t:
        for l in t.splitlines():
            if l.startswith("PRETTY_NAME="):
                return l.split("=", 1)[1].strip().strip('"')
    return f"{platform.system()} {platform.release()}"


def modelo_cpu():
    t = _ler("/proc/cpuinfo")
    if t:
        for l in t.splitlines():
            if l.lower().startswith("model name"):
                return re.sub(r"\s+", " ", l.split(":", 1)[1]).strip()
    return platform.processor() or "desconhecido"


def uptime_sistema():
    t = _ler("/proc/uptime")
    return float(t.split()[0]) if t else None


def carga_media():
    try:
        return os.getloadavg()
    except (OSError, AttributeError):
        return None


def uso_cpu(intervalo=0.5):
    def amostra():
        t = _ler("/proc/stat")
        if not t:
            return None
        campos = [int(x) for x in t.splitlines()[0].split()[1:9]]
        ocioso = campos[3] + (campos[4] if len(campos) > 4 else 0)  # idle + iowait
        return ocioso, sum(campos)

    a = amostra()
    if not a:
        return None
    time.sleep(intervalo)
    b = amostra()
    d_total = b[1] - a[1]
    return 100.0 * (1 - (b[0] - a[0]) / d_total) if d_total > 0 else 0.0


def _meminfo():
    t = _ler("/proc/meminfo")
    if not t:
        return {}
    info = {}
    for l in t.splitlines():
        chave, _, resto = l.partition(":")
        partes = resto.split()
        if partes and partes[0].isdigit():
            info[chave] = int(partes[0]) * 1024
    return info


def memoria():
    m = _meminfo()
    total = m.get("MemTotal")
    if not total:
        return None
    disponivel = m.get("MemAvailable", m.get("MemFree", 0))
    return total - disponivel, total


def swap():
    m = _meminfo()
    total = m.get("SwapTotal")
    if total is None:
        return None
    return total - m.get("SwapFree", 0), total


def trafego_rede():
    t = _ler("/proc/net/dev")
    if not t:
        return None
    rx = tx = 0
    for l in t.splitlines()[2:]:
        iface, _, dados = l.partition(":")
        if iface.strip() == "lo":
            continue
        campos = dados.split()
        if len(campos) >= 9:
            rx += int(campos[0])
            tx += int(campos[8])
    return rx, tx


def total_processos():
    try:
        return sum(1 for d in os.listdir("/proc") if d.isdigit())
    except OSError:
        return None


def rss_processo():
    t = _ler("/proc/self/status")
    if t:
        for l in t.splitlines():
            if l.startswith("VmRSS:"):
                return int(l.split()[1]) * 1024
    return None

# ═════════════════════════════════ CLIENTE ══════════════════════════════════


class Cliente:
    """Uma conexão. Leitura na thread da conexão; escrita numa thread própria
    (fila), para que um cliente lento nunca trave o chat dos outros."""

    def __init__(self, sock, endereco):
        self.sock = sock
        self.ip, self.porta = endereco[0], endereco[1]
        self.nick = None
        self.cor = random.choice(CORES_SORTEIO)
        self.conectado_em = time.time()
        self.ultima_atividade = time.time()
        self.historico = deque()       # horários das últimas linhas (antiflood)
        self.buffer = b""
        self.ativo = True
        self.saiu = False              # True quando usa /sair
        self.motivo_saida = ""
        self.fila = queue.Queue(maxsize=FILA_SAIDA_MAX)
        self.escritor = threading.Thread(target=self._escritor, daemon=True,
                                         name=f"escritor-{self.ip}:{self.porta}")
        self.escritor.start()

    @property
    def ident(self):
        return f"{self.nick or '?'} ({self.ip}:{self.porta})"

    @property
    def nick_colorido(self):
        return f"{NEGRITO}{CORES[self.cor]}{self.nick}{RESET}"

    # ── saída ──
    def enviar(self, texto, nova_linha=True):
        if not self.ativo:
            return
        if nova_linha:
            texto += "\r\n"
        try:
            self.fila.put_nowait(texto.encode("utf-8", errors="replace"))
        except queue.Full:
            log(f"{self.ident} não está lendo as mensagens — desconectando.")
            self.derrubar()

    def _escritor(self):
        while True:
            try:
                dados = self.fila.get(timeout=1)
            except queue.Empty:
                if not self.ativo:
                    return
                continue
            if dados is None:
                return
            try:
                self.sock.sendall(dados)
            except OSError:
                self.derrubar()
                return

    # ── entrada ──
    def ler_linha(self):
        """Retorna a próxima linha (str), ou None se a conexão caiu."""
        while b"\n" not in self.buffer:
            if len(self.buffer) > MAX_LINHA * 4:      # linha gigante: trunca
                self.buffer = self.buffer[:MAX_LINHA * 4]
            dados = self.sock.recv(1024)
            if not dados:
                return None
            self.buffer += dados
        linha, self.buffer = self.buffer.split(b"\n", 1)
        return limpar_entrada(linha)

    def antiflood(self):
        """True se o usuário passou do limite de linhas por janela de tempo."""
        agora = time.time()
        while self.historico and agora - self.historico[0] > FLOOD_JANELA:
            self.historico.popleft()
        if len(self.historico) >= FLOOD_MAX:
            return True
        self.historico.append(agora)
        return False

    # ── encerramento ──
    def derrubar(self):
        """Encerra imediatamente (acorda a thread de leitura)."""
        self.ativo = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def fechar(self):
        """Envia o que estiver pendente e fecha o socket."""
        self.ativo = False
        try:
            self.fila.put(None, timeout=1)
        except queue.Full:
            pass
        self.escritor.join(timeout=3)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

# ═════════════════════════════════ SERVIDOR ═════════════════════════════════


class Servidor:
    def __init__(self, host, porta, nome, arquivo_banner):
        self.host = host
        self.porta = porta
        self.nome = nome
        self.arquivo_banner = arquivo_banner
        self.clientes = {}                # nick.lower() -> Cliente
        self.lock = threading.RLock()
        self.conexoes = 0
        self.iniciado_em = time.time()
        self.total_conexoes = 0
        self.total_mensagens = 0
        self.pico_usuarios = 0
        self.sock = None
        self.comandos = {
            "who": self.cmd_who,
            "nick": self.cmd_nick,
            "ip": self.cmd_ip,
            "color": self.cmd_color, "cor": self.cmd_color,
            "stats": self.cmd_stats,
            "help": self.cmd_ajuda, "ajuda": self.cmd_ajuda,
            "quit": self.cmd_sair, "sair": self.cmd_sair,
        }

    # ── ciclo de vida ──
    def iniciar(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind((self.host, self.porta))
        except OSError as e:
            log(f"{VERM}Não foi possível abrir {self.host}:{self.porta} — {e}{RESET}")
            sys.exit(1)
        self.sock.listen(32)
        log(f"{VERDE}{NEGRITO}{self.nome}{RESET} ouvindo em {CIANO}{self.host}:{self.porta}{RESET}"
            f"  (Ctrl+C para encerrar)")
        try:
            while True:
                conn, endereco = self.sock.accept()
                threading.Thread(target=self.tratar_conexao, args=(conn, endereco),
                                 daemon=True, name=f"leitor-{endereco[0]}:{endereco[1]}").start()
        except KeyboardInterrupt:
            log("Encerrando o servidor...")
        finally:
            self.desligar()

    def desligar(self):
        with self.lock:
            todos = list(self.clientes.values())
            self.clientes.clear()
        for c in todos:
            c.enviar(msg_sistema(f"{VERM}O servidor está sendo desligado. Até logo!{RESET}"))
            c.fechar()
        if self.sock:
            self.sock.close()
        log("Servidor encerrado.")

    # ── conexão ──
    def tratar_conexao(self, conn, endereco):
        with self.lock:
            lotado = self.conexoes >= MAX_CONEXOES
            if not lotado:
                self.conexoes += 1
        cli = Cliente(conn, endereco)
        if lotado:
            cli.enviar(msg_erro("Servidor lotado. Tente novamente mais tarde."))
            cli.fechar()
            log(f"Conexão recusada (lotado): {endereco[0]}")
            return

        log(f"Nova conexão de {endereco[0]}:{endereco[1]}")
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            cli.enviar(self.montar_banner())
            if self.registrar(cli):
                self.loop_mensagens(cli)
        except OSError:          # inclui timeout e conexão resetada
            pass
        finally:
            self.desconectar(cli)
            with self.lock:
                self.conexoes -= 1

    def montar_banner(self):
        texto = _ler(self.arquivo_banner) if self.arquivo_banner else None
        if texto is None:
            texto = BANNER_PADRAO
        with self.lock:
            online = len(self.clientes)
        valores = {
            "servidor": self.nome,
            "online": str(online),
            "data": datetime.now().strftime("%d/%m/%Y"),
            "hora": hora(),
            "porta": str(self.porta),
            "uptime": duracao(time.time() - self.iniciado_em),
        }

        def substituir(m):
            chave = m.group(1).lower()
            if chave in ESTILOS_BANNER:
                return ESTILOS_BANNER[chave]
            return valores.get(chave, m.group(0))   # chaves desconhecidas ficam como estão

        texto = TAG_RE.sub(substituir, texto)
        return texto.replace("\r\n", "\n").rstrip("\n").replace("\n", "\r\n") + RESET + "\r\n"

    def registrar(self, cli):
        cli.sock.settimeout(TIMEOUT_REGISTRO)
        for _ in range(TENTATIVAS_NICK):
            cli.enviar(f"{CIANO}{NEGRITO}» Escolha um apelido:{RESET} ", nova_linha=False)
            try:
                nick = cli.ler_linha()
            except socket.timeout:
                cli.enviar("\r\n" + msg_erro("Tempo esgotado para informar o apelido. Até logo!"))
                return False
            if nick is None:
                return False
            problema = validar_nick(nick)
            if not problema:
                with self.lock:
                    if nick.lower() in self.clientes:
                        problema = f"O apelido '{nick}' já está em uso. Escolha outro."
                    else:
                        cli.nick = nick
                        self.clientes[nick.lower()] = cli
                        self.total_conexoes += 1
                        self.pico_usuarios = max(self.pico_usuarios, len(self.clientes))
                        nomes = sorted(self.clientes.values(), key=lambda c: c.nick.lower())
            if problema:
                cli.enviar(msg_erro(problema))
                continue
            break
        else:
            cli.enviar(msg_erro("Muitas tentativas inválidas. Conexão encerrada."))
            return False

        cli.sock.settimeout(None)
        lista = ", ".join(c.nick_colorido for c in nomes)
        cli.enviar("")
        cli.enviar(msg_ok(f"Bem-vindo(a), {cli.nick_colorido}!"))
        cli.enviar(msg_info(f"Online agora ({len(nomes)}): {lista}"))
        cli.enviar(msg_info(f"Digite sua mensagem e aperte Enter. "
                            f"Use {NEGRITO}/ajuda{RESET} para ver os comandos."))
        cli.enviar("")
        self.broadcast(msg_entrada(f"{cli.nick_colorido} entrou no chat"), exceto=cli)
        log(f"{cli.ident} entrou como '{cli.nick}'")
        return True

    def loop_mensagens(self, cli):
        while cli.ativo:
            linha = cli.ler_linha()
            if linha is None:
                break
            if not linha:
                continue
            cli.ultima_atividade = time.time()
            if cli.antiflood():
                cli.enviar(msg_aviso("Calma! Você está enviando mensagens rápido demais."))
                continue
            if linha.startswith("//"):          # "//texto" envia uma mensagem que começa com /
                self.mensagem_chat(cli, linha[1:])
            elif linha.startswith("/"):
                self.executar_comando(cli, linha)
            else:
                self.mensagem_chat(cli, linha)

    def desconectar(self, cli):
        removido = False
        with self.lock:
            if cli.nick and self.clientes.get(cli.nick.lower()) is cli:
                del self.clientes[cli.nick.lower()]
                removido = True
        cli.fechar()
        if removido:
            if cli.saiu:
                extra = f" {CINZA}({cli.motivo_saida}){RESET}" if cli.motivo_saida else ""
                self.broadcast(msg_saida(f"{cli.nick_colorido} saiu do chat{extra}"))
            else:
                self.broadcast(msg_saida(f"{cli.nick_colorido} desconectou {CINZA}(conexão perdida){RESET}"))
            log(f"{cli.ident} saiu")
        else:
            log(f"Conexão encerrada: {cli.ip}:{cli.porta}")

    # ── mensagens ──
    def broadcast(self, texto, exceto=None):
        with self.lock:
            destinos = [c for c in self.clientes.values() if c is not exceto]
        for c in destinos:
            c.enviar(texto)

    def mensagem_chat(self, cli, texto):
        with self.lock:
            self.total_mensagens += 1
        msg = f"{carimbo()} {cli.nick_colorido}{CINZA}:{RESET} {texto}"
        if ECO_FORMATADO:
            cli.enviar(APAGAR_LINHA_ANTERIOR + msg)
        self.broadcast(msg, exceto=cli)

    # ── comandos ──
    def executar_comando(self, cli, linha):
        partes = linha[1:].split(maxsplit=1)
        if not partes:
            cli.enviar(msg_erro("Comando vazio. Digite /ajuda para ver os comandos."))
            return
        nome = partes[0].lower()
        arg = partes[1].strip() if len(partes) > 1 else ""
        funcao = self.comandos.get(nome)
        if funcao is None:
            cli.enviar(msg_erro(f"Comando desconhecido: /{nome[:20]}. Digite /ajuda."))
            return
        funcao(cli, arg)

    def cmd_ajuda(self, cli, arg):
        cmds = [
            ("/who", "", "lista os usuários conectados"),
            ("/nick", "<apelido>", "troca o seu apelido"),
            ("/ip", "<usuário>", "mostra o IP de um usuário"),
            ("/color", "<cor>", "muda a cor do seu apelido"),
            ("/stats", "", "estatísticas da VPS e do servidor"),
            ("/ajuda", "", "mostra esta ajuda"),
            ("/sair", "[mensagem]", "desconecta do chat"),
        ]
        linhas = [f"{CIANO}{NEGRITO}{c:<7}{RESET} {AMAR}{a:<11}{RESET} {CINZA}{d}{RESET}"
                  for c, a, d in cmds]
        linhas += ["", f"{CINZA}Dica: comece com // para enviar uma mensagem que começa com /{RESET}"]
        cli.enviar(caixa("COMANDOS DISPONÍVEIS", linhas))

    def cmd_who(self, cli, arg):
        with self.lock:
            lista = sorted(self.clientes.values(), key=lambda c: c.nick.lower())
        agora = time.time()
        larg = max([len("APELIDO")] + [len(c.nick) + (7 if c is cli else 0) for c in lista])
        linhas = [f"{CINZA}  {'APELIDO'.ljust(larg)}   {'ONLINE HÁ':<10} INATIVO{RESET}"]
        for c in lista:
            nome = c.nick_colorido + (f" {CINZA}(você){RESET}" if c is cli else "")
            linhas.append(f"{CORES[c.cor]}●{RESET} {ljust_visivel(nome, larg)}   "
                          f"{duracao(agora - c.conectado_em):<10} "
                          f"{duracao(agora - c.ultima_atividade)}")
        cli.enviar(caixa(f"USUÁRIOS ONLINE · {len(lista)}", linhas))

    def cmd_nick(self, cli, arg):
        novo = arg.strip()
        if not novo:
            cli.enviar(msg_erro("Uso: /nick <novo_apelido>"))
            return
        if novo == cli.nick:
            cli.enviar(msg_aviso("Esse já é o seu apelido."))
            return
        problema = validar_nick(novo)
        if problema:
            cli.enviar(msg_erro(problema))
            return
        with self.lock:
            dono = self.clientes.get(novo.lower())
            if dono is not None and dono is not cli:
                cli.enviar(msg_erro(f"O apelido '{novo}' já está em uso."))
                return
            antigo, antigo_colorido = cli.nick, cli.nick_colorido
            del self.clientes[cli.nick.lower()]
            cli.nick = novo
            self.clientes[novo.lower()] = cli
        self.broadcast(msg_sistema(f"{antigo_colorido} agora é conhecido(a) como {cli.nick_colorido}"))
        log(f"{cli.ip}: '{antigo}' -> '{novo}'")

    def cmd_ip(self, cli, arg):
        nome = arg.strip()
        if not nome or nome.lower() == cli.nick.lower():
            alvo = cli
        else:
            if IP_SOMENTE_PROPRIO:
                cli.enviar(msg_erro("Neste servidor o /ip só mostra o seu próprio IP."))
                return
            with self.lock:
                alvo = self.clientes.get(nome.lower())
            if alvo is None:
                cli.enviar(msg_erro(f"Usuário '{nome}' não encontrado. Use /who para ver quem está online."))
                return
        desde = datetime.fromtimestamp(alvo.conectado_em).strftime("%H:%M")
        dono = "Seu IP" if alvo is cli else f"IP de {alvo.nick_colorido}"
        cli.enviar(msg_info(f"{dono}: {NEGRITO}{BRANCO}{alvo.ip}{RESET} "
                            f"{CINZA}(porta {alvo.porta} · conectado desde {desde}){RESET}"))

    def cmd_color(self, cli, arg):
        amostras = "  ".join(f"{CORES[c]}{NEGRITO}{c}{RESET}" for c in CORES)
        escolha = arg.strip().lower()
        if not escolha:
            cli.enviar(msg_info(f"Uso: /color <cor>   Cores: {amostras}"))
            return
        escolha = APELIDOS_COR.get(escolha, escolha)
        if escolha not in CORES:
            cli.enviar(msg_erro(f"Cor inválida: '{arg[:20]}'."))
            cli.enviar(msg_info(f"Cores disponíveis: {amostras}"))
            return
        cli.cor = escolha
        cli.enviar(msg_ok(f"Cor alterada! Agora você aparece assim: {cli.nick_colorido}"))

    def cmd_stats(self, cli, arg):
        cli.enviar(msg_info(f"{CINZA}Coletando estatísticas...{RESET}"))
        cpu = uso_cpu()
        mem, swp, rede = memoria(), swap(), trafego_rede()
        carga, up, procs, rss = carga_media(), uptime_sistema(), total_processos(), rss_processo()
        try:
            disco = shutil.disk_usage("/")
        except OSError:
            disco = None
        with self.lock:
            online, pico = len(self.clientes), self.pico_usuarios
            total_con, total_msg = self.total_conexoes, self.total_mensagens

        nd = f"{CINZA}n/d{RESET}"

        def r(rotulo):
            return f"{CINZA}{rotulo:<13}{RESET}"

        def uso(par):
            if not par or not par[1]:
                return nd
            usado, total = par
            return f"{barra(100 * usado / total)} {CINZA}{fmt_bytes(usado)} / {fmt_bytes(total)}{RESET}"

        L = [f"{AMAR}{NEGRITO}SISTEMA{RESET}",
             r("Host") + socket.gethostname(),
             r("SO") + f"{nome_distro()} {CINZA}(kernel {platform.release()}){RESET}",
             r("CPU") + f"{modelo_cpu()[:40]} {CINZA}· {os.cpu_count() or '?'} núcleo(s){RESET}",
             r("Uptime") + (duracao(up) if up is not None else nd),
             r("Carga média") + (f"{'  '.join(num(x, 2) for x in carga)} {CINZA}(1 / 5 / 15 min){RESET}"
                                 if carga else nd),
             r("Uso de CPU") + (barra(cpu) if cpu is not None else nd),
             r("Memória") + uso(mem),
             r("Swap") + (uso(swp) if swp and swp[1] else f"{CINZA}sem swap{RESET}"),
             r("Disco (/)") + (uso((disco.used, disco.total)) if disco else nd),
             r("Rede") + (f"{VERDE}↓{RESET} {fmt_bytes(rede[0])}   {AZUL}↑{RESET} {fmt_bytes(rede[1])} "
                          f"{CINZA}(desde o boot){RESET}" if rede else nd),
             r("Processos") + (str(procs) if procs is not None else nd),
             "",
             f"{AMAR}{NEGRITO}SERVIDOR DE CHAT{RESET}",
             r("No ar há") + duracao(time.time() - self.iniciado_em),
             r("Usuários") + f"{NEGRITO}{online}{RESET} online {CINZA}(pico: {pico}){RESET}",
             r("Conexões") + f"{total_con} no total",
             r("Mensagens") + f"{total_msg} enviadas",
             r("Threads") + str(threading.active_count()),
             r("RAM usada") + (fmt_bytes(rss) if rss else nd),
             r("Python") + platform.python_version()]
        cli.enviar(caixa(f"ESTATÍSTICAS · {self.nome}", L))

    def cmd_sair(self, cli, arg):
        cli.saiu = True
        cli.motivo_saida = arg[:100]
        cli.enviar(msg_info(f"Até logo, {cli.nick_colorido}!"))
        cli.ativo = False   # encerra o loop; a fila de saída ainda é enviada

# ═══════════════════════════════════ MAIN ═══════════════════════════════════


def _sigterm(signum, frame):
    raise KeyboardInterrupt   # systemctl stop / kill -> desligamento limpo


def main():
    p = argparse.ArgumentParser(description="Servidor de chat estilo IRC com cores ANSI.")
    p.add_argument("--host", default=HOST_PADRAO, help=f"endereço (padrão: {HOST_PADRAO})")
    p.add_argument("--porta", "-p", type=int, default=PORTA_PADRAO, help=f"porta (padrão: {PORTA_PADRAO})")
    p.add_argument("--nome", default=NOME_PADRAO, help="nome exibido do servidor")
    p.add_argument("--banner", default=BANNER_ARQ_PADRAO, help="arquivo do banner (padrão: banner.txt)")
    args = p.parse_args()

    signal.signal(signal.SIGTERM, _sigterm)
    Servidor(args.host, args.porta, args.nome, args.banner).iniciar()


if __name__ == "__main__":
    main()
