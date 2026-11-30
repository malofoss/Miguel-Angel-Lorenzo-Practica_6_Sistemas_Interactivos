import json
import os
import urllib.error
import urllib.request
from pathlib import Path


def _url():

    if os.environ.get("LLM_URL"):
        return os.environ["LLM_URL"]

    puerto = "8080"

    env = Path(__file__).resolve().parent.parent / ".env"

    if env.exists():
        for linea in env.read_text(encoding="utf-8").splitlines():
            if linea.strip().startswith("PUERTO="):
                puerto = linea.split("=", 1)[1].strip()

    return f"http://127.0.0.1:{puerto}"


URL = _url()


def completar(prompt, stop=(), max_tokens=400, temperatura=0.2, semilla=-1, **otros):


    # motivo: "parada" (stop string, in parada), "fin" (end of generation) or "limite" (max_tokens)
    cuerpo = {"prompt": prompt, "n_predict": max_tokens, "temperature": temperatura, "stop": list(stop),
              "seed": semilla, "cache_prompt": True, **otros}

    peticion = urllib.request.Request(URL + "/completion", data=json.dumps(cuerpo).encode(),
                                      headers={"Content-Type": "application/json"})

    try:
        with urllib.request.urlopen(peticion, timeout=300) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Server error {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except urllib.error.URLError as e:
        raise ConnectionError(f"Cannot connect to {URL}. Is the server running (docker compose up -d)?") from e

    parada = d.get("stopping_word") or ""

    if parada:
        motivo = "parada"
    elif d.get("stop_type") == "limit":
        motivo = "limite"
    else:
        motivo = "fin"

    t = d.get("timings", {})

    return {"texto": d["content"], "motivo": motivo, "parada": parada, "tokens": d.get("tokens_predicted", 0),
            "ms": t.get("prompt_ms", 0) + t.get("predicted_ms", 0)}
