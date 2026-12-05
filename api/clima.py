from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote
from urllib.request import urlopen, Request
from datetime import datetime
import json
import math
import time

# Cache simples em memória (válido enquanto a instância serverless estiver ativa)
CACHE = {}
CACHE_TTL = 900  # 15 minutos em segundos


def fetch_json(url):
    req = Request(url, headers={"User-Agent": "TempoCertoApp/1.0"})
    with urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def formatar_local(item):
    return {
        "nome": item.get("name"),
        "estado": item.get("admin1", ""),
        "pais": item.get("country", ""),
        "lat": item.get("latitude"),
        "lon": item.get("longitude"),
    }


def buscar_sugestoes_cidades(cidade, limite=6):
    url = (
        f"https://geocoding-api.open-meteo.com/v1/search"
        f"?name={quote(cidade)}&count=12&language=pt&format=json"
    )
    dados = fetch_json(url)
    resultados = dados.get("results") or []
    if not resultados:
        return []

    termo_lower = cidade.strip().lower()
    brasil_matches = [
        r for r in resultados if (r.get("country_code") or "").upper() == "BR"
    ]
    outros_matches = [
        r for r in resultados if (r.get("country_code") or "").upper() != "BR"
    ]

    if brasil_matches:
        exatos_br = [
            r for r in brasil_matches if (r.get("name") or "").lower() == termo_lower
        ]
        parciais_br = [
            r for r in brasil_matches if (r.get("name") or "").lower() != termo_lower
        ]
        ordenados = exatos_br + parciais_br + outros_matches
    else:
        ordenados = resultados

    sugestoes = []
    vistos = set()
    for item in ordenados:
        loc = formatar_local(item)
        chave = (loc["nome"], loc["estado"], loc["pais"])
        if not loc["nome"] or chave in vistos:
            continue
        vistos.add(chave)
        sugestoes.append(loc)
        if len(sugestoes) >= limite:
            break

    return sugestoes


def buscar_coordenadas(cidade):
    sugestoes = buscar_sugestoes_cidades(cidade, limite=1)
    return sugestoes[0] if sugestoes else None


def distancia_km(lat1, lon1, lat2, lon2):
    raio_terra = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    )
    return 2 * raio_terra * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def buscar_cidade_por_coords(lat, lon):
    cidades_base = [
        ("Diadema", "São Paulo", "Brasil", -23.6861, -46.6208),
        ("São Bernardo do Campo", "São Paulo", "Brasil", -23.6939, -46.5650),
        ("Santo André", "São Paulo", "Brasil", -23.6639, -46.5383),
        ("São Paulo", "São Paulo", "Brasil", -23.5505, -46.6333),
        ("Guarulhos", "São Paulo", "Brasil", -23.4543, -46.5337),
        ("Osasco", "São Paulo", "Brasil", -23.5325, -46.7917),
        ("Campinas", "São Paulo", "Brasil", -22.9099, -47.0626),
        ("Santos", "São Paulo", "Brasil", -23.9608, -46.3336),
        ("Rio de Janeiro", "Rio de Janeiro", "Brasil", -22.9068, -43.1729),
        ("Rio Grande", "Rio Grande do Sul", "Brasil", -32.0350, -52.0986),
        ("Belo Horizonte", "Minas Gerais", "Brasil", -19.9167, -43.9345),
        ("Curitiba", "Paraná", "Brasil", -25.4284, -49.2733),
    ]
    mais_proxima = min(
        cidades_base,
        key=lambda c: distancia_km(lat, lon, c[3], c[4]),
    )
    dist = distancia_km(lat, lon, mais_proxima[3], mais_proxima[4])
    if dist <= 45.0:
        return {
            "nome": mais_proxima[0],
            "estado": mais_proxima[1],
            "pais": mais_proxima[2],
            "lat": round(lat, 4),
            "lon": round(lon, 4),
        }

    return {
        "nome": "Localização atual",
        "estado": "",
        "pais": "",
        "lat": round(lat, 4),
        "lon": round(lon, 4),
    }


def hora_local_atual(utc_offset_seconds=0):
    return datetime.utcfromtimestamp(time.time() + int(utc_offset_seconds or 0))


def indice_hora_atual(horas, agora_local):
    if not horas:
        return 0
    chave_hora_atual = agora_local.strftime("%Y-%m-%dT%H:00")
    for idx, h in enumerate(horas):
        if h >= chave_hora_atual:
            return idx
    return max(0, len(horas) - 6)


