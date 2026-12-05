from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote
from urllib.request import urlopen, Request
from datetime import datetime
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
        f"?name={quote(cidade)}&count=10&language=pt&format=json"
    )
    dados = fetch_json(url)
    resultados = dados.get("results") or []
    if not resultados:
        return None

    # Prioriza resultados do Brasil quando o termo não cita explicitamente outro país
    termo_lower = cidade.strip().lower()
    brasil_matches = [
        r for r in resultados if (r.get("country_code") or "").upper() == "BR"
    ]

    if brasil_matches:
        exatos_br = [
            r for r in brasil_matches if (r.get("name") or "").lower() == termo_lower
        ]
        local = exatos_br[0] if exatos_br else brasil_matches[0]
    else:
        local = resultados[0]

    return {
        "nome": local.get("name"),
        "estado": local.get("admin1", ""),
        "pais": local.get("country", ""),
        "lat": local.get("latitude"),
        "lon": local.get("longitude"),
    }


def indice_hora_atual(horas, utc_offset_seconds=0):
    """Encontra o primeiro índice horário igual ou posterior ao horário local atual."""
    if not horas:
        return 0

    # Usa o horário atual deslocado pelo fuso da resposta do Open-Meteo
    agora_local = datetime.utcfromtimestamp(time.time() + int(utc_offset_seconds or 0))
    chave_hora_atual = agora_local.strftime("%Y-%m-%dT%H:00")

    for idx, h in enumerate(horas):
        if h >= chave_hora_atual:
            return idx

    return max(0, len(horas) - 6)


def calcular_logistica(hourly, utc_offset_seconds=0):
    """Analisa as próximas 6 horas a partir da hora local atual."""
    horas_all = hourly["time"]
    start = indice_hora_atual(horas_all, utc_offset_seconds)
    end = start + 6

    chuvas_mm = hourly["precipitation"][start:end]
    probs = hourly["precipitation_probability"][start:end]
    rajadas = hourly["wind_gusts_10m"][start:end]
    temps = hourly["temperature_2m"][start:end]
    horas = horas_all[start:end]

    if not horas:
        chuvas_mm = hourly["precipitation"][:6]
        probs = hourly["precipitation_probability"][:6]
        rajadas = hourly["wind_gusts_10m"][:6]
        temps = hourly["temperature_2m"][:6]
        horas = horas_all[:6]

    max_chuva = max(chuvas_mm)
    max_prob = max(probs)
    max_vento = max(rajadas)
    min_temp = round(min(temps))
    max_temp = round(max(temps))

    # 1. Semáforo de Pista com leitura exata da janela
    if max_chuva >= 5.0 or max_vento >= 50.0:
        status = "VERMELHO"
        titulo = "ALERTA DE PISTA & VENTO"
        resumo = (
            f"Pico de chuva de {max_chuva:.1f} mm/h ({max_prob}%) ou rajadas de "
            f"{max_vento:.0f} km/h nas próximas horas. Risco elevado de pista escorregadia e alagamento."
        )
    elif max_chuva >= 0.3 or max_prob >= 45 or max_vento >= 35.0:
        status = "AMARELO"
        titulo = "PISTA ÚMIDA / ATENÇÃO"
        resumo = (
            f"Probabilidade de chuva de até {max_prob}% ({max_chuva:.1f} mm/h) "
            f"e rajadas de até {max_vento:.0f} km/h. Leve capa e redobre atenção na frenagem."
        )
    else:
        status = "VERDE"
        titulo = "PISTA SECA & LIVRE"
        resumo = (
            f"Sem chuva relevante na janela (máx. {max_prob}%, {max_chuva:.1f} mm/h), "
            f"rajadas até {max_vento:.0f} km/h e variação de {min_temp}°C a {max_temp}°C."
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
    for i in range(len(horas)):
        timeline.append({
            "hora": horas[i].split("T")[1],
            "temp": round(temps[i]),
            "chuva_mm": round(chuvas_mm[i], 1),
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
    total_horas = len(hourly["time"])
    num_dias = min(3, max(1, total_horas // 24))

    for dia_idx in range(num_dias):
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
            e = min(offset + fim, total_horas)
            if s >= e:
                continue

            prob = max(hourly["precipitation_probability"][s:e])
            chuva = sum(hourly["precipitation"][s:e])
            sensacao = max(hourly["apparent_temperature"][s:e])
            vento = max(hourly["wind_gusts_10m"][s:e])
            uv = max(hourly["uv_index"][s:e])

            maior_prob_dia = max(maior_prob_dia, prob)
            maior_temp_dia = max(maior_temp_dia, sensacao)

            if prob >= 60 or chuva >= 3.0 or vento >= 45:
                risco = "ALTO"
                dica = (
                    f"Plano B obrigatório: chuva até {prob}% ({chuva:.1f} mm) "
                    f"ou rajadas de {vento:.0f} km/h."
                )
            elif prob >= 30 or chuva >= 0.5:
                risco = "MODERADO"
                dica = (
                    f"Leve cobertura de apoio: chance de chuva de {prob}% "
                    f"({chuva:.1f} mm) no turno."
                )
            else:
                risco = "BAIXO"
                dica = (
                    f"Tempo firme para área externa: chuva máx. {prob}% "
                    f"e ventos até {vento:.0f} km/h."
                )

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
            "sensacao_max": round(maior_temp_dia) if maior_temp_dia > -99 else 0,
            "afiliado_categoria": afiliado_categoria,
            "turnos": turnos_resultado,
        })

    return dias


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed_url = urlparse(self.path)
        params = parse_qs(parsed_url.query)

        cidade = params.get("cidade", ["Diadema"])[0].strip()
        if not cidade:
            cidade = "Diadema"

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
                f"&timezone=auto&forecast_days=3"
            )
            dados_clima = fetch_json(meteo_url)
            hourly = dados_clima["hourly"]
            utc_offset = dados_clima.get("utc_offset_seconds", 0)

            resposta = {
                "local": local,
                "atualizado_em": int(now),
                "logistica": calcular_logistica(hourly, utc_offset),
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