"""
Monitor ao vivo de possíveis triplos-duplos na NBA (dados: API pública da ESPN).

Enquanto há jogos rolando, consulta o box score a cada minuto e avisa no Telegram
quando um jogador atinge o gatilho de rebotes + assistências do quarto atual.
Depois do alerta, segue o jogador até o fim do jogo (4º quarto e prorrogação incluídos) e,
se o triplo-duplo sair, responde ao alerta na hora, no meio do jogo mesmo.
Sem TELEGRAM_CHAT_ID, só imprime os alertas (modo simulação).

Uso: python monitor.py            # acompanha até os jogos acabarem
     python monitor.py --uma-vez  # uma passada e sai
"""
import html
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
GAMELOG = "https://site.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{}/gamelog"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
BRT = timezone(timedelta(hours=-3))

# quarto -> (soma mínima de REB+AST, mínimo de cada um)
REGRAS = {1: (5, 2), 2: (10, 4), 3: (14, 6)}

INTERVALO = 60                          # segundos entre consultas
ANTECEDENCIA = timedelta(minutes=35)    # espera um jogo que começa em breve
DURACAO_MAXIMA = 5 * 3600               # o Actions encerra o job em 6h
ESTADO = Path("estado.json")              # alertas enviados ("evento:atleta:quarto") e TDs ("td:evento:atleta")
MENSAGENS = Path("mensagens.json")        # "evento:atleta" → message_id do último alerta (para responder)

# posições no gamelog: MIN FG FG% 3PT 3P% FT FT% REB AST BLK STL PF TO PTS
LOG_REB, LOG_AST, LOG_BLK, LOG_STL, LOG_PTS = 7, 8, 9, 10, 13


def disparou(quarto: int, reb: int, ast: int) -> bool:
    if quarto not in REGRAS:
        return False
    soma, minimo = REGRAS[quarto]
    return reb + ast >= soma and min(reb, ast) >= minimo


def get(url: str) -> dict | None:
    for tentativa in range(3):
        try:
            r = httpx.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(2 * (tentativa + 1))
    print(f"ESPN sem resposta: {url}", flush=True)
    return None


def historico(atleta_id: str, antes_de: datetime) -> dict | None:
    """Triplos-duplos e médias nos últimos 10 jogos anteriores a este."""
    log = get(GAMELOG.format(atleta_id))
    if log is None:
        return None
    jogos = []
    for tipo in log.get("seasonTypes", []):
        if "Preseason" in (tipo.get("displayName") or ""):
            continue
        for cat in tipo.get("categories", []):
            for ev in cat.get("events", []):
                data = (log.get("events", {}).get(ev.get("eventId")) or {}).get("gameDate")
                s = ev.get("stats")
                if not data or not s:
                    continue
                quando = datetime.fromisoformat(data.replace("Z", "+00:00"))
                if quando >= antes_de - timedelta(hours=12):
                    continue
                try:
                    v = [int(s[i]) for i in (LOG_PTS, LOG_REB, LOG_AST, LOG_STL, LOG_BLK)]
                except (ValueError, IndexError):
                    continue
                jogos.append((quando, v))
    ultimos = [v for _, v in sorted(jogos, reverse=True)[:10]]
    if not ultimos:
        return None
    return {
        "jogos": len(ultimos),
        "td": sum(sum(x >= 10 for x in v) >= 3 for v in ultimos),
        "medias": [sum(v[i] for v in ultimos) / len(ultimos) for i in range(3)],
    }


def jogadores(resumo: dict):
    """(id, nome, sigla do time, estatísticas) de quem já entrou em quadra."""
    for time_ in resumo.get("boxscore", {}).get("players", []):
        sigla = time_["team"]["abbreviation"]
        for bloco in time_["statistics"]:
            for a in bloco["athletes"]:
                if not a.get("stats"):
                    continue
                v = dict(zip(bloco["keys"], a["stats"]))
                try:
                    stats = {k: int(v.get(k) or 0) for k in
                             ("minutes", "points", "rebounds", "assists", "steals", "blocks")}
                except ValueError:
                    continue
                yield a["athlete"]["id"], a["athlete"]["displayName"], sigla, stats


def triplo_duplo(s: dict) -> bool:
    return sum(s[k] >= 10 for k in ("points", "rebounds", "assists", "steals", "blocks")) >= 3