def calcular_logistica(hourly, agora_local):
    """Analisa as próximas 6 horas a partir da hora local atual."""
    horas_all = hourly["time"]
    start = indice_hora_atual(horas_all, agora_local)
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
    variacao_temp = max_temp - min_temp

    idx_pico_chuva = max(range(len(probs)), key=lambda i: (probs[i], chuvas_mm[i]))
    hora_pico_chuva = horas[idx_pico_chuva].split("T")[1]

    idx_pico_vento = max(range(len(rajadas)), key=lambda i: rajadas[i])
    hora_pico_vento = horas[idx_pico_vento].split("T")[1]

    extra_termico = (
        f" Variação de {variacao_temp}°C ({min_temp}°C a {max_temp}°C) na janela."
        if variacao_temp >= 4
        else f" Temperatura entre {min_temp}°C e {max_temp}°C."
    )

    if max_chuva >= 5.0 or max_vento >= 50.0:
        status = "VERMELHO"
        titulo = "ALERTA DE PISTA & VENTO"
        resumo = (
            f"Pico de chuva de {max_chuva:.1f} mm/h ({max_prob}% por volta das {hora_pico_chuva}) "
            f"ou rajadas de {max_vento:.0f} km/h às {hora_pico_vento}.{extra_termico}"
        )
    elif max_chuva >= 0.3 or max_prob >= 45 or max_vento >= 35.0:
        status = "AMARELO"
        titulo = "PISTA ÚMIDA / ATENÇÃO"
        resumo = (
            f"Chance de chuva de até {max_prob}% ({max_chuva:.1f} mm/h, pico às {hora_pico_chuva}) "
            f"e rajadas de até {max_vento:.0f} km/h (pico às {hora_pico_vento}).{extra_termico}"
        )
    else:
        status = "VERDE"
        titulo = "PISTA SECA & LIVRE"
        resumo = (
            f"Sem chuva relevante na janela (máx. {max_prob}%, {max_chuva:.1f} mm/h), "
            f"rajadas até {max_vento:.0f} km/h (pico às {hora_pico_vento}).{extra_termico}"
        )

    if 0.5 <= max_chuva <= 6.0 or max_prob >= 50:
        demanda = "ALTA"
        demanda_texto = (
            f"Maior pressão de chuva prevista por volta das {hora_pico_chuva}; "
            "chuva leve/moderada costuma elevar chamados."
        )
    elif max_chuva > 6.0:
        demanda = "PICO EXTREMO"
        demanda_texto = (
            f"Pico crítico próximo das {hora_pico_chuva}: avalie alagamentos antes de seguir."
        )
    else:
        demanda = "NORMAL"
        demanda_texto = "Fluxo padrão de pedidos para a janela horária atual."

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

            probs_t = hourly["precipitation_probability"][s:e]
            chuvas_t = hourly["precipitation"][s:e]
            horas_t = hourly["time"][s:e]

            prob = max(probs_t)
            chuva = sum(chuvas_t)
            sensacao = max(hourly["apparent_temperature"][s:e])
            vento = max(hourly["wind_gusts_10m"][s:e])
            uv = max(hourly["uv_index"][s:e])

            idx_pico = max(range(len(probs_t)), key=lambda i: (probs_t[i], chuvas_t[i]))
            hora_pico = horas_t[idx_pico].split("T")[1]

            maior_prob_dia = max(maior_prob_dia, prob)
            maior_temp_dia = max(maior_temp_dia, sensacao)

            if prob >= 60 or chuva >= 3.0 or vento >= 45:
                risco = "ALTO"
                if vento >= 45 and prob < 60 and chuva < 3.0:
                    dica = (
                        f"Plano B obrigatório: rajadas fortes de até {vento:.0f} km/h "
                        f"no turno (chuva máx. {prob}%)."
                    )
                elif chuva >= 3.0:
                    dica = (
                        f"Plano B obrigatório: chuva acumulada de {chuva:.1f} mm "
                        f"({prob}% de chance, pico perto das {hora_pico})."
                    )
                else:
                    dica = (
                        f"Plano B obrigatório: alta chance de chuva ({prob}%) "
                        f"perto das {hora_pico}, mesmo com volume baixo ({chuva:.1f} mm)."
                    )
            elif prob >= 30 or chuva >= 0.5:
                risco = "MODERADO"
                dica = (
                    f"Cobertura de apoio recomendada: chance de chuva de {prob}% "
                    f"({chuva:.1f} mm) perto das {hora_pico}."
                )
            else:
                risco = "BAIXO"
                dica = (
                    f"Tempo firme na maior parte do turno: chuva máx. {prob}% "
                    f"e rajadas até {vento:.0f} km/h."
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

        sugerir_termo = params.get("sugerir", [""])[0].strip()
        if sugerir_termo:
            try:
                sugestoes = buscar_sugestoes_cidades(sugerir_termo, limite=6)
                self._send_json(200, {"sugestoes": sugestoes})
            except Exception as e:
                self._send_json(500, {"erro": "Falha ao buscar sugestões.", "detalhe": str(e)})
            return

        lat_param = params.get("lat", [None])[0]
        lon_param = params.get("lon", [None])[0]
        cidade = params.get("cidade", ["Diadema"])[0].strip() or "Diadema"

        cache_key = (
            f"coords:{round(float(lat_param), 2)}:{round(float(lon_param), 2)}"
            if (lat_param is not None and lon_param is not None)
            else f"cidade:{cidade.lower()}"
        )

        now = time.time()
        if cache_key in CACHE and (now - CACHE[cache_key]["ts"] < CACHE_TTL):
            self._send_json(200, CACHE[cache_key]["data"])
            return

        try:
            if lat_param is not None and lon_param is not None:
                local = buscar_cidade_por_coords(float(lat_param), float(lon_param))
            else:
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
            agora_local = hora_local_atual(utc_offset)

            resposta = {
                "local": local,
                "atualizado_em": int(now),
                "hora_referencia": agora_local.strftime("%H:%M"),
                "logistica": calcular_logistica(hourly, agora_local),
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