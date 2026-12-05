from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote
from urllib.request import urlopen, Request
import json
import time

# Cache simples em memória (válido enquanto a instância serverless estiver ativa)
CACHE = {}
CACHE_TTL = 900  # 15 minutos em segundos


def fetch_json(url):
    req = Request(url, headers={"User-Agent": "TempoCertoApp/1.0"})
    with urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def buscar_coordenadas(cidade):
    url = (
        f"https://geocoding-api.open-meteo.com/v1/search"
        f"?name={quote(cidade)}&count=1&language=pt&format=json"
    )
    dados = fetch_json(url)
    resultados = dados.get("results")
    if not resultados:
        return None
    local = resultados[0]
    return {
        "nome": local.get("name"),
        "estado": local.get("admin1", ""),
        "pais": local.get("country", ""),
        "lat": local.get("latitude"),
        "lon": local.get("longitude"),
    }


def calcular_logistica(hourly):
    """Analisa as próximas 6 horas para motoboys e entregas."""
    chuvas_mm = hourly["precipitation"][:6]
    probs = hourly["precipitation_probability"][:6]
    rajadas = hourly["wind_gusts_10m"][:6]
    temps = hourly["temperature_2m"][:6]
    horas = hourly["time"][:6]

    max_chuva = max(chuvas_mm)
    max_prob = max(probs)
    max_vento = max(rajadas)

    # 1. Semáforo de Pista
    if max_chuva >= 5.0 or max_vento >= 50.0:
        status = "VERMELHO"
        titulo = "ALERTA DE PISTA & VENTO"
        resumo = (
            f"Chuva forte ({max_chuva:.1f} mm/h) ou rajadas de {max_vento:.0f} km/h "
            "nas próximas 6h. Risco elevado de alagamento e perda de aderência."
        )
    elif max_chuva >= 0.3 or max_prob >= 45 or max_vento >= 35.0:
        status = "AMARELO"
        titulo = "PISTA ÚMIDA / ATENÇÃO"
        resumo = (
            f"Chance de chuva ({max_prob}%) com até {max_chuva:.1f} mm/h. "
            "Redobre o cuidado na frenagem e leve capa impermeável."
        )
    else:
        status = "VERDE"
        titulo = "PISTA SECA & LIVRE"
        resumo = (
            f"Sem previsão de chuva relevante nas próximas 6h. "
            f"Ventos estáveis de até {max_vento:.0f} km/h."
        )

    # 2. Termômetro de Demanda em Apps
    if 0.5 <= max_chuva <= 6.0 or max_prob >= 50:
        demanda = "ALTA"
        demanda_texto = "Chuva leve/moderada costuma elevar chamados e taxas dinâmicas."
    elif max_chuva > 6.0:
        demanda = "PICO EXTREMO"
        demanda_texto = "Muita demanda, mas avalie pontos de alagamento antes de aceitar."
    else:
        demanda = "NORMAL"
        demanda_texto = "Fluxo padrão de pedidos para o horário."

    # 3. Gatilho de Afiliado Contextual
    afiliado_categoria = "chuva" if (max_chuva >= 0.3 or max_prob >= 40) else "padrao"

    timeline = []
    for i in range(6):
        timeline.append({
            "hora": horas[i].split("T")[1],
            "temp": round(temps[i]),
            "chuva_mm": chuvas_mm[i],
            "prob_chuva": probs[i],
            "vento_kmh": round(rajadas[i]),
        })

    return {
        "semaforo": status,
        "titulo": titulo,
        "resumo": resumo,
        "demanda": demanda,
        "demanda_texto": demanda_texto,
        "afiliado_categoria": afiliado_categoria,
        "timeline_6h": timeline,
    }


def calcular_eventos(hourly):
    """Agrupa os próximos 3 dias em turnos (Manhã, Tarde, Noite) para eventos."""
    dias = []
    # Cada dia tem 24 horas no array hourly
    for dia_idx in range(3):
        offset = dia_idx * 24
        data_str = hourly["time"][offset].split("T")[0]

        turnos_config = [
            ("Manhã", 8, 12),
            ("Tarde", 12, 18),
            ("Noite", 18, 23),
        ]

        turnos_resultado = []
        maior_prob_dia = 0
        maior_temp_dia = -99

        for nome_turno, inicio, fim in turnos_config:
            s = offset + inicio
            e = offset + fim
            prob = max(hourly["precipitation_probability"][s:e])
            chuva = sum(hourly["precipitation"][s:e])
            sensacao = max(hourly["apparent_temperature"][s:e])
            vento = max(hourly["wind_gusts_10m"][s:e])
            uv = max(hourly["uv_index"][s:e])

            maior_prob_dia = max(maior_prob_dia, prob)
            maior_temp_dia = max(maior_temp_dia, sensacao)

            if prob >= 60 or chuva >= 3.0 or vento >= 45:
                risco = "ALTO"
                dica = "Plano B obrigatório: garanta tenda ou espaço coberto."
            elif prob >= 30 or chuva >= 0.5:
                risco = "MODERADO"
                dica = "Leve cobertura de apoio; há chance de pancadas rápidas."
            else:
                risco = "BAIXO"
                dica = "Tempo firme ideal para atividades ao ar livre."

            turnos_resultado.append({
                "turno": nome_turno,
                "risco": risco,
                "dica": dica,
                "prob_chuva": prob,
                "chuva_total_mm": round(chuva, 1),
                "sensacao_termica": round(sensacao),
                "vento_kmh": round(vento),
                "uv_max": round(uv, 1),
            })

        afiliado_categoria = (
            "tenda_chuva" if maior_prob_dia >= 40
            else ("calor_cooler" if maior_temp_dia >= 29 else "geral_evento")
        )

        dias.append({
            "data": data_str,
            "maior_prob_chuva": maior_prob_dia,
            "sensacao_max": round(maior_temp_dia),
            "afiliado_categoria": afiliado_categoria,
            "turnos": turnos_resultado,
        })

    return dias


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed_url = urlparse(self.path)
        params = parse_qs(parsed_url.query)

        cidade = params.get("cidade", ["Diadema"])[0].strip()
        cache_key = cidade.lower()

        now = time.time()
        if cache_key in CACHE and (now - CACHE[cache_key]["ts"] < CACHE_TTL):
            self._send_json(200, CACHE[cache_key]["data"])
            return

        try:
            local = buscar_coordenadas(cidade)
            if not local:
                self._send_json(404, {"erro": f"Cidade '{cidade}' não encontrada."})
                return

            meteo_url = (
                f"https://api.open-meteo.com/v1/forecast"
                f"?latitude={local['lat']}&longitude={local['lon']}"
                f"&hourly=temperature_2m,apparent_temperature,precipitation_probability,"
                f"precipitation,wind_gusts_10m,uv_index"
                f"&timezone=America%2FSao_Paulo&forecast_days=3"
            )
            dados_clima = fetch_json(meteo_url)
            hourly = dados_clima["hourly"]

            resposta = {
                "local": local,
                "atualizado_em": int(now),
                "logistica": calcular_logistica(hourly),
                "eventos": calcular_eventos(hourly),
            }

            CACHE[cache_key] = {"ts": now, "data": resposta}
            self._send_json(200, resposta)

        except Exception as e:
            self._send_json(500, {"erro": "Falha ao consultar serviço meteorológico.", "detalhe": str(e)})

    def _send_json(self, status_code, payload):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))