def placar_txt(evento: dict) -> str:
    lados = {c["homeAway"]: c for c in evento["competitions"][0]["competitors"]}
    fora, casa = lados["away"], lados["home"]
    return (f"{fora['team']['abbreviation']} {fora.get('score', '')} @ "
            f"{casa['team']['abbreviation']} {casa.get('score', '')}")


def mensagem_td(nome: str, evento: dict, s: dict) -> str:
    status = evento["status"]
    if status["type"]["state"] == "post":
        quando = "fim de jogo"
    else:
        per = status.get("period", 0)
        quando = (f"{per}º quarto" if per <= 4 else f"{per - 4}ª prorrogação") + f", {status.get('displayClock', '?')}"
    extras = "".join(f" · {s[k]} {r}" for k, r in (("steals", "rou"), ("blocks", "toc")) if s[k] >= 10)
    return "\n".join([
        "✅ <b>TRIPLO-DUPLO BATEU!</b>",
        f"<b>{html.escape(nome)}</b>: {s['points']} pts · {s['rebounds']} reb · {s['assists']} ast{extras}",
        f"{placar_txt(evento)} | {quando} | {s['minutes']} min",
    ])


def mensagem(nome: str, evento: dict, s: dict, quarto: int, hist: dict | None) -> str:
    comp = evento["competitions"][0]
    lados = {c["homeAway"]: c for c in comp["competitors"]}
    fora, casa = lados["away"], lados["home"]
    status = evento["status"]
    relogio = ("fim do quarto" if status["type"]["name"] in ("STATUS_END_PERIOD", "STATUS_HALFTIME")
               else f"{status.get('displayClock', '?')} no relógio")
    linhas = [
        f"🔥 <b>Alerta de triplo-duplo</b> (gatilho do {quarto}º quarto)",
        f"<b>{html.escape(nome)}</b>",
        f"{fora['team']['abbreviation']} {fora.get('score', '')} @ "
        f"{casa['team']['abbreviation']} {casa.get('score', '')}",
        f"{status['period']}º quarto, {relogio} | {s['minutes']} min em quadra",
        "",
        f"Pontos: <b>{s['points']}</b>   Rebotes: <b>{s['rebounds']}</b>   "
        f"Assistências: <b>{s['assists']}</b>",
        f"Roubos: {s['steals']}   Tocos: {s['blocks']}",
        "",
    ]
    if hist:
        pts, reb, ast = (f"{x:.1f}".replace(".", ",") for x in hist["medias"])
        linhas += [
            f"Triplos-duplos nos últimos {hist['jogos']} jogos: <b>{hist['td']}</b>",
            f"Médias: {pts} pts | {reb} reb | {ast} ast",
        ]
    else:
        linhas.append("Histórico indisponível")
    return "\n".join(linhas)


CHAT_MIGRADO: str | None = None     # id novo, se o grupo virar supergrupo durante a execução
AVISADOS: set[str] = set()          # problemas já avisados no privado nesta execução


def avisar_privado(chave: str, texto: str) -> None:
    """Avisa só você (chat privado com o bot), nunca o grupo. Uma vez por problema."""
    token, privado = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_PRIVATE_CHAT_ID")
    if not token or not privado or chave in AVISADOS:
        return
    AVISADOS.add(chave)
    try:
        httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                   json={"chat_id": privado, "text": f"⚠️ Monitor de triplo-duplo: {texto}"})
    except Exception as e:
        print(f"Falha no aviso privado: {type(e).__name__}", flush=True)


def enviar(texto: str, silencioso: bool, responder: int | None = None) -> int | None:
    """message_id enviado (0 na simulação) ou None se falhou."""
    global CHAT_MIGRADO
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print(f"--- SIMULAÇÃO ({'sem som' if silencioso else 'com som'}) ---\n{texto}\n", flush=True)
        return 0
    corpo = {"chat_id": CHAT_MIGRADO or chat, "text": texto, "parse_mode": "HTML", "disable_notification": silencioso}
    if responder:   # se o alerta original sumiu, manda assim mesmo
        corpo["reply_parameters"] = {"message_id": responder, "allow_sending_without_reply": True}
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20, json=corpo)
        if r.status_code == 200:
            return r.json()["result"]["message_id"]
        info = r.json()
        novo = (info.get("parameters") or {}).get("migrate_to_chat_id")
        if novo and not CHAT_MIGRADO:   # grupo virou supergrupo: usa o id novo e avisa
            CHAT_MIGRADO = str(novo)
            print(f"ATENÇÃO: grupo migrou para {novo}. Atualize o secret TELEGRAM_CHAT_ID.", flush=True)
            avisar_privado("migracao", f"o grupo virou supergrupo. Atualize o secret "
                                       f"TELEGRAM_CHAT_ID para {novo}.")
            return enviar(texto, silencioso, responder)
        motivo = info.get("description")
        print(f"Telegram recusou: {r.status_code} {motivo}", flush=True)
        avisar_privado("recusa", f"o Telegram recusou o alerta ({r.status_code}): {motivo}")
    except Exception as e:      # sem str(e): a URL contém o token e o log é público
        print(f"Falha ao enviar: {type(e).__name__}", flush=True)
    return None


