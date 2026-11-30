import json
import urllib.error
import urllib.request

from completar import URL, completar

try:
    with urllib.request.urlopen(URL + "/health", timeout=10) as r:
        estado = json.load(r).get("status")

except urllib.error.HTTPError as e:
    raise SystemExit(f"Server is loading the model ({e.code}), try again in a few seconds")

except Exception as e:
    raise SystemExit(f"No response from {URL} ({e}). If it just started, it may still be downloading "
                     f"the model: docker compose logs -f")

if estado != "ok":
    raise SystemExit(f"Server is starting ({estado}), try again in a few seconds")

r = completar("La capital de Francia es", max_tokens=20, temperatura=0)

print(repr(r["texto"]))
print(f"{r['tokens']} tokens in {r['ms']:.0f} ms ({r['motivo']})")