def gravar(enviados: set[str], msgs: dict[str, int]) -> None:
    ESTADO.write_text(json.dumps(sorted(enviados)))
    MENSAGENS.write_text(json.dumps(msgs, indent=0, sort_keys=True))


def alertados(enviados: set[str], ev_id: str) -> set[str]:
    """Atletas com alerta neste jogo e sem TD confirmado."""
    ids = {k.split(":")[1] for k in enviados if k.startswith(f"{ev_id}:")}
    return {a for a in ids if f"td:{ev_id}:{a}" not in enviados}


def passada(enviados: set[str], msgs: dict[str, int]) -> bool:
    """Olha os jogos uma vez. Retorna False quando não há mais o que acompanhar."""
    placar = get(f"{ESPN}/scoreboard")
    if placar is None:
        return True
    agora = datetime.now(timezone.utc)
    ativo = False
    for ev in placar.get("events", []):
        estado = ev["status"]["type"]["state"]       # pre | in | post
        if estado == "pre":
            inicio = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
            ativo |= inicio - agora <= ANTECEDENCIA
        seguir = alertados(enviados, ev["id"])
        # jogo encerrado: uma última olhada nos alertados (TD que saiu no fim, entre duas passadas)
        if estado == "post" and seguir and f"fim:{ev['id']}" not in enviados:
            resumo = get(f"{ESPN}/summary?event={ev['id']}")
            if resumo is not None:
                confirmar_td(ev, resumo, seguir, enviados, msgs)
                enviados.add(f"fim:{ev['id']}")
                gravar(enviados, msgs)
            continue
        if estado != "in":
            continue
        ativo = True
        quarto = ev["status"]["period"]
        if quarto not in REGRAS and not seguir:
            continue
        resumo = get(f"{ESPN}/summary?event={ev['id']}")
        if resumo is None:
            continue
        if quarto in REGRAS:
            for aid, nome, _sigla, s in jogadores(resumo):
                chave = f"{ev['id']}:{aid}:{quarto}"
                if chave in enviados or not disparou(quarto, s["rebounds"], s["assists"]):
                    continue
                inicio = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                texto = mensagem(nome, ev, s, quarto, historico(aid, inicio))
                mid = enviar(texto, silencioso=quarto == 1)
                if mid is not None:                       # falhou: tenta na próxima
                    enviados.add(chave)
                    if mid:
                        msgs[f"{ev['id']}:{aid}"] = mid
                    gravar(enviados, msgs)
                    print(f"Alerta: {nome} (Q{quarto})", flush=True)
        confirmar_td(ev, resumo, alertados(enviados, ev["id"]), enviados, msgs)
    return ativo


def confirmar_td(ev: dict, resumo: dict, seguir: set[str], enviados: set[str], msgs: dict[str, int]) -> None:
    """Responde ao alerta de quem já fechou o triplo-duplo (uma vez por jogador e jogo)."""
    if not seguir:
        return
    for aid, nome, _sigla, s in jogadores(resumo):
        if aid not in seguir or not triplo_duplo(s):
            continue
        mid = enviar(mensagem_td(nome, ev, s), silencioso=False, responder=msgs.get(f"{ev['id']}:{aid}"))
        if mid is not None:
            enviados.add(f"td:{ev['id']}:{aid}")
            gravar(enviados, msgs)
            print(f"Triplo-duplo: {nome}", flush=True)


def main() -> None:
    try:
        enviados = set(json.loads(ESTADO.read_text()))
    except Exception:
        enviados = set()
    try:
        msgs = json.loads(MENSAGENS.read_text())
    except Exception:
        msgs = {}
    fim = time.time() + DURACAO_MAXIMA
    while passada(enviados, msgs) and "--uma-vez" not in sys.argv and time.time() < fim:
        time.sleep(INTERVALO)
    print("Encerrado.", flush=True)


if __name__ == "__main__":
    main()